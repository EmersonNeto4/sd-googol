"""Testes do model do servidor Web (``googol/web/models.py``): o acesso à Gateway.

A Gateway é falsa, mas servida por gRPC numa porta livre, para os pedidos
passarem pelo mesmo caminho que em produção (stub, canal, timeout, erros).
Pode falhar de propósito as primeiras ``fail_times`` chamadas, para testar o retry.
"""
import os
import time
from concurrent import futures

import grpc
import pytest
from google.protobuf import empty_pb2

import googol_pb2
import googol_pb2_grpc
from web.models import GATEWAY_MESSAGES, Gateway, GatewayUnavailable

RPC_TIMEOUT = 1
RETRIES = 3
RETRY_WAIT = 0  # nos testes não vale a pena esperar entre tentativas


def start_server(servicer):
    """Arranca a Gateway falsa numa porta livre. Devolve ``(server, endereço)``."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    googol_pb2_grpc.add_GatewayServicer_to_server(servicer, server)
    port = server.add_insecure_port("127.0.0.1:0")  # 0 = o sistema escolhe uma porta livre
    server.start()
    return server, f"127.0.0.1:{port}"


def down_address():
    """Endereço de uma Gateway em baixo: a porta de um servidor que já parou."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=1))
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    server.stop(grace=None).wait()
    return f"127.0.0.1:{port}"


class FakeGateway(googol_pb2_grpc.GatewayServicer):
    """Gateway falsa: regista os pedidos e responde com ``total`` resultados inventados.

    As primeiras ``fail_times`` chamadas respondem com ``UNAVAILABLE``, como a
    Gateway verdadeira quando não há barrels ou a fila está em baixo.
    """

    def __init__(self, total=25, fail_times=0, delay=0):
        self.total = total
        self.fail_times = fail_times
        self.delay = delay  # segundos de espera antes de responder (Gateway lenta)
        self.backlinks = ["https://b.pt/", "https://c.pt/"]  # resposta do GetBacklinks
        self.fail_message = "Nenhum barrel disponível"  # o motivo das falhas
        self.calls = 0
        self.requests = []

    def _maybe_fail(self, context):
        """Conta a chamada, espera ``delay`` segundos e falha enquanto ``fail_times`` > 0."""
        self.calls += 1
        time.sleep(self.delay)
        if self.fail_times > 0:
            self.fail_times -= 1
            context.abort(grpc.StatusCode.UNAVAILABLE, self.fail_message)

    def IndexUrl(self, request, context):
        """Regista o URL pedido."""
        self._maybe_fail(context)
        self.requests.append(request)
        return empty_pb2.Empty()

    def Search(self, request, context):
        """Devolve a página pedida de ``total`` resultados, 10 de cada vez."""
        self._maybe_fail(context)
        self.requests.append(request)
        first = request.page * 10
        results = [googol_pb2.SearchResult(url=f"https://a.pt/{i}", title=f"Página {i}",
                                           quote="citação", backlink_count=self.total - i)
                   for i in range(first, min(first + 10, self.total))]
        return googol_pb2.SearchResponse(results=results, total=self.total)

    def GetBacklinks(self, request, context):
        """As páginas da lista ``backlinks`` apontam para qualquer URL."""
        self._maybe_fail(context)
        self.requests.append(request)
        return googol_pb2.UrlList(urls=self.backlinks)


@pytest.fixture
def fake():
    """A Gateway falsa, para cada teste mudar ``total`` ou ``fail_times``."""
    return FakeGateway()


@pytest.fixture
def gateway(fake):
    """O model ligado à Gateway falsa."""
    server, address = start_server(fake)
    model = Gateway(address, RPC_TIMEOUT, RETRIES, RETRY_WAIT)
    yield model
    model.close()
    server.stop(grace=None)


def test_pesquisa_devolve_a_primeira_pagina(gateway, fake):
    page = gateway.search("universidade coimbra")
    # Os termos são separados por espaços antes de irem para a Gateway
    assert list(fake.requests[0].terms) == ["universidade", "coimbra"]
    assert fake.requests[0].page == 0
    assert page.query == "universidade coimbra"
    assert len(page.results) == 10
    assert page.results[0].title == "Página 0"
    assert page.total == 25
    assert page.pages == 3
    assert not page.has_previous
    assert page.has_next


def test_pesquisa_pede_a_pagina_indicada(gateway, fake):
    page = gateway.search("coimbra", page=2)
    assert fake.requests[0].page == 2
    # A última página só tem os 5 resultados que sobram
    assert len(page.results) == 5
    assert page.has_previous
    assert not page.has_next


