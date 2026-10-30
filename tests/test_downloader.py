"""Testes do downloader (``googol/downloader.py``).

O downloader fala com uma Queue verdadeira, servida por gRPC numa porta livre,
para os testes passarem pelo mesmo caminho que em produção. A internet é
falsa: o ``requests.get`` é substituído por uma função que devolve respostas
preparadas em cada teste, para os testes não dependerem da rede nem de sites
de fora.
"""
import logging
from concurrent import futures

import grpc
import pytest
import requests
from requests.structures import CaseInsensitiveDict

import downloader
import googol_pb2
import googol_pb2_grpc
from downloader import Downloader
from queue_server import UrlQueueServicer

STOPWORDS = frozenset({"de", "the"})
URL = "https://a.pt/"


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
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    googol_pb2_grpc.add_UrlQueueServicer_to_server(servicer, server)
    port = server.add_insecure_port("127.0.0.1:0")  # 0 = o sistema escolhe uma porta livre
    server.start()
    channel = grpc.insecure_channel(f"127.0.0.1:{port}")
    yield servicer, server, googol_pb2_grpc.UrlQueueStub(channel)
    channel.close()
    server.stop(grace=None)


@pytest.fixture
def queue(queue_server):
    """O servicer da Queue, para pôr URLs e ver o estado interno."""
    return queue_server[0]


@pytest.fixture
def worker(queue_server):
    """Um downloader ligado à Queue verdadeira."""
    return Downloader(queue_server[2], STOPWORDS, http_timeout=10, rpc_timeout=3)


def put(queue, *urls):
    """Põe URLs na fila, como faria a Gateway ou outro downloader."""
    queue.PutUrls(googol_pb2.PutUrlsRequest(urls=list(urls)), None)


def down_queue_stub():
    """Stub para uma Queue em baixo: a porta de um servidor que já parou."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=1))
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    server.stop(grace=None).wait()
    return googol_pb2_grpc.UrlQueueStub(grpc.insecure_channel(f"127.0.0.1:{port}"))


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

def test_queue_em_baixo_step_devolve_false_sem_excecao(web):
    _, calls = web
    worker = Downloader(down_queue_stub(), STOPWORDS, http_timeout=10, rpc_timeout=3)
    assert worker.step() is False
    assert calls == []


def test_avisa_so_quando_a_queue_cai_e_quando_volta(web, queue_server, caplog):
    worker = Downloader(down_queue_stub(), STOPWORDS, http_timeout=10, rpc_timeout=3)
    with caplog.at_level(logging.INFO, logger="downloader"):
        worker.step()
        worker.step()
        worker.step()
        worker.queue = queue_server[2]  # a Queue "volta"
        worker.step()
    messages = [record.getMessage() for record in caplog.records]
    assert sum("não responde" in m for m in messages) == 1
    assert sum("voltou" in m for m in messages) == 1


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
