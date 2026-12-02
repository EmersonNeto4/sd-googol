"""Testes do downloader (``googol/downloader.py``).

O downloader fala com uma Queue verdadeira, servida por gRPC numa porta livre,
para os testes passarem pelo mesmo caminho que em produção. A Gateway e os
barrels são falsos, mas também servidos por gRPC: a Gateway devolve a lista de
barrels que cada teste quiser, e cada barrel regista as páginas que recebe e
pode falhar de propósito. A internet também é falsa: o ``requests.get`` é
substituído por uma função que devolve respostas preparadas em cada teste,
para os testes não dependerem da rede nem de sites de fora.
"""
import logging
from concurrent import futures

import grpc
import pytest
import requests
from google.protobuf import empty_pb2
from requests.structures import CaseInsensitiveDict

import downloader
import googol_pb2
import googol_pb2_grpc
from downloader import Downloader
from queue_server import UrlQueueServicer

STOPWORDS = frozenset({"de", "the"})
URL = "https://a.pt/"
STORE_RETRIES = 3
RPC_TIMEOUT = 0.5  # curto: um barrel em baixo faz cada tentativa esperar o timeout inteiro
RECONNECT_BACKOFF = 1


def start_server(add_servicer, servicer):
    """Arranca um servidor gRPC numa porta livre. Devolve ``(server, endereço)``."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    add_servicer(servicer, server)
    port = server.add_insecure_port("127.0.0.1:0")  # 0 = o sistema escolhe uma porta livre
    server.start()
    return server, f"127.0.0.1:{port}"


def down_address():
    """Endereço de um serviço em baixo: a porta de um servidor que já parou."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=1))
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    server.stop(grace=None).wait()
    return f"127.0.0.1:{port}"


class FakeBarrel(googol_pb2_grpc.BarrelServicer):
    """Barrel falso: guarda as páginas recebidas e pode falhar as primeiras ``fail_times`` vezes."""

    def __init__(self, fail_times=0):
        self.pages = []
        self.calls = 0
        self.fail_times = fail_times

    def StorePage(self, request, context):
        """Regista a página, ou responde com erro enquanto ``fail_times`` > 0."""
        self.calls += 1
        if self.fail_times > 0:
            self.fail_times -= 1
            context.abort(grpc.StatusCode.INTERNAL, "falha simulada")
        self.pages.append(request)
        return empty_pb2.Empty()


class FakeGateway(googol_pb2_grpc.GatewayServicer):
    """Gateway falsa: o ``GetBarrels`` devolve a lista ``barrels``, que os testes mudam."""

    def __init__(self):
        self.barrels = []

    def GetBarrels(self, request, context):
        """A lista de barrels que o teste preparou."""
        return googol_pb2.BarrelList(barrels=self.barrels)


class FakeResponse:
    """Resposta HTTP falsa, com o que o downloader usa de um ``requests.Response``."""

    def __init__(self, body=b"", status=200, content_type="text/html; charset=utf-8", final_url=None):
        self.status_code = status
        self.headers = CaseInsensitiveDict({"Content-Type": content_type} if content_type else {})
        self.url = final_url
        self.body = body
        self.content_read = False

    @property
    def content(self):
        """O corpo da resposta; regista que foi lido."""
        self.content_read = True
        return self.body

    def raise_for_status(self):
        """Como no ``requests``: 4xx e 5xx lançam ``HTTPError``."""
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} para {self.url}", response=self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def html_page(*links, title="Página"):
    """HTML em bytes com um título e um link por cada URL dado."""
    anchors = "".join(f'<a href="{link}">x</a>' for link in links)
    return f"<html><head><title>{title}</title></head><body><p>texto</p>{anchors}</body></html>".encode()


@pytest.fixture
def web(monkeypatch):
    """Internet falsa. Devolve ``(pages, calls)``.

    ``pages``: URL -> ``FakeResponse`` ou exceção a lançar.
    ``calls``: lista de ``(url, kwargs)`` de cada ``requests.get``.
    """
    pages = {}
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        result = pages[url]
        if isinstance(result, Exception):
            raise result
        if result.url is None:
            result.url = url  # sem redirecionamento, o URL final é o pedido
        return result

    monkeypatch.setattr(downloader.requests, "get", fake_get)
    return pages, calls


