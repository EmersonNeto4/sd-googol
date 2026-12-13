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

**Duas threads, dois mundos.** A thread do hub é uma thread normal, parada no
``for`` do stream gRPC. Os WebSockets vivem no ciclo de eventos (*event loop*)
do uvicorn, onde tudo é ``async``: o ``send_json`` só pode correr dentro desse
ciclo. Por isso, quando chega uma mensagem, a thread não envia nada: põe-na
numa fila (``asyncio.Queue``) do ciclo de eventos, com
``loop.call_soon_threadsafe``. O conjunto ``clients`` só é mexido dentro do
ciclo de eventos (``connect``, ``disconnect``, ``send``), que corre uma coisa
de cada vez, por isso não precisa de lock.

**Uma só tarefa de envio.** Uma tarefa (``send_loop``) tira as mensagens da
fila uma a uma, por ordem, e envia cada uma a todos os browsers ao mesmo
tempo, com um limite de tempo por browser. Assim, nenhum browser recebe uma
mensagem antiga depois de uma nova, e um browser que não lê (ex.: um
telemóvel em segundo plano) não atrasa a mensagem atual para os outros. A
mensagem seguinte espera por ele, no máximo ``SEND_TIMEOUT`` segundos: ao fim
desse tempo é desligado, e o JavaScript dele volta a ligar. Com uma tarefa por
mensagem (a primeira versão), duas mensagens seguidas podiam chegar a um
browser pela ordem errada, e o painel ficava com o valor antigo.
"""
import asyncio
import threading
import traceback

import grpc

from web.models import stats_to_dict

# O que os browsers recebem enquanto não há ligação à Gateway
UNAVAILABLE = {"error": "Estatísticas indisponíveis: a voltar a ligar à Gateway..."}

# Segundos que um browser tem para receber uma mensagem; depois disso é desligado
SEND_TIMEOUT = 2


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
        # Os WebSockets dos browsers ligados, e o ciclo de eventos onde eles vivem
        self.clients = set()
        self.loop = None
        # Mensagens por enviar, e a única tarefa que as envia (criadas no start)
        self.queue = None
        self.sender = None
        self.send_timeout = SEND_TIMEOUT

    def start(self, loop):
        """Arranca a tarefa de envio e a thread que subscreve as estatísticas.

        A thread é ``daemon``: não impede o processo de terminar, mesmo que o
        ``stop`` não seja chamado (ex.: Ctrl+C a meio do arranque).

        :param loop: o ciclo de eventos do servidor Web, onde vivem os
            WebSockets. O lifespan do ``main.py`` chama este método de dentro
            dele e dá-o com ``asyncio.get_running_loop()``. Com ``None`` (nos
            testes que só olham para o ``latest``), não há envio.
        """
        self.loop = loop
        if loop is not None:
            self.queue = asyncio.Queue()
            self.sender = loop.create_task(self.send_loop())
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
        if self.sender is not None:
            # O stop pode ser chamado de outra thread: o cancelamento corre no ciclo de eventos
            self.loop.call_soon_threadsafe(self.sender.cancel)

    def run(self):
        """Ciclo da thread: subscreve e recebe as mensagens até o servidor terminar.

        O ``for`` fica parado até a Gateway enviar uma mensagem: o servidor Web
        nunca pede as estatísticas (não há refresh). Se a ligação cair (a
        Gateway reiniciou ou está em baixo), avisa os browsers e volta a
        subscrever de ``retry_wait`` em ``retry_wait`` segundos.

        Qualquer outro erro (ex.: no ``stats_to_dict``) tem o mesmo tratamento,
        com o traceback no log: sem isto, a thread morria sem aviso e o painel
        ficava congelado com a última mensagem.
        """
        while not self.stopping.is_set():
            try:
                self.stream = self.gateway.subscribe_stats()
                if self.stopping.is_set():
                    # O stop() chegou enquanto o stream era aberto: já não o
                    # cancelou (ainda não estava em self.stream), por isso fecha-se aqui
                    self.stream.cancel()
                    return
                for stats in self.stream:
                    self.publish(stats_to_dict(stats))
            except grpc.RpcError as e:
                if self.stopping.is_set():
                    # Fomos nós que cancelámos: o servidor Web está a terminar
                    return
                if self.latest != UNAVAILABLE:
                    print(f"Estatísticas: ligação à Gateway perdida ({e.code().name}): a voltar a ligar")
                self.publish(UNAVAILABLE)
            except Exception:
                if self.stopping.is_set():
                    return
                print("Estatísticas: erro inesperado, a voltar a subscrever")
                traceback.print_exc()
                # O erro pode ter sido a meio do stream: cancelá-lo, senão a Gateway
                # ficava com uma thread presa a esse stream por cada erro. Se o erro
                # veio do próprio subscribe_stats na primeira volta, ainda não há stream
                if self.stream is not None:
                    self.stream.cancel()
                self.publish(UNAVAILABLE)
            # Espera antes de voltar a subscrever; o wait acorda logo se o stop() for chamado
            self.stopping.wait(self.retry_wait)

    def publish(self, data):
        """Guarda uma mensagem nova e envia-a a todos os browsers, se for diferente da última.

        Corre na thread do hub. Enquanto a Gateway está em baixo, cada
        tentativa falhada dá o mesmo aviso: só o primeiro é enviado, para os
        browsers não o receberem de novo a cada tentativa (seria um refresh).
        """
        if data == self.latest:
            return
        if self.latest == UNAVAILABLE:
            print("Estatísticas: ligação à Gateway reposta")
        self.latest = data
        if self.loop is not None:
            # Daqui não se pode mexer na fila diretamente (é do ciclo de eventos):
            # o put_nowait corre lá. None = para todos os browsers.
            self.loop.call_soon_threadsafe(self.queue.put_nowait, (None, data))

    # ------------------------------------------------------------------
    # WebSockets: estes métodos correm no ciclo de eventos do uvicorn
    # ------------------------------------------------------------------

    async def connect(self, websocket):
        """Aceita um browser e manda-lhe a última mensagem, se houver.

        Sem isto, o painel ficava vazio até à próxima mudança, que pode
        demorar (a Gateway só envia quando algo muda). As boas-vindas passam
        pela mesma fila das outras mensagens: se entretanto chegar uma nova,
        vai depois delas, e o browser nunca fica com o valor antigo.
        """
        await websocket.accept()
        self.clients.add(websocket)
        if self.latest is not None:
            self.queue.put_nowait(([websocket], self.latest))

    def disconnect(self, websocket):
        """Tira da lista um browser que fechou a página."""
        self.clients.discard(websocket)

    async def send_loop(self):
        """A única tarefa de envio: tira as mensagens da fila, por ordem, e envia-as (server push).

        Cada mensagem vai a todos os destinatários ao mesmo tempo
        (``asyncio.gather``), por isso um browser lento não atrasa esta
        mensagem para os outros. A mensagem seguinte só sai depois de esta
        chegar a todos (ou de um browser lento ser desligado, no máximo ao fim
        de ``send_timeout`` segundos): é isto que garante a ordem, e é esse o
        atraso máximo que um browser lento causa aos outros.
        """
        while True:
            targets, data = await self.queue.get()
            # None = todos; senão, só os destinatários que ainda estão ligados
            clients = list(self.clients) if targets is None else [ws for ws in targets if ws in self.clients]
            await asyncio.gather(*(self.send(websocket, data) for websocket in clients))

    async def send(self, websocket, data):
        """Envia uma mensagem a um browser, com ``send_timeout`` segundos de limite.

        Se o browser não a receber a tempo (deixou de ler sem fechar a
        ligação) ou se a ligação já tiver fechado, sai da lista e a ligação é
        fechada: o JavaScript dele volta a ligar e recebe a última mensagem.
        """
        try:
            await asyncio.wait_for(websocket.send_json(data), self.send_timeout)
        except Exception:
            # Inclui o TimeoutError do wait_for e os erros de uma ligação que já caiu
            self.disconnect(websocket)
            try:
                await asyncio.wait_for(websocket.close(), self.send_timeout)
            except Exception:
                pass
