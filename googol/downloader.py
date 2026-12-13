"""Downloader do Googol: descarrega as páginas da fila e envia-as para os barrels.

Cada processo trata um URL de cada vez. Para ter vários downloaders, arranca-se
este programa várias vezes, em uma ou mais máquinas: a Queue entrega cada URL
a um só deles.

Ciclo de cada URL::

    GetBarrels --> TakeUrl --> download --> parsing --> StorePage em TODOS --> PutUrls --> AckUrl
                                  |                            |                (links)
                                  +--------- falhou -----------+--> FailUrl (volta à fila)

Uma página que não é HTML (ex.: um PDF) leva ``AckUrl`` sem ser indexada.
Se a Queue ou a Gateway não responderem, ou se não houver barrels, o
downloader espera e tenta outra vez, sem terminar.

Multicast fiável (ver ``store``): a página só leva ``AckUrl`` depois de TODOS
os barrels confirmarem o ``StorePage``. Se algum não confirmar, o URL volta à
fila e é enviado outra vez mais tarde; o ``StorePage`` é idempotente, por isso
os barrels que já a tinham ficam iguais.

Arranque, a partir de ``googol/``::

    python downloader.py
"""
import logging
import sys
import time

import grpc
import requests
from google.protobuf import empty_pb2

import config
import parsing

try:
    import googol_pb2
    import googol_pb2_grpc
except ImportError:
    sys.exit("Erro: falta o código gRPC gerado. Ver o README, secção 'Gerar o código gRPC'.")

log = logging.getLogger("downloader")

# Alguns sites recusam pedidos sem User-Agent ou com o do requests: identificamo-nos
USER_AGENT = "Googol/1.0 (motor de pesquisa académico, Sistemas Distribuídos, Universidade de Coimbra)"
HTML_TYPES = ("text/html", "application/xhtml+xml")


