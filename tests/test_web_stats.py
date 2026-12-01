"""Testes das estatísticas em tempo real do servidor Web (``googol/web/stats.py``).

A Gateway é falsa, mas servida por gRPC numa porta livre: o ``SubscribeStats``
deixa o stream aberto e envia as mensagens que cada teste põe na fila
``messages``, tal como a Gateway verdadeira só envia quando algo muda.
"""
import asyncio
import queue
import threading
import time
from concurrent import futures

import grpc
import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

import googol_pb2
import googol_pb2_grpc
from test_web_models import down_address
from test_web_app import app
from web.models import Gateway, stats_to_dict
from web import stats as stats_module
from web.stats import UNAVAILABLE, StatsHub

RETRY_WAIT = 0.1  # curto, para os testes de voltar a ligar não demorarem


def make_stats(*queries, barrels=(("1", 100, 2.5),)):
    """Uma mensagem ``Stats`` com as pesquisas e os barrels dados."""
    return googol_pb2.Stats(
        top_searches=[googol_pb2.TopSearch(query=q, count=len(queries) - i) for i, q in enumerate(queries)],
        barrels=[googol_pb2.BarrelStats(id=i, index_size=size, avg_response_tenths=tenths)
                 for i, size, tenths in barrels],
    )


def wait_until(condition, timeout=3):
    """Espera até ``condition()`` ser verdade; ``False`` se o tempo acabar."""
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


class StatsGateway(googol_pb2_grpc.GatewayServicer):
    """Gateway falsa: o stream envia as mensagens postas em ``messages``."""

    def __init__(self):
        self.messages = queue.Queue()
        self.subscriptions = 0
        self.active = 0  # streams abertos neste momento

    def SubscribeStats(self, request, context):
        """Fica aberto enquanto o cliente não cancela, e envia o que chegar à fila."""
        self.subscriptions += 1
        self.active += 1
        try:
            while context.is_active():
                try:
                    yield self.messages.get(timeout=0.05)
                except queue.Empty:
                    continue
        finally:
            self.active -= 1


