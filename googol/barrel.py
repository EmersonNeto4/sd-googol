"""Storage Barrel: uma réplica do índice do Googol.

Guarda três estruturas, como o professor indicou:

- ``pages``: URL -> título, citação, palavras e links da página;
- ``index``: palavra -> conjunto de URLs onde a palavra aparece (índice invertido);
- ``backlinks``: URL -> conjunto de URLs que apontam para ele.

Só as páginas são gravadas no ficheiro deste barrel. O índice e os backlinks
são reconstruídos a partir delas quando o barrel arranca.

Arranque, a partir de ``googol/``::

    python barrel.py config/barrel1.env
"""
from concurrent import futures
import hashlib
import json
import os
import sys
import threading
import time

import grpc
from google.protobuf import empty_pb2

import config
import googol_pb2
import googol_pb2_grpc

RESULTS_PER_PAGE = 10
# Segundos entre registos na Gateway. Repetir o registo serve de sinal de vida
# e faz com que uma Gateway que reiniciou volte a conhecer este barrel.
REGISTER_INTERVAL = 5


def page_hash(page):
    """Hash do conteúdo de uma página, igual em todos os barrels.

    Serve para a recuperação: dois barrels com a mesma página têm o mesmo hash,
    por isso só se transferem as páginas em falta ou diferentes.

    - SHA-256 e não o ``hash()`` do Python, que muda de processo para processo
      (``PYTHONHASHSEED``): dois barrels dariam hashes diferentes à mesma página.
    - As palavras e os links são ordenados porque, no barrel, contam como
      conjuntos: a ordem não muda o índice, por isso também não muda o hash.
    - O JSON com ``sort_keys`` e sem espaços dá sempre o mesmo texto para o
      mesmo conteúdo, em qualquer máquina.
    """
    content = {
        "title": page["title"],
        "quote": page["quote"],
        "words": sorted(page["words"]),
        "links": sorted(page["links"]),
    }
    text = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class BarrelServicer(googol_pb2_grpc.BarrelServicer):
    """Implementação do serviço ``Barrel`` do ``googol.proto``."""

    def __init__(self, barrel_id, data_file):
        self.barrel_id = barrel_id
        self.data_file = data_file
        self.pages = {}
        self.index = {}
        self.backlinks = {}
        # URL -> page_hash da página. Calculado quando a página entra, para o
        # ListPages não ter de recalcular todos os hashes em cada comparação.
        self.hashes = {}
        # O servidor gRPC atende cada pedido numa thread: o lock protege as estruturas
        self.lock = threading.Lock()
        self.load()

    # ------------------------------------------------------------------
    # Persistência
    # ------------------------------------------------------------------

    def load(self):
        """Carrega as páginas do ficheiro deste barrel, se existir, e reconstrói o resto."""
        if not os.path.isfile(self.data_file):
            print(f"Sem dados em {self.data_file}: o barrel começa vazio")
            return
        with open(self.data_file, encoding="utf-8") as f:
            pages = json.load(f)
        for url, page in pages.items():
            self.add_page(url, page)
        print(f"Carregadas {len(self.pages)} páginas de {self.data_file}")

    def save(self):
        """Grava todas as páginas no ficheiro deste barrel. Chamar com o lock.

        Escreve primeiro num ficheiro temporário e só depois o troca pelo
        verdadeiro: se o barrel morrer a meio da escrita, o ficheiro antigo
        continua inteiro.
        """
        os.makedirs(os.path.dirname(self.data_file), exist_ok=True)
        tmp_file = self.data_file + ".tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(self.pages, f, ensure_ascii=False)
        os.replace(tmp_file, self.data_file)

    # ------------------------------------------------------------------
    # Estruturas do índice (chamar sempre com o lock)
    # ------------------------------------------------------------------

    def add_page(self, url, page):
        """Guarda uma página e acrescenta as palavras e os links dela ao índice e aos backlinks."""
        self.pages[url] = page
        self.hashes[url] = page_hash(page)
        for word in page["words"]:
            self.index.setdefault(word, set()).add(url)
        for link in page["links"]:
            self.backlinks.setdefault(link, set()).add(url)

    def remove_page(self, url):
        """Tira do índice e dos backlinks o que uma versão antiga da página lá tinha posto."""
        old = self.pages.pop(url)
        del self.hashes[url]
        for word in old["words"]:
            self.index[word].discard(url)
            if not self.index[word]:
                del self.index[word]
        for link in old["links"]:
            self.backlinks[link].discard(url)

    # ------------------------------------------------------------------
    # Métodos RPC
    # ------------------------------------------------------------------

    def StorePage(self, request, context):
        """Guarda uma página enviada por um downloader.

        É idempotente: receber a mesma página duas vezes deixa o mesmo estado.
        Se a página já existia (foi indexada outra vez), a versão antiga sai
        primeiro, para não ficarem no índice palavras que já não estão na página.
        """
        page = {
            "title": request.title,
            "quote": request.quote,
            "words": list(request.words),
            "links": list(request.links),
        }
        with self.lock:
            if request.url in self.pages:
                self.remove_page(request.url)
            self.add_page(request.url, page)
            self.save()
        print(f"Página guardada: {request.url}")
        return empty_pb2.Empty()

    def Search(self, request, context):
        """Páginas que têm TODOS os termos (interseção), ordenadas por backlinks, 10 de cada vez."""
        # Os termos já vêm limpos da Gateway, com o mesmo tokenize das páginas
        terms = list(request.terms)
        with self.lock:
            if not terms:
                urls = set()
            else:
                # Começa nas páginas do primeiro termo e fica só com as que também têm os outros
                urls = set(self.index.get(terms[0], set()))
                for term in terms[1:]:
                    urls &= self.index.get(term, set())

            # Mais backlinks primeiro. Em caso de empate, ordem alfabética do URL:
            # assim todos os barrels devolvem a mesma ordem, e a página 2 pedida a
            # outro barrel (failover) continua a página 1 sem repetir nem saltar resultados.
            ordered = sorted(urls, key=lambda url: (-len(self.backlinks.get(url, ())), url))

            start = request.page * RESULTS_PER_PAGE
            results = []
            for url in ordered[start:start + RESULTS_PER_PAGE]:
                page = self.pages[url]
                results.append(googol_pb2.SearchResult(
                    url=url,
                    title=page["title"],
                    quote=page["quote"],
                    backlink_count=len(self.backlinks.get(url, ())),
                ))
        return googol_pb2.SearchResponse(results=results, total=len(ordered))

    def GetBacklinks(self, request, context):
        """URLs das páginas que têm uma ligação para o URL pedido."""
        with self.lock:
            urls = sorted(self.backlinks.get(request.url, ()))
        return googol_pb2.UrlList(urls=urls)

    def GetStatus(self, request, context):
        """Tamanho do índice (número de palavras) e número de páginas, para as estatísticas."""
        with self.lock:
            return googol_pb2.BarrelStatus(
                id=self.barrel_id,
                index_size=len(self.index),
                page_count=len(self.pages),
            )

    def ListPages(self, request, context):
        """Stream com o URL e o hash de cada página guardada, para outro barrel recuperar.

        A lista é copiada com o lock e enviada sem ele: o envio pela rede pode
        demorar, e entretanto este barrel tem de continuar a aceitar páginas e
        pesquisas. Sem a cópia, um ``StorePage`` a meio da iteração dava
        ``RuntimeError: dictionary changed size during iteration``.
        """
        with self.lock:
            digests = list(self.hashes.items())
        for url, digest in digests:
            yield googol_pb2.PageDigest(url=url, hash=digest)

    def GetPages(self, request, context):
        """Stream com as páginas pedidas, inteiras, para outro barrel recuperar.

        Ignora os URLs que este barrel não tem e envia cada página uma só vez,
        mesmo que o URL venha repetido no pedido. Tal como no ``ListPages``, as
        páginas são copiadas com o lock e enviadas sem ele. Basta copiar a
        referência de cada página: o ``StorePage`` nunca altera uma página
        guardada, substitui-a por um dicionário novo.
        """
        with self.lock:
            pages = [(url, self.pages[url]) for url in dict.fromkeys(request.urls) if url in self.pages]
        for url, page in pages:
            yield googol_pb2.PageData(url=url, title=page["title"], quote=page["quote"],
                                      words=page["words"], links=page["links"])