@pytest.fixture
def queue_server():
    """Uma Queue verdadeira numa porta livre. Devolve ``(servicer, server, stub)``."""
    servicer = UrlQueueServicer(timeout=30, max_retries=3)
    server, address = start_server(googol_pb2_grpc.add_UrlQueueServicer_to_server, servicer)
    channel = grpc.insecure_channel(address)
    yield servicer, server, googol_pb2_grpc.UrlQueueStub(channel)
    channel.close()
    server.stop(grace=None)


@pytest.fixture
def queue(queue_server):
    """O servicer da Queue, para pôr URLs e ver o estado interno."""
    return queue_server[0]


@pytest.fixture
def barrels():
    """Dois barrels falsos a funcionar. Devolve ``{id: (servicer, BarrelInfo)}``."""
    servers = []
    result = {}
    for barrel_id in ("b1", "b2"):
        servicer = FakeBarrel()
        server, address = start_server(googol_pb2_grpc.add_BarrelServicer_to_server, servicer)
        servers.append(server)
        result[barrel_id] = (servicer, googol_pb2.BarrelInfo(id=barrel_id, address=address, ready=True))
    yield result
    for server in servers:
        server.stop(grace=None)


@pytest.fixture
def gateway(barrels):
    """Gateway falsa que começa com o barrel ``b1``. Devolve ``(servicer, stub)``."""
    servicer = FakeGateway()
    servicer.barrels = [barrels["b1"][1]]
    server, address = start_server(googol_pb2_grpc.add_GatewayServicer_to_server, servicer)
    channel = grpc.insecure_channel(address)
    yield servicer, googol_pb2_grpc.GatewayStub(channel)
    channel.close()
    server.stop(grace=None)


def make_worker(queue_stub, gateway_stub):
    """Um downloader com a configuração dos testes."""
    return Downloader(queue_stub, gateway_stub, STOPWORDS, http_timeout=10,
                      rpc_timeout=RPC_TIMEOUT, store_retries=STORE_RETRIES,
                      reconnect_backoff=RECONNECT_BACKOFF)


@pytest.fixture
def worker(queue_server, gateway):
    """Um downloader ligado à Queue verdadeira e à Gateway falsa."""
    return make_worker(queue_server[2], gateway[1])


def put(queue, *urls):
    """Põe URLs na fila, como faria a Gateway ou outro downloader."""
    queue.PutUrls(googol_pb2.PutUrlsRequest(urls=list(urls)), None)


# --------------------------------------------------------------------------
# Ciclo normal
# --------------------------------------------------------------------------

def test_fila_vazia_nao_faz_download(worker, web):
    _, calls = web
    assert worker.step() is False
    assert calls == []


def test_pagina_html_links_vao_para_a_fila_e_o_url_leva_ack(worker, web, queue):
    pages, _ = web
    pages[URL] = FakeResponse(html_page("/um", "https://b.pt/dois"))
    put(queue, URL)
    assert worker.step() is True
    assert list(queue.pending) == ["https://a.pt/um", "https://b.pt/dois"]
    assert queue.in_progress == {}       # Ack: já não está em processamento
    assert queue.failures == {}


def test_download_usa_timeout_user_agent_e_stream(worker, web, queue):
    pages, calls = web
    pages[URL] = FakeResponse(html_page())
    put(queue, URL)
    worker.step()
    [(url, kwargs)] = calls
    assert url == URL
    assert kwargs["timeout"] == 10
    assert kwargs["stream"] is True
    assert "Googol" in kwargs["headers"]["User-Agent"]


def test_links_ja_vistos_nao_voltam_a_fila(worker, web, queue):
    pages, _ = web
    pages[URL] = FakeResponse(html_page("https://b.pt/", "https://c.pt/"))
    pages["https://b.pt/"] = FakeResponse(html_page(URL, "https://c.pt/", "https://d.pt/"))
    put(queue, URL)
    worker.step()
    worker.step()
    assert list(queue.pending) == ["https://c.pt/", "https://d.pt/"]


@pytest.mark.parametrize("content_type", ["text/html", "Text/HTML; charset=ISO-8859-1",
                                          "application/xhtml+xml"])
def test_aceita_os_tipos_html(worker, web, queue, content_type):
    pages, _ = web
    pages[URL] = FakeResponse(html_page("/um"), content_type=content_type)
    put(queue, URL)
    worker.step()
    assert list(queue.pending) == ["https://a.pt/um"]


