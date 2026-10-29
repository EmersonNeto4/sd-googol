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
from concurrent import futures

import grpc
from google.protobuf import empty_pb2

import config

try:
    import googol_pb2
    import googol_pb2_grpc
except ImportError:
    sys.exit("Erro: falta o código gRPC gerado. Ver o README, secção 'Gerar o código gRPC'.")

log = logging.getLogger("queue")


class UrlQueueServicer(googol_pb2_grpc.UrlQueueServicer):
    """Implementação do serviço ``UrlQueue`` do ``googol.proto``.

    Todo o estado vai ser protegido por um único ``threading.Lock``: o servidor
    gRPC atende cada pedido numa thread, e as operações da fila são compostas
    (ex.: "ver se o URL já existe e depois acrescentá-lo"), por isso não são
    atómicas sozinhas.
    """

    def __init__(self, timeout, seed=None):
        """Cria a fila.

        :param timeout: segundos que um URL pode estar em processamento.
        :param seed: URL com que a fila começa (usado a partir do passo 2).
        """
        self.timeout = timeout
        self.seed = seed
        self.lock = threading.Lock()

    def PutUrls(self, request, context):
        """Acrescenta URLs à fila. Por implementar (passo 2)."""
        return empty_pb2.Empty()

    def TakeUrl(self, request, context):
        """Entrega o próximo URL a um downloader. Por implementar (passo 3).

        Por agora responde sempre como se a fila estivesse vazia.
        """
        return googol_pb2.Url(url="")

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
