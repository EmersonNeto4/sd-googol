"""Estatísticas em tempo real: a ponte entre o stream gRPC da Gateway e os browsers.

A Gateway envia as estatísticas por um stream gRPC (``SubscribeStats``), só
quando algo muda (top 10 das pesquisas, barrels ativos com o tamanho do
índice, tempo médio de resposta de cada barrel). O servidor Web abre **uma só**
subscrição para todos os browsers, numa thread::

    Gateway --stream gRPC--> StatsHub (thread) --WebSocket--> browsers

Uma subscrição por browser ocupava uma das 20 threads da Gateway por cada
browser aberto; com uma só, a Gateway não sabe quantos browsers há.

O ``StatsHub`` guarda a última mensagem (``latest``), para um browser que se
liga a receber logo, sem esperar pela próxima mudança. Se a Gateway cair, a
última mensagem passa a ser um aviso de que as estatísticas estão
indisponíveis, e a thread volta a subscrever até a Gateway voltar.
"""
import threading

import grpc

from web.models import stats_to_dict

# O que os browsers recebem enquanto não há ligação à Gateway
UNAVAILABLE = {"error": "Estatísticas indisponíveis: a voltar a ligar à Gateway..."}


class StatsHub:
    """Mantém a subscrição das estatísticas e guarda a última mensagem."""

    def __init__(self, gateway, retry_wait):
        """Prepara o hub, sem arrancar a thread (ver ``start``).

        :param gateway: o model ``web.models.Gateway``, que abre o stream.
        :param retry_wait: segundos entre tentativas de voltar a subscrever.
        """
        self.gateway = gateway
        self.retry_wait = retry_wait
        # Última mensagem: o dict de stats_to_dict, ou UNAVAILABLE; None antes da primeira
        self.latest = None
        # Avisa a thread de que o servidor Web está a terminar
        self.stopping = threading.Event()
        # O stream aberto, para o stop() o poder cancelar
        self.stream = None
        self.thread = None

    def start(self):
        """Arranca a thread que subscreve as estatísticas.

        É ``daemon``: não impede o processo de terminar, mesmo que o ``stop``
        não seja chamado (ex.: Ctrl+C a meio do arranque).
        """
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def stop(self):
        """Termina a subscrição e espera que a thread acabe.

        A thread está parada dentro do ``for stats in stream``: cancelar o
        stream faz o ``for`` lançar ``grpc.RpcError`` (``CANCELLED``), e a
        thread vê o ``stopping`` e sai. Na Gateway, o ``context.is_active()``
        passa a falso e a subscrição termina, como no cliente de consola.
        """
        self.stopping.set()
        if self.stream is not None:
            self.stream.cancel()
        if self.thread is not None:
            self.thread.join(timeout=5)

    def run(self):
        """Ciclo da thread: subscreve e recebe as mensagens até o servidor terminar.

        O ``for`` fica parado até a Gateway enviar uma mensagem: o servidor Web
        nunca pede as estatísticas (não há refresh). Se a ligação cair (a
        Gateway reiniciou ou está em baixo), avisa os browsers e volta a
        subscrever de ``retry_wait`` em ``retry_wait`` segundos.
        """
        while not self.stopping.is_set():
            try:
                self.stream = self.gateway.subscribe_stats()
                for stats in self.stream:
                    self.publish(stats_to_dict(stats))
            except grpc.RpcError as e:
                if self.stopping.is_set():
                    # Fomos nós que cancelámos: o servidor Web está a terminar
                    return
                if self.latest != UNAVAILABLE:
                    print(f"Estatísticas: ligação à Gateway perdida ({e.code().name}): a voltar a ligar")
                self.publish(UNAVAILABLE)
            # Espera antes de voltar a subscrever; o wait acorda logo se o stop() for chamado
            self.stopping.wait(self.retry_wait)

    def publish(self, data):
        """Guarda uma mensagem nova, se for diferente da última.

        Enquanto a Gateway está em baixo, cada tentativa falhada dá o mesmo
        aviso: só o primeiro conta, para os browsers não o receberem de novo a
        cada tentativa.
        """
        if data == self.latest:
            return
        if self.latest == UNAVAILABLE:
            print("Estatísticas: ligação à Gateway reposta")
        self.latest = data