class Downloader:
    """Um downloader: pede URLs à Queue e processa-os um de cada vez."""

    def __init__(self, queue, gateway, stopwords, http_timeout, rpc_timeout, store_retries, reconnect_backoff):
        """Guarda as ligações e a configuração.

        :param queue: stub gRPC do serviço ``UrlQueue``.
        :param gateway: stub gRPC do serviço ``Gateway`` (dá a lista dos barrels).
        :param stopwords: conjunto devolvido por ``parsing.load_stopwords``.
        :param http_timeout: segundos até desistir do download de uma página.
        :param rpc_timeout: segundos até desistir de uma chamada gRPC.
        :param store_retries: vezes que um ``StorePage`` é repetido num barrel
            que não confirmou, antes de desistir dele.
        :param reconnect_backoff: espera máxima, em segundos, entre tentativas
            de voltar a ligar a um barrel (``config.reconnect_backoff``).
        """
        self.queue = queue
        self.gateway = gateway
        self.stopwords = stopwords
        self.http_timeout = http_timeout
        self.rpc_timeout = rpc_timeout
        self.store_retries = store_retries
        self.reconnect_backoff = reconnect_backoff
        self.barrel_stubs = {}  # endereço -> stub: reaproveita o canal gRPC entre URLs
        self.down = set()       # serviços em baixo, para só avisar quando caem e quando voltam

    def run(self, idle_wait):
        """Repete o ciclo para sempre; espera ``idle_wait`` segundos quando não há trabalho."""
        while True:
            if not self.step():
                time.sleep(idle_wait)

    def _down(self, service, message):
        """Avisa que um serviço está em baixo, só na primeira vez seguida."""
        if service not in self.down:
            log.warning("%s: vou tentando outra vez", message)
            self.down.add(service)

    def _up(self, service):
        """Avisa que um serviço que estava em baixo voltou."""
        if service in self.down:
            log.info("%s: de novo disponível", service)
            self.down.discard(service)

    def step(self):
        """Pede um URL à Queue e processa-o. Devolve ``False`` se não houve nada para fazer.

        Primeiro confirma que há barrels: sem eles a página não pode ser
        guardada, e tirar o URL da fila só gastava as tentativas dele.
        Não lança exceções: o downloader nunca pode parar por causa de um URL.
        Se algo falhar depois do ``TakeUrl`` e o downloader não conseguir
        avisar a Queue, o URL fica "em processamento" e o timer da Queue
        devolve-o à fila.
        """
        barrels = self.get_barrels()
        if not barrels:
            return False

        try:
            url = self.queue.TakeUrl(empty_pb2.Empty(), timeout=self.rpc_timeout).url
        except grpc.RpcError as e:
            self._down("Queue", f"Queue não responde ({e.code()})")
            return False
        self._up("Queue")
        if not url:
            return False  # fila vazia

        try:
            self.process(url, barrels)
        except grpc.RpcError as e:
            log.warning("a Queue não respondeu (%s) a meio de %s: o timer devolve-o à fila", e.code(), url)
        except Exception:  # rede de segurança: um URL estranho não pode deitar abaixo o downloader
            log.exception("erro inesperado com %s: o timer devolve-o à fila", url)
        return True

    def get_barrels(self):
        """Lista dos barrels registados na Gateway, prontos ou a recuperar.

        É pedida antes de cada URL, para estar sempre atualizada: a Gateway
        tira da lista os barrels que deixam de responder e acrescenta os que se
        registam. Devolve uma lista vazia se a Gateway não responder.
        """
        try:
            barrels = list(self.gateway.GetBarrels(empty_pb2.Empty(), timeout=self.rpc_timeout).barrels)
        except grpc.RpcError as e:
            self._down("Gateway", f"Gateway não responde ({e.code()})")
            return []
        self._up("Gateway")
        if not barrels:
            self._down("barrels", "nenhum barrel registado na Gateway")
            return []
        self._up("barrels")
        return barrels

    def process(self, url, barrels):
        """Trata um URL: download, parsing, ``StorePage``, links para a Queue e ``AckUrl``.

        Lança ``grpc.RpcError`` se a Queue não responder (tratado no ``step``).
        """
        try:
            final_url, content = self.download(url)
        except requests.RequestException as e:
            # Num erro HTTP, o código (ex.: 404, 503) diz mais do que o nome da exceção
            response = getattr(e, "response", None)
            reason = f"HTTP {response.status_code}" if response is not None else type(e).__name__
            log.warning("download falhou (%s): %s", reason, url)
            self.queue.FailUrl(googol_pb2.Url(url=url), timeout=self.rpc_timeout)
            return
        if content is None:
            log.info("não é HTML, não indexo: %s", url)
            self.queue.AckUrl(googol_pb2.Url(url=url), timeout=self.rpc_timeout)
            return

        # Os links relativos partem do URL final, depois dos redirecionamentos.
        # A página é guardada com o URL que veio da Queue, o mesmo do Ack.
        page = parsing.parse_page(final_url, content, self.stopwords)
        failed = self.store(googol_pb2.PageData(url=url, **page), barrels)
        if failed:
            log.warning("barrel(s) %s não confirmaram, volta à fila: %s", ", ".join(failed), url)
            self.queue.FailUrl(googol_pb2.Url(url=url), timeout=self.rpc_timeout)
            return
        self.queue.PutUrls(googol_pb2.PutUrlsRequest(urls=page["links"]), timeout=self.rpc_timeout)
        # O Ack usa o URL que veio da Queue: é esse que ela tem em processamento
        self.queue.AckUrl(googol_pb2.Url(url=url), timeout=self.rpc_timeout)
        log.info("indexado em %d barrel(s): %s (%d palavras, %d links)",
                 len(barrels), url, len(page["words"]), len(page["links"]))

    def store(self, page, barrels):
        """Multicast fiável: envia a página a TODOS os barrels da lista.

        Os barrels a recuperar (``ready=false``) também recebem, para não
        perderem as páginas novas enquanto recuperam as antigas.
        Devolve os ids dos barrels que não confirmaram: o ``process`` só faz
        ``AckUrl`` se a lista vier vazia.
        """
        failed = []
        for barrel in barrels:
            if not self._store_in(barrel, page):
                failed.append(barrel.id)
        return failed

    def _store_in(self, barrel, page):
        """Envia a página a um barrel, com até ``store_retries`` repetições.

        ``wait_for_ready=True``: se o barrel não estiver ligado, cada tentativa
        espera até ao timeout que ele aceite a ligação, em vez de falhar logo.
        Sem isto, todas as tentativas falhavam no mesmo instante, e um barrel a
        reiniciar não tinha tempo de voltar. Devolve ``True`` se o barrel confirmou.

        O canal de cada barrel fica aberto entre URLs, por isso é criado com o
        ``config.channel``: senão, um barrel que voltasse depois de uma falha
        longa ficava cerca de 1 minuto sem receber páginas, e nenhum URL levava
        ``AckUrl`` entretanto, porque faltava a confirmação dele (issue #66).
        """
        stub = self.barrel_stubs.get(barrel.address)
        if stub is None:
            stub = googol_pb2_grpc.BarrelStub(config.channel(barrel.address, self.reconnect_backoff))
            self.barrel_stubs[barrel.address] = stub
        attempts = 1 + self.store_retries
        for attempt in range(1, attempts + 1):
            try:
                stub.StorePage(page, timeout=self.rpc_timeout, wait_for_ready=True)
                return True
            except grpc.RpcError as e:
                log.warning("barrel %s não confirmou %s (%s), tentativa %d de %d",
                            barrel.id, page.url, e.code(), attempt, attempts)
        return False

    def download(self, url):
        """Descarrega uma página e devolve ``(url_final, conteúdo em bytes)``.

        O conteúdo é ``None`` se a página não for HTML. Com ``stream=True`` o
        ``requests`` lê primeiro só os cabeçalhos: um PDF ou uma imagem nunca
        chega a ser descarregado. Lança ``requests.RequestException`` com um
        erro HTTP (4xx/5xx, pelo ``raise_for_status``), um timeout ou uma
        falha de rede.
        """
        with requests.get(url, timeout=self.http_timeout, stream=True,
                          headers={"User-Agent": USER_AGENT}) as response:
            response.raise_for_status()
            content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if content_type not in HTML_TYPES:
                return response.url, None
            return response.url, response.content