def register(gateway, barrel_id, address, ready):
    """Regista o barrel na Gateway. Devolve False se a Gateway não responder."""
    try:
        gateway.RegisterBarrel(googol_pb2.BarrelInfo(id=barrel_id, address=address, ready=ready))
        return True
    except grpc.RpcError as e:
        print(f"Gateway não respondeu ao registo: {e.code()}")
        return False


def serve():
    """Arranca o servidor do barrel e mantém-no registado na Gateway."""
    if len(sys.argv) != 2:
        sys.exit("Uso: python barrel.py config/barrel1.env")
    cfg = config.load_config(sys.argv[1])
    barrel_id = config.get(cfg, "BARREL_ID")
    port = config.get(cfg, "BARREL_PORT")
    address = f"{config.get(cfg, 'BARREL_HOST')}:{port}"

    servicer = BarrelServicer(barrel_id, config.get(cfg, "BARREL_DATA"))
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    googol_pb2_grpc.add_BarrelServicer_to_server(servicer, server)
    server.add_insecure_port(f"0.0.0.0:{port}")
    server.start()
    print(f"Barrel {barrel_id} a escutar na porta {port}")

    gateway = googol_pb2_grpc.GatewayStub(grpc.insecure_channel(config.address(cfg, "gateway")))

    # 1. Registar com ready = false: passa a receber as páginas novas dos
    #    downloaders, mas a Gateway ainda não lhe manda pesquisas.
    while not register(gateway, barrel_id, address, ready=False):
        time.sleep(REGISTER_INTERVAL)

    # 2. Recuperar as páginas que faltam (ListPages/GetPages): parte do Emerson.

    # 3. Pronto. Repetir o registo para sempre: se a Gateway reiniciar, volta a conhecer este barrel.
    try:
        while True:
            register(gateway, barrel_id, address, ready=True)
            time.sleep(REGISTER_INTERVAL)
    except KeyboardInterrupt:
        print("\nA parar o barrel...")
        server.stop(0)


if __name__ == "__main__":
    serve()
