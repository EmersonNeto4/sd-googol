"""UrlQueue do Googol: a fila de URLs que os downloaders vão processar.

Tem duas filas (decisões em ``docs/defesa.md``):

* **por processar**: URLs à espera de um downloader, por ordem;
* **em processamento**: URLs já entregues a um downloader, cada um com um timer.

Ciclo de vida de um URL::

    PutUrls --> por processar --TakeUrl--> em processamento --AckUrl--> fim
                     ^                              |
                     +--- FailUrl ou timer expira --+

Arranque, a partir de ``googol/``::

    python queue_server.py
"""
import logging
import sys
import threading
import time
from collections import deque
from concurrent import futures
from urllib.parse import urldefrag

import grpc
from google.protobuf import empty_pb2

import config

try:
    import googol_pb2
    import googol_pb2_grpc
except ImportError:
    sys.exit("Erro: falta o código gRPC gerado. Ver o README, secção 'Gerar o código gRPC'.")

log = logging.getLogger("queue")


def normalize(url):
    """Normaliza um URL para não haver duplicados por diferenças irrelevantes.

    Tira os espaços e o fragmento (``#...``), que aponta para uma parte da mesma
    página. Devolve ``None`` se o URL não for http(s) (ex.: ``mailto:``).
    """
    url = urldefrag(url.strip()).url
    return url if url.startswith(("http://", "https://")) else None


class UrlQueueServicer(googol_pb2_grpc.UrlQueueServicer):
    """Implementação do serviço ``UrlQueue`` do ``googol.proto``.

    Todo o estado é protegido por um único ``threading.Lock``: o servidor gRPC
    atende cada pedido numa thread, e as operações da fila são compostas
    (ex.: "ver se o URL já existe e depois acrescentá-lo"), por isso não são
    atómicas sozinhas. Os métodos começados por ``_`` assumem que o lock já
    está adquirido.
    """

    def __init__(self, timeout, seed=None):
        """Cria a fila e, se houver, acrescenta o URL inicial.

        :param timeout: segundos que um URL pode estar em processamento.
        :param seed: URL com que a fila começa.
        """
        self.timeout = timeout
        self.pending = deque()   # por processar, por ordem
        self.in_progress = {}    # url -> instante (time.monotonic) em que o timer expira
        self.seen = set()        # todos os URLs que já entraram na fila
        self.lock = threading.Lock()
        if seed:
            with self.lock:
                self._add([seed], priority=False)

    # ------------------------------------------------------------------
    # Lógica interna (chamar sempre com o lock)
    # ------------------------------------------------------------------

    def _add(self, urls, priority):
        """Acrescenta URLs à fila por processar e devolve quantos entraram.

        Sem prioridade, um URL já visto é ignorado: é o que impede o crawler de
        indexar a mesma página vezes sem fim. Com prioridade (pedido do
        utilizador), o URL entra sempre e vai para o início da fila, mesmo que
        já tenha sido indexado: o utilizador pode querer atualizá-lo. Se já
        estava na fila, passa para o início em vez de ficar repetido.
        Um URL em processamento é sempre ignorado, mesmo com prioridade, para
        que nunca esteja com dois downloaders ao mesmo tempo.

        A prioridade vale para o pedido inteiro (um só ``priority`` no
        ``PutUrlsRequest``): os URLs de uma chamada são todos prioritários
        (Gateway) ou todos normais (downloaders), nunca misturados.
        """
        added = []
        for raw in urls:
            url = normalize(raw)
            if url is None or url in self.in_progress or url in added:
                continue
            if priority:
                if url in self.pending:
                    self.pending.remove(url)
            elif url in self.seen:
                continue
            added.append(url)
            self.seen.add(url)
        if priority:
            self.pending.extendleft(reversed(added))  # reversed mantém a ordem pedida
        else:
            self.pending.extend(added)
        return len(added)

    def _requeue_expired(self):
        """Devolve ao FIM da fila os URLs cujo timer expirou.

        É chamada no início de cada ``TakeUrl``: só é preciso reaproveitar um URL
        quando há um downloader a pedir trabalho, por isso não é necessária uma
        thread só para os timers. Vai para o fim, e não para o início, para que
        um URL que expira sempre não fique à frente dos outros.
        """
        now = time.monotonic()
        expired = [url for url, deadline in self.in_progress.items() if deadline <= now]
        for url in expired:
            log.warning("timer expirou, volta à fila: %s", url)
            del self.in_progress[url]
            self.pending.append(url)

    def _sizes(self):
        """Texto curto com o tamanho das duas filas, para os logs."""
        return f"por processar: {len(self.pending)}, em processamento: {len(self.in_progress)}"

    # ------------------------------------------------------------------
    # Métodos RPC
    # ------------------------------------------------------------------

    def PutUrls(self, request, context):
        """Acrescenta vários URLs de uma vez (``request.urls``).

        Chamado pelos downloaders com os links de uma página e pela Gateway com
        o URL pedido pelo utilizador (``request.priority = True``).
        """
        with self.lock:
            added = self._add(request.urls, request.priority)
            sizes = self._sizes()
        if request.priority:
            log.info("pedido do utilizador, para o início da fila: %s (%s)", list(request.urls), sizes)
        elif added:
            log.debug("%d URL(s) novos (%s)", added, sizes)
        return empty_pb2.Empty()

    def TakeUrl(self, request, context):
        """Entrega o próximo URL a um só downloader e arranca o seu timer.

        Tirar de "por processar" e pôr em "em processamento" acontece dentro do
        mesmo lock, por isso dois downloaders nunca recebem o mesmo URL.
        Não bloqueia: com a fila vazia devolve logo um ``url`` vazio, e o
        downloader volta a pedir mais tarde.
        """
        with self.lock:
            self._requeue_expired()
            if not self.pending:
                return googol_pb2.Url(url="")
            url = self.pending.popleft()
            # monotonic: não salta para trás nem para a frente se o relógio do sistema mudar
            self.in_progress[url] = time.monotonic() + self.timeout
            sizes = self._sizes()
        log.info("entregue: %s (%s)", url, sizes)
        return googol_pb2.Url(url=url)

    def AckUrl(self, request, context):
        """Marca um URL como processado. Por implementar (passo 4)."""
        return empty_pb2.Empty()

    def FailUrl(self, request, context):
        """Devolve à fila um URL que falhou. Por implementar (passo 4)."""
        return empty_pb2.Empty()


def serve():
    """Lê a configuração, arranca o servidor gRPC e fica à espera até Ctrl+C."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s", datefmt="%H:%M:%S")
    cfg = config.load_config()
    try:
        port = int(config.get(cfg, "QUEUE_PORT"))
        timeout = float(config.get(cfg, "QUEUE_TIMEOUT"))
    except ValueError as e:
        sys.exit(f"Erro: valor inválido na configuração da Queue: {e}")

    servicer = UrlQueueServicer(timeout, cfg.get("QUEUE_SEED"))
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    googol_pb2_grpc.add_UrlQueueServicer_to_server(servicer, server)
    try:
        # 0.0.0.0: aceita ligações de qualquer máquina, não só desta
        server.add_insecure_port(f"0.0.0.0:{port}")
    except RuntimeError as e:
        sys.exit(f"Erro: não consegui usar a porta {port} (já está ocupada?): {e}")
    server.start()
    log.info("UrlQueue a escutar em 0.0.0.0:%d (timeout %.0f s)", port, timeout)
    try:
        server.wait_for_termination()
    except KeyboardInterrupt:
        log.info("a terminar...")
        server.stop(grace=2)


if __name__ == "__main__":
    serve()