def test_redirecionamento_links_partem_do_url_final_e_o_ack_usa_o_original(worker, web, queue):
    pages, _ = web
    pages["http://a.pt/velho"] = FakeResponse(html_page("pagina"), final_url="https://novo.pt/dir/")
    put(queue, "http://a.pt/velho")
    worker.step()
    assert list(queue.pending) == ["https://novo.pt/dir/pagina"]
    assert queue.in_progress == {}


# --------------------------------------------------------------------------
# Falhas do download
# --------------------------------------------------------------------------

@pytest.mark.parametrize("status", [404, 500, 503])
def test_erro_http_da_fail(worker, web, queue, status, caplog):
    pages, _ = web
    pages[URL] = FakeResponse(html_page("/um"), status=status)
    put(queue, URL)
    with caplog.at_level(logging.WARNING, logger="downloader"):
        assert worker.step() is True
    assert f"HTTP {status}" in caplog.text  # o log diz qual foi o erro
    assert list(queue.pending) == [URL]  # voltou à fila
    assert queue.failures == {URL: 1}
    assert queue.in_progress == {}


@pytest.mark.parametrize("error", [requests.Timeout("lento"), requests.ConnectionError("sem rede"),
                                   requests.TooManyRedirects("ciclo"), requests.exceptions.InvalidURL("mau")])
def test_timeout_e_falhas_de_rede_dao_fail(worker, web, queue, error):
    pages, _ = web
    pages[URL] = error
    put(queue, URL)
    assert worker.step() is True
    assert list(queue.pending) == [URL]
    assert queue.failures == {URL: 1}


def test_url_que_falha_sempre_acaba_por_ser_abandonado(worker, web, queue):
    pages, calls = web
    pages[URL] = requests.ConnectionError("sem rede")
    put(queue, URL)
    for _ in range(5):
        worker.step()
    assert len(calls) == 4  # 1 tentativa + 3 regressos (QUEUE_MAX_RETRIES)
    assert list(queue.pending) == [] and queue.in_progress == {}


@pytest.mark.parametrize("content_type", ["application/pdf", "image/png", ""])
def test_nao_html_leva_ack_sem_descarregar_o_corpo(worker, web, queue, content_type):
    pages, _ = web
    response = FakeResponse(b"%PDF-1.4 ...", content_type=content_type)
    pages[URL] = response
    put(queue, URL)
    assert worker.step() is True
    assert response.content_read is False
    assert list(queue.pending) == [] and queue.in_progress == {} and queue.failures == {}


# --------------------------------------------------------------------------
# Queue em baixo e erros inesperados: o downloader nunca para
# --------------------------------------------------------------------------

def test_queue_em_baixo_step_devolve_false_sem_excecao(web, gateway):
    _, calls = web
    worker = make_worker(googol_pb2_grpc.UrlQueueStub(grpc.insecure_channel(down_address())), gateway[1])
    assert worker.step() is False
    assert calls == []


def test_avisa_so_quando_a_queue_cai_e_quando_volta(web, queue_server, gateway, caplog):
    worker = make_worker(googol_pb2_grpc.UrlQueueStub(grpc.insecure_channel(down_address())), gateway[1])
    with caplog.at_level(logging.INFO, logger="downloader"):
        worker.step()
        worker.step()
        worker.step()
        worker.queue = queue_server[2]  # a Queue "volta"
        worker.step()
    messages = [record.getMessage() for record in caplog.records]
    assert sum("Queue não responde" in m for m in messages) == 1
    assert sum("Queue: de novo disponível" in m for m in messages) == 1


def test_queue_cai_a_meio_do_url_sem_excecao(worker, queue_server, monkeypatch):
    servicer, server, _ = queue_server
    put(servicer, URL)

    def queue_dies_during_download(url, **kwargs):
        server.stop(grace=None).wait()
        return FakeResponse(html_page("/um"), final_url=url)

    monkeypatch.setattr(downloader.requests, "get", queue_dies_during_download)
    assert worker.step() is True
    assert URL in servicer.in_progress  # sem Ack: o timer da Queue devolve-o à fila