def main():
    """Lê a configuração e as stopwords e corre o ciclo até Ctrl+C."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [downloader %(process)d] %(message)s",
                        datefmt="%H:%M:%S")
    cfg = config.load_config()
    try:
        http_timeout = float(config.get(cfg, "DOWNLOADER_HTTP_TIMEOUT"))
        rpc_timeout = float(config.get(cfg, "DOWNLOADER_RPC_TIMEOUT"))
        idle_wait = float(config.get(cfg, "DOWNLOADER_IDLE_WAIT"))
        store_retries = int(config.get(cfg, "DOWNLOADER_STORE_RETRIES"))
    except ValueError as e:
        sys.exit(f"Erro: valor inválido na configuração do downloader: {e}")
    reconnect_backoff = config.reconnect_backoff(cfg)
    try:
        stopwords = parsing.load_stopwords()
    except OSError as e:
        sys.exit(f"Erro: não consegui ler as stopwords: {e}")

    queue_address = config.address(cfg, "queue")
    gateway_address = config.address(cfg, "gateway")
    # config.channel: depois de uma falha longa de um deles, volta a ligar-se depressa (issue #66)
    queue = googol_pb2_grpc.UrlQueueStub(config.channel(queue_address, reconnect_backoff))
    gateway = googol_pb2_grpc.GatewayStub(config.channel(gateway_address, reconnect_backoff))
    downloader = Downloader(queue, gateway, stopwords, http_timeout, rpc_timeout, store_retries,
                            reconnect_backoff)
    log.info("downloader a usar a Queue em %s e a Gateway em %s", queue_address, gateway_address)
    try:
        downloader.run(idle_wait)
    except KeyboardInterrupt:
        log.info("a terminar...")


if __name__ == "__main__":
    main()
