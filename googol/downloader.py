"""Downloader do Googol: descarrega as páginas da fila e trata os links delas.

Cada processo trata um URL de cada vez. Para ter vários downloaders, arranca-se
este programa várias vezes, em uma ou mais máquinas: a Queue entrega cada URL
a um só deles.

Ciclo de cada URL::

    TakeUrl --> download --> parsing --> PutUrls (links) --> AckUrl
                   |
                   +-- erro HTTP, timeout ou falha de rede --> FailUrl (volta à fila)

Uma página que não é HTML (ex.: um PDF) leva ``AckUrl`` sem ser indexada.
Se a Queue não responder, o downloader espera e tenta outra vez, sem terminar.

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

    def __init__(self, queue, stopwords, http_timeout, rpc_timeout):
        """Guarda as ligações e a configuração.

        :param queue: stub gRPC do serviço ``UrlQueue``.
        :param stopwords: conjunto devolvido por ``parsing.load_stopwords``.
        :param http_timeout: segundos até desistir do download de uma página.
        :param rpc_timeout: segundos até desistir de uma chamada gRPC.
        """
        self.queue = queue
        self.stopwords = stopwords
        self.http_timeout = http_timeout
        self.rpc_timeout = rpc_timeout
        self.queue_down = False  # para só avisar quando a Queue cai e quando volta

    def run(self, idle_wait):
        """Repete o ciclo para sempre; espera ``idle_wait`` segundos quando não há trabalho."""
        while True:
            if not self.step():
                time.sleep(idle_wait)

    def step(self):
        """Pede um URL à Queue e processa-o. Devolve ``False`` se não houve nada para fazer.

        Não lança exceções: o downloader nunca pode parar por causa de um URL.
        Se algo falhar depois do ``TakeUrl`` e o downloader não conseguir
        avisar a Queue, o URL fica "em processamento" e o timer da Queue
        devolve-o à fila.
        """
        try:
            url = self.queue.TakeUrl(empty_pb2.Empty(), timeout=self.rpc_timeout).url
        except grpc.RpcError as e:
            if not self.queue_down:
                log.warning("a Queue não responde (%s): vou tentando outra vez", e.code())
                self.queue_down = True
            return False
        if self.queue_down:
            log.info("a Queue voltou a responder")
            self.queue_down = False
        if not url:
            return False  # fila vazia

        try:
            self.process(url)
        except grpc.RpcError as e:
            log.warning("a Queue não respondeu (%s) a meio de %s: o timer devolve-o à fila", e.code(), url)
        except Exception:  # rede de segurança: um URL estranho não pode deitar abaixo o downloader
            log.exception("erro inesperado com %s: o timer devolve-o à fila", url)
        return True

    def process(self, url):
        """Trata um URL: download, parsing, links para a Queue e ``AckUrl``.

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

        # Os links relativos partem do URL final, depois dos redirecionamentos
        page = parsing.parse_page(final_url, content, self.stopwords)
        self.queue.PutUrls(googol_pb2.PutUrlsRequest(urls=page["links"]), timeout=self.rpc_timeout)
        # O Ack usa o URL que veio da Queue: é esse que ela tem em processamento
        self.queue.AckUrl(googol_pb2.Url(url=url), timeout=self.rpc_timeout)
        log.info("processado: %s (%d palavras, %d links)", url, len(page["words"]), len(page["links"]))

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
    except ValueError as e:
        sys.exit(f"Erro: valor inválido na configuração do downloader: {e}")
    try:
        stopwords = parsing.load_stopwords()
    except OSError as e:
        sys.exit(f"Erro: não consegui ler as stopwords: {e}")

    queue_address = config.address(cfg, "queue")
    queue = googol_pb2_grpc.UrlQueueStub(grpc.insecure_channel(queue_address))
    downloader = Downloader(queue, stopwords, http_timeout, rpc_timeout)
    log.info("downloader a usar a Queue em %s", queue_address)
    try:
        downloader.run(idle_wait)
    except KeyboardInterrupt:
        log.info("a terminar...")


if __name__ == "__main__":
    main()