def test_erro_inesperado_no_parsing_nao_para_o_downloader(worker, web, queue, monkeypatch):
    pages, _ = web
    pages[URL] = FakeResponse(html_page())
    pages["https://b.pt/"] = FakeResponse(html_page("/um"))
    real_parse = downloader.parsing.parse_page
    parsed = []

    def parse_fails_the_first_time(url, content, stopwords):
        parsed.append(url)
        if len(parsed) == 1:
            raise RecursionError("HTML demasiado profundo")
        return real_parse(url, content, stopwords)

    monkeypatch.setattr(downloader.parsing, "parse_page", parse_fails_the_first_time)
    put(queue, URL, "https://b.pt/")
    assert worker.step() is True
    assert URL in queue.in_progress  # sem Ack: fica para o timer
    assert worker.step() is True     # o downloader continua com o URL seguinte
    assert list(queue.pending) == ["https://b.pt/um"]


# --------------------------------------------------------------------------
# Lista de barrels: sem barrels, o downloader não tira URLs da fila
# --------------------------------------------------------------------------

def test_sem_barrels_nao_tira_urls_da_fila(worker, web, queue, gateway):
    _, calls = web
    gateway[0].barrels = []
    put(queue, URL)
    assert worker.step() is False
    assert list(queue.pending) == [URL] and queue.in_progress == {}  # o URL não gastou tentativas
    assert calls == []


def test_gateway_em_baixo_nao_tira_urls_da_fila(web, queue_server, queue):
    _, calls = web
    worker = make_worker(queue_server[2], googol_pb2_grpc.GatewayStub(grpc.insecure_channel(down_address())))
    put(queue, URL)
    assert worker.step() is False
    assert list(queue.pending) == [URL] and queue.in_progress == {}
    assert calls == []


def test_avisa_so_quando_deixa_de_haver_barrels_e_quando_voltam(worker, web, gateway, barrels, caplog):
    registered = gateway[0].barrels
    gateway[0].barrels = []
    with caplog.at_level(logging.INFO, logger="downloader"):
        worker.step()
        worker.step()
        gateway[0].barrels = registered
        worker.step()
    messages = [record.getMessage() for record in caplog.records]
    assert sum("nenhum barrel registado" in m for m in messages) == 1
    assert sum("barrels: de novo disponível" in m for m in messages) == 1


# --------------------------------------------------------------------------
# Multicast fiável: StorePage em TODOS os barrels antes do Ack
# --------------------------------------------------------------------------

def test_pagina_chega_a_todos_os_barrels_com_os_campos_certos(worker, web, queue, gateway, barrels):
    pages, _ = web
    b1, b2 = barrels["b1"][0], barrels["b2"][0]
    gateway[0].barrels = [barrels["b1"][1], barrels["b2"][1]]
    pages[URL] = FakeResponse(html_page("/um", title="Googol"))
    put(queue, URL)
    assert worker.step() is True
    for barrel in (b1, b2):
        [page] = barrel.pages
        assert page.url == URL
        assert page.title == "Googol"
        assert page.quote == "texto"
        assert list(page.words) == ["googol", "texto"]
        assert list(page.links) == ["https://a.pt/um"]
    assert list(queue.pending) == ["https://a.pt/um"] and queue.in_progress == {}  # PutUrls e Ack


def test_barrel_a_recuperar_tambem_recebe(worker, web, queue, gateway, barrels):
    pages, _ = web
    recovering = googol_pb2.BarrelInfo(id="b2", address=barrels["b2"][1].address, ready=False)
    gateway[0].barrels = [barrels["b1"][1], recovering]
    pages[URL] = FakeResponse(html_page())
    put(queue, URL)
    worker.step()
    assert len(barrels["b2"][0].pages) == 1
    assert queue.in_progress == {}


def test_barrel_que_falha_algumas_vezes_e_repetido_e_o_url_leva_ack(worker, web, queue, gateway, barrels):
    pages, _ = web
    b2 = barrels["b2"][0]
    b2.fail_times = STORE_RETRIES  # falha 3 vezes e confirma à 4.ª, a última tentativa
    gateway[0].barrels = [barrels["b1"][1], barrels["b2"][1]]
    pages[URL] = FakeResponse(html_page("/um"))
    put(queue, URL)
    worker.step()
    assert b2.calls == 1 + STORE_RETRIES
    assert len(b2.pages) == 1
    assert queue.in_progress == {} and queue.failures == {}  # Ack