def start_server(servicer, port=0):
    """Arranca a Gateway falsa (numa porta livre, ou na porta dada). Devolve ``(server, porta)``."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    googol_pb2_grpc.add_GatewayServicer_to_server(servicer, server)
    port = server.add_insecure_port(f"127.0.0.1:{port}")
    server.start()
    return server, port


@pytest.fixture
def gateway():
    """A Gateway falsa a correr. Devolve ``(servicer, server, porta)``."""
    servicer = StatsGateway()
    server, port = start_server(servicer)
    yield servicer, server, port
    server.stop(grace=None)


@pytest.fixture
def hub_for():
    """Cria hubs ligados a um endereço e para-os no fim do teste."""
    hubs = []

    def make(address):
        model = Gateway(address, 1, 1, 0)
        hub = StatsHub(model, RETRY_WAIT)
        hubs.append((hub, model))
        # Sem ciclo de eventos: estes testes só olham para o latest, não há WebSockets
        hub.start(None)
        return hub

    yield make
    for hub, model in hubs:
        hub.stop()
        model.close()


def test_stats_to_dict():
    data = stats_to_dict(make_stats("coimbra", "uc", barrels=(("1", 100, 2.5), ("2", 90, 0.333))))
    assert data == {
        "top": [{"query": "coimbra", "count": 2}, {"query": "uc", "count": 1}],
        "barrels": [{"id": "1", "index_size": 100, "avg_tenths": 2.5},
                    {"id": "2", "index_size": 90, "avg_tenths": pytest.approx(0.333)}],
    }


def test_stats_sem_pesquisas_nem_barrels():
    assert stats_to_dict(googol_pb2.Stats()) == {"top": [], "barrels": []}


def test_guarda_cada_mensagem_da_gateway(gateway, hub_for):
    servicer, _, port = gateway
    hub = hub_for(f"127.0.0.1:{port}")
    servicer.messages.put(make_stats("coimbra"))
    assert wait_until(lambda: hub.latest is not None)
    assert hub.latest["top"] == [{"query": "coimbra", "count": 1}]
    # Uma mudança na Gateway chega sem o hub voltar a pedir
    servicer.messages.put(make_stats("coimbra", "uc"))
    assert wait_until(lambda: len(hub.latest["top"]) == 2)
    # Sempre o mesmo stream: uma só subscrição
    assert servicer.subscriptions == 1


def test_gateway_em_baixo_da_o_aviso(hub_for):
    hub = hub_for(down_address())
    assert wait_until(lambda: hub.latest == UNAVAILABLE)


def test_volta_a_subscrever_quando_a_gateway_volta(hub_for):
    # A Gateway arranca, envia, cai e volta na mesma porta (como um reinício)
    servicer = StatsGateway()
    server, port = start_server(servicer)
    hub = hub_for(f"127.0.0.1:{port}")
    servicer.messages.put(make_stats("antes"))
    assert wait_until(lambda: hub.latest and hub.latest.get("top", [{}])[0].get("query") == "antes")

    server.stop(grace=None).wait()
    assert wait_until(lambda: hub.latest == UNAVAILABLE)

    servicer = StatsGateway()
    server, _ = start_server(servicer, port)
    try:
        servicer.messages.put(make_stats("depois"))
        assert wait_until(lambda: hub.latest != UNAVAILABLE and hub.latest["top"][0]["query"] == "depois")
    finally:
        server.stop(grace=None)


def test_stop_cancela_a_subscricao(gateway, hub_for):
    servicer, _, port = gateway
    hub = hub_for(f"127.0.0.1:{port}")
    assert wait_until(lambda: servicer.active == 1)
    hub.stop()
    # A thread termina e a Gateway liberta o stream (a thread dela fica livre)
    assert not hub.thread.is_alive()
    assert wait_until(lambda: servicer.active == 0)


def test_ligacao_perdida_aparece_uma_vez_no_log(hub_for, capsys):
    hub = hub_for(down_address())
    assert wait_until(lambda: hub.latest == UNAVAILABLE)
    # Deixa passar várias tentativas falhadas (uma a cada RETRY_WAIT)
    time.sleep(RETRY_WAIT * 5)
    assert capsys.readouterr().out.count("ligação à Gateway perdida") == 1



# --- WebSocket /ws/stats ----------------------------------------------------

@pytest.fixture
def browser():
    """A aplicação, com o hub ligado à Gateway falsa. Devolve ``(client, gateway, hub)``.

    O ``with TestClient(app)`` corre o lifespan: arranca a thread do hub no
    início e para-a no fim, como o uvicorn. O hub original é reposto no fim.
    """
    servicer = StatsGateway()
    server, port = start_server(servicer)
    model = Gateway(f"127.0.0.1:{port}", 1, 1, 0)
    original = app.state.stats
    app.state.stats = hub = StatsHub(model, RETRY_WAIT)
    try:
        with TestClient(app) as client:
            yield client, servicer, hub
    finally:
        app.state.stats = original
        model.close()
        server.stop(grace=None)


def test_browser_recebe_logo_a_ultima_mensagem(browser):
    client, gateway, hub = browser
    gateway.messages.put(make_stats("coimbra"))
    assert wait_until(lambda: hub.latest is not None)
    # Liga-se depois da mensagem: recebe-a na mesma, sem esperar pela próxima mudança
    with client.websocket_connect("/ws/stats") as ws:
        assert ws.receive_json()["top"] == [{"query": "coimbra", "count": 1}]


def test_cada_mudanca_e_enviada_ao_browser(browser):
    client, gateway, hub = browser
    with client.websocket_connect("/ws/stats") as ws:
        assert wait_until(lambda: len(hub.clients) == 1)
        gateway.messages.put(make_stats("coimbra"))
        assert ws.receive_json()["top"][0]["query"] == "coimbra"
        gateway.messages.put(make_stats("coimbra", barrels=(("1", 100, 2.5), ("2", 99, 0.5))))
        data = ws.receive_json()
        assert data["barrels"] == [{"id": "1", "index_size": 100, "avg_tenths": 2.5},
                                   {"id": "2", "index_size": 99, "avg_tenths": 0.5}]


def test_todos_os_browsers_recebem(browser):
    client, gateway, hub = browser
    with client.websocket_connect("/ws/stats") as ws1, client.websocket_connect("/ws/stats") as ws2:
        assert wait_until(lambda: len(hub.clients) == 2)
        gateway.messages.put(make_stats("uc"))
        assert ws1.receive_json() == ws2.receive_json()
    # Uma só subscrição na Gateway, para os dois browsers
    assert gateway.subscriptions == 1


def test_mensagem_repetida_nao_e_reenviada(browser):
    client, gateway, hub = browser
    with client.websocket_connect("/ws/stats") as ws:
        assert wait_until(lambda: len(hub.clients) == 1)
        for stats in (make_stats("a"), make_stats("a"), make_stats("b")):
            gateway.messages.put(stats)
        # O "a" repetido não chega: a seguir ao primeiro "a" vem logo o "b"
        assert ws.receive_json()["top"][0]["query"] == "a"
        assert ws.receive_json()["top"][0]["query"] == "b"


def test_browser_que_fecha_sai_da_lista(browser):
    client, gateway, hub = browser
    with client.websocket_connect("/ws/stats"):
        assert wait_until(lambda: len(hub.clients) == 1)
    assert wait_until(lambda: len(hub.clients) == 0)


def test_gateway_reinicia_browser_recebe_aviso_uma_vez_e_depois_os_dados():
    # A Gateway envia, cai (várias tentativas falhadas) e volta na mesma porta
    servicer = StatsGateway()
    server, port = start_server(servicer)
    model = Gateway(f"127.0.0.1:{port}", 1, 1, 0)
    original = app.state.stats
    app.state.stats = hub = StatsHub(model, RETRY_WAIT)
    try:
        with TestClient(app) as client, client.websocket_connect("/ws/stats") as ws:
            assert wait_until(lambda: len(hub.clients) == 1)
            servicer.messages.put(make_stats("antes"))
            assert ws.receive_json()["top"][0]["query"] == "antes"

            server.stop(grace=None).wait()
            assert ws.receive_json() == UNAVAILABLE
            time.sleep(RETRY_WAIT * 5)  # várias tentativas falhadas

            servicer = StatsGateway()
            server, _ = start_server(servicer, port)
            servicer.messages.put(make_stats("depois"))
            # Logo a seguir ao aviso vem a mensagem nova: o aviso não se repetiu
            assert ws.receive_json()["top"][0]["query"] == "depois"
    finally:
        app.state.stats = original
        model.close()
        server.stop(grace=None)


# --- Ordem e browsers lentos -------------------------------------------------

class FakeWebSocket:
    """WebSocket falso: regista o que recebe e quando, e pode demorar a receber.

    ``first_delay`` atrasa só a primeira mensagem (um browser que demora a
    ler, ex.: um telemóvel em segundo plano); ``delay`` atrasa todas. O
    ``__hash__`` fixa a ordem em que o conjunto ``clients`` os percorre, para
    o teste não depender do acaso.
    """

    def __init__(self, order, first_delay=0.0, delay=0.0):
        self.order = order
        self.first_delay = first_delay
        self.delay = delay
        self.received = []     # (segundos desde o início, mensagem)
        self.closed = False
        self.start = time.time()

    def __hash__(self):
        return self.order

    async def accept(self):
        pass

    async def send_json(self, data):
        wait = self.delay + (self.first_delay if not self.received else 0)
        await asyncio.sleep(wait)
        self.received.append((time.time() - self.start, data))

    async def close(self):
        self.closed = True


def run_with_hub(gateway_servicer, scenario, send_timeout=None):
    """Corre ``scenario(hub)`` num ciclo de eventos, com um hub verdadeiro ligado à Gateway falsa."""
    server, port = start_server(gateway_servicer)
    model = Gateway(f"127.0.0.1:{port}", 1, 1, 0)
    hub = StatsHub(model, RETRY_WAIT)
    if send_timeout is not None:
        hub.send_timeout = send_timeout

    async def main():
        hub.start(asyncio.get_running_loop())
        try:
            await scenario(hub)
        finally:
            await asyncio.to_thread(hub.stop)

    try:
        asyncio.run(main())
    finally:
        model.close()
        server.stop(grace=None)


def test_browser_lento_nao_atrasa_os_outros_nem_troca_a_ordem():
    gateway = StatsGateway()
    slow = FakeWebSocket(order=0, first_delay=0.5)      # percorrido primeiro
    fast = [FakeWebSocket(order=i) for i in range(1, 6)]

    async def scenario(hub):
        for ws in [slow, *fast]:
            await hub.connect(ws)
        gateway.messages.put(make_stats("d1"))
        gateway.messages.put(make_stats("d2"))
        await asyncio.sleep(1.5)

    run_with_hub(gateway, scenario)
    for ws in fast:
        queries = [data["top"][0]["query"] for _, data in ws.received]
        # Pela ordem certa: o painel não pode ficar com o valor antigo
        assert queries == ["d1", "d2"]
        # O d1 chega logo, sem esperar pelo browser lento
        assert ws.received[0][0] < 0.3


def test_browser_que_nao_le_e_desligado():
    gateway = StatsGateway()
    stuck = FakeWebSocket(order=0, delay=5)              # nunca chega a ler a tempo
    ok = FakeWebSocket(order=1)

    async def scenario(hub):
        await hub.connect(stuck)
        await hub.connect(ok)
        gateway.messages.put(make_stats("d1"))
        await asyncio.sleep(0.6)
        assert stuck not in hub.clients
        assert stuck.closed

    run_with_hub(gateway, scenario, send_timeout=0.2)
    assert [data["top"][0]["query"] for _, data in ok.received] == ["d1"]


def test_erro_inesperado_nao_mata_a_thread(gateway, hub_for, monkeypatch, capsys):
    # Um erro que não é do gRPC (ex.: no stats_to_dict) não pode deixar o painel congelado
    servicer, _, port = gateway
    calls = []
    real = stats_module.stats_to_dict

    def broken_once(stats):
        calls.append(stats)
        if len(calls) == 1:
            raise ValueError("erro inesperado simulado")
        return real(stats)

    monkeypatch.setattr(stats_module, "stats_to_dict", broken_once)
    hub = hub_for(f"127.0.0.1:{port}")
    servicer.messages.put(make_stats("antes"))
    # Avisa os browsers e escreve o erro no log...
    assert wait_until(lambda: hub.latest == UNAVAILABLE)
    log = capsys.readouterr()
    assert "erro inesperado" in log.out
    # O traceback vai para o stderr (traceback.print_exc)
    assert "ValueError: erro inesperado simulado" in log.err
    # ...volta a subscrever, e o stream antigo foi cancelado (a Gateway não fica com um preso)
    assert wait_until(lambda: servicer.subscriptions == 2)
    assert wait_until(lambda: servicer.active == 1)
    servicer.messages.put(make_stats("depois"))
    assert wait_until(lambda: hub.latest != UNAVAILABLE and hub.latest["top"][0]["query"] == "depois")


def test_browser_sai_da_lista_mesmo_se_o_connect_falhar(browser):
    # Se a ligação cai a meio do connect (ex.: o browser fechou logo), o browser
    # não pode ficar para sempre na lista
    client, gateway, hub = browser
    real_connect = hub.connect

    async def failing_connect(websocket):
        await real_connect(websocket)
        raise WebSocketDisconnect()

    hub.connect = failing_connect
    with client.websocket_connect("/ws/stats"):
        pass
    assert wait_until(lambda: len(hub.clients) == 0)


def test_stop_durante_a_subscricao_nao_deixa_o_stream_aberto(gateway):
    # O stop() chega enquanto a thread está a abrir um stream novo: esse stream
    # tem de ser fechado, e a thread tem de terminar
    servicer, _, port = gateway
    model = Gateway(f"127.0.0.1:{port}", 1, 1, 0)
    entered, proceed = threading.Event(), threading.Event()
    real_subscribe = model.subscribe_stats

    def slow_subscribe():
        entered.set()
        proceed.wait(2)
        return real_subscribe()

    model.subscribe_stats = slow_subscribe
    hub = StatsHub(model, RETRY_WAIT)
    hub.start(None)
    try:
        assert entered.wait(2)
        stopper = threading.Thread(target=hub.stop)
        stopper.start()
        time.sleep(0.1)       # o stop() já marcou o stopping e cancelou o stream que havia (nenhum)
        proceed.set()         # só agora o stream novo é aberto
        stopper.join(7)
        assert not hub.thread.is_alive()
        assert wait_until(lambda: servicer.active == 0)
    finally:
        model.close()


def test_erro_ao_abrir_o_stream_na_primeira_volta_nao_mata_a_thread(gateway):
    # O erro vem do próprio subscribe_stats, antes de haver stream: o self.stream ainda
    # é None, e cancelá-lo lançava AttributeError, que matava a thread na mesma
    servicer, _, port = gateway
    model = Gateway(f"127.0.0.1:{port}", 1, 1, 0)
    calls = []
    real_subscribe = model.subscribe_stats

    def failing_once():
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("erro ao abrir o stream")
        return real_subscribe()

    model.subscribe_stats = failing_once
    hub = StatsHub(model, RETRY_WAIT)
    hub.start(None)
    try:
        assert wait_until(lambda: hub.latest == UNAVAILABLE)
        # A thread continua viva e volta a subscrever
        assert wait_until(lambda: servicer.subscriptions == 1)
        servicer.messages.put(make_stats("depois"))
        assert wait_until(lambda: hub.latest != UNAVAILABLE and hub.latest["top"][0]["query"] == "depois")
        assert hub.thread.is_alive()
    finally:
        hub.stop()
        model.close()