def test_pesquisa_sem_resultados(gateway, fake):
    fake.total = 0
    page = gateway.search("nada")
    assert page.results == []
    assert page.pages == 0
    assert not page.has_previous
    assert not page.has_next


def test_indexar_envia_o_url(gateway, fake):
    gateway.index_url("https://www.uc.pt/")
    assert fake.requests[0].url == "https://www.uc.pt/"


def test_backlinks_devolve_a_lista_de_urls(gateway, fake):
    assert gateway.backlinks("https://a.pt/") == ["https://b.pt/", "https://c.pt/"]
    assert fake.requests[0].url == "https://a.pt/"


def test_repete_o_pedido_quando_a_gateway_falha(gateway, fake):
    # Falha 2 vezes e responde à 3.ª: o utilizador não chega a ver o erro
    fake.fail_times = 2
    page = gateway.search("coimbra")
    assert fake.calls == 3
    assert page.total == 25


def test_desiste_ao_fim_das_tentativas(gateway, fake):
    fake.fail_times = RETRIES
    with pytest.raises(GatewayUnavailable) as error:
        gateway.index_url("https://www.uc.pt/")
    assert fake.calls == RETRIES
    # O motivo dado pela Gateway aparece na mensagem para o utilizador
    assert "Nenhum barrel disponível" in str(error.value)


def test_gateway_em_baixo_da_erro_tratado():
    # Timeout maior do que o RPC_TIMEOUT: no Windows, ligar a uma porta fechada demora
    # cerca de 2 s (o sistema repete a tentativa antes de desistir). Com 1 s, o pedido
    # acabava em DEADLINE_EXCEEDED ("não respondeu a tempo") antes de ver a recusa. No
    # macOS e no Linux a recusa é imediata, por isso o teste não fica mais lento.
    model = Gateway(down_address(), 10, RETRIES, RETRY_WAIT)
    try:
        with pytest.raises(GatewayUnavailable) as error:
            model.search("coimbra")
        # Frase simples para o utilizador, sem o texto técnico do gRPC nem o endereço da Gateway
        assert "não foi possível ligar à Gateway" in str(error.value)
        assert "127.0.0.1" not in str(error.value)
        assert "failed to connect" not in str(error.value)
        with pytest.raises(GatewayUnavailable):
            model.backlinks("https://a.pt/")
    finally:
        model.close()


def test_sem_tentativas_nao_rebenta():
    # WEB_RETRIES=0 é uma configuração errada, mas não pode dar NameError
    model = Gateway(down_address(), RPC_TIMEOUT, 0, RETRY_WAIT)
    try:
        with pytest.raises(GatewayUnavailable):
            model.index_url("https://www.uc.pt/")
    finally:
        model.close()


def test_gateway_lenta_nao_repete_o_pedido(fake):
    # Gateway viva mas lenta: cada tentativa esperava o timeout inteiro.
    # Desiste à primeira, em vez de 3 x timeout + 2 x espera.
    fake.delay = 0.5
    server, address = start_server(fake)
    model = Gateway(address, 0.1, RETRIES, 0.2)
    try:
        start = time.time()
        with pytest.raises(GatewayUnavailable) as error:
            model.search("coimbra")
        assert fake.calls == 1
        assert time.time() - start < 0.4
        assert "a Gateway não respondeu a tempo" in str(error.value)
    finally:
        model.close()
        server.stop(grace=None)


def test_mensagem_da_gateway_fora_da_lista_nao_chega_ao_utilizador(gateway, fake):
    # Qualquer texto que não seja uma das mensagens da Gateway pode trazer detalhes
    # internos: passa à frase genérica
    fake.fail_times = RETRIES
    fake.fail_message = "keepalive watchdog timeout ipv4:10.0.0.1:50051"
    with pytest.raises(GatewayUnavailable) as error:
        gateway.search("coimbra")
    assert "não foi possível ligar à Gateway" in str(error.value)
    assert "10.0.0.1" not in str(error.value)


@pytest.mark.parametrize("message", sorted(GATEWAY_MESSAGES))
def test_lista_branca_igual_as_mensagens_do_gateway_py(message):
    # Se alguém mudar o texto no gateway.py sem mudar a lista, a mensagem útil
    # passava a genérica sem ninguém dar por isso
    path = os.path.join(os.path.dirname(__file__), "..", "googol", "gateway.py")
    with open(path, encoding="utf-8") as f:
        assert f'"{message}")' in f.read()