def test_barrel_que_nunca_confirma_da_fail_sem_putUrls(worker, web, queue, gateway, barrels):
    pages, _ = web
    b1, b2 = barrels["b1"][0], barrels["b2"][0]
    b2.fail_times = 100
    gateway[0].barrels = [barrels["b1"][1], barrels["b2"][1]]
    pages[URL] = FakeResponse(html_page("/um"))
    put(queue, URL)
    assert worker.step() is True
    assert b2.calls == 1 + STORE_RETRIES  # desiste do barrel ao fim das repetições
    assert len(b1.pages) == 1             # o outro barrel recebeu
    assert list(queue.pending) == [URL]   # FailUrl: volta à fila, e os links não entraram
    assert queue.failures == {URL: 1}


def test_barrel_em_baixo_da_fail(worker, web, queue, gateway, barrels):
    pages, _ = web
    dead = googol_pb2.BarrelInfo(id="morto", address=down_address(), ready=True)
    gateway[0].barrels = [barrels["b1"][1], dead]
    pages[URL] = FakeResponse(html_page("/um"))
    put(queue, URL)
    assert worker.step() is True
    assert list(queue.pending) == [URL] and queue.failures == {URL: 1}


def test_url_repetido_depois_de_falhar_fica_igual_nos_barrels_que_ja_o_tinham(worker, web, queue, gateway, barrels):
    pages, _ = web
    b1, b2 = barrels["b1"][0], barrels["b2"][0]
    b2.fail_times = 1 + STORE_RETRIES  # falha o primeiro envio inteiro, confirma no segundo
    gateway[0].barrels = [barrels["b1"][1], barrels["b2"][1]]
    pages[URL] = FakeResponse(html_page("/um"))
    put(queue, URL)
    worker.step()  # b2 não confirma: FailUrl
    worker.step()  # o URL volta e desta vez b2 confirma
    assert len(b2.pages) == 1
    assert b1.pages[0] == b1.pages[1]  # b1 recebeu a mesma página duas vezes (StorePage é idempotente)
    assert queue.in_progress == {} and list(queue.pending) == ["https://a.pt/um"]


def test_lista_de_barrels_e_pedida_para_cada_url(worker, web, queue, gateway, barrels):
    pages, _ = web
    b1, b2 = barrels["b1"][0], barrels["b2"][0]
    gateway[0].barrels = [barrels["b1"][1], barrels["b2"][1]]
    pages[URL] = FakeResponse(html_page())
    pages["https://b.pt/"] = FakeResponse(html_page())
    put(queue, URL, "https://b.pt/")
    worker.step()
    gateway[0].barrels = [barrels["b1"][1]]  # a Gateway tirou o b2 da lista
    worker.step()
    assert [p.url for p in b1.pages] == [URL, "https://b.pt/"]
    assert [p.url for p in b2.pages] == [URL]
    assert queue.in_progress == {} and queue.failures == {}


def test_canal_de_cada_barrel_tem_espera_maxima(worker, web, queue, barrels, monkeypatch):
    # Issue #66: sem o limite, um barrel que volta de uma falha longa fica cerca de 1 minuto sem páginas
    created = []
    original = downloader.config.channel

    def channel(address, backoff):
        created.append((address, backoff))
        return original(address, backoff)

    monkeypatch.setattr(downloader.config, "channel", channel)
    pages, _ = web
    pages[URL] = FakeResponse(html_page())
    put(queue, URL)
    assert worker.step() is True
    assert created == [(barrels["b1"][1].address, RECONNECT_BACKOFF)]


def test_canal_de_cada_barrel_e_reaproveitado(worker, web, queue, barrels):
    pages, _ = web
    pages[URL] = FakeResponse(html_page())
    pages["https://b.pt/"] = FakeResponse(html_page())
    put(queue, URL, "https://b.pt/")
    worker.step()
    stub = worker.barrel_stubs[barrels["b1"][1].address]
    worker.step()
    assert worker.barrel_stubs == {barrels["b1"][1].address: stub}


@pytest.mark.parametrize("response", [FakeResponse(b"%PDF", content_type="application/pdf"),
                                      FakeResponse(b"", status=404)])
def test_pagina_nao_indexada_nao_vai_para_os_barrels(worker, web, queue, barrels, response):
    pages, _ = web
    pages[URL] = response
    put(queue, URL)
    worker.step()
    assert barrels["b1"][0].calls == 0
