"""Testes da Gateway (``googol/gateway.py``).

O barrel é falso, mas servido por gRPC numa porta livre, para a Gateway lhe
falar pelo mesmo caminho que em produção. A verificação periódica dos barrels
(``check_barrels``) fica com um intervalo muito grande, para não interferir:
os testes veem só o que a Gateway faz no próprio registo.
"""
from concurrent import futures

import grpc
import pytest
from google.protobuf import empty_pb2

import googol_pb2
import googol_pb2_grpc
from gateway import GatewayServicer
from test_web_models import down_address

# Intervalo da verificação periódica: grande, para nunca correr durante um teste
NO_STATUS_CHECKS = 100


class FakeBarrel(googol_pb2_grpc.BarrelServicer):
    """Barrel falso: o ``GetStatus`` responde com ``index_size`` palavras."""

    def __init__(self, index_size):
        self.index_size = index_size

    def GetStatus(self, request, context):
        """O tamanho do índice escolhido pelo teste."""
        return googol_pb2.BarrelStatus(id="2", index_size=self.index_size, page_count=1)


@pytest.fixture
def barrel_address():
    """Um barrel falso com 42 palavras no índice, numa porta livre. Devolve o endereço."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    googol_pb2_grpc.add_BarrelServicer_to_server(FakeBarrel(42), server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    yield f"127.0.0.1:{port}"
    server.stop(grace=None)


@pytest.fixture
def gateway():
    """Uma Gateway sem Queue (não é usada nestes testes) e sem verificações periódicas."""
    return GatewayServicer(down_address(), frozenset(), rpc_timeout=1, status_interval=NO_STATUS_CHECKS,
                           reconnect_backoff=1)


def barrel_stats(gateway):
    """As estatísticas dos barrels, como os clientes as recebem: ``{id: palavras}``."""
    return {b.id: b.index_size for b in gateway.build_stats().barrels}


def test_barrel_pronto_aparece_logo_com_o_tamanho_do_indice(gateway, barrel_address):
    # Sem isto, o barrel aparecia com 0 palavras até à verificação seguinte (2 s),
    # e no painel parecia que tinha perdido o índice
    gateway.RegisterBarrel(googol_pb2.BarrelInfo(id="2", address=barrel_address, ready=True), None)
    assert barrel_stats(gateway) == {"2": 42}


def test_barrel_a_recuperar_nao_aparece_nas_estatisticas(gateway, barrel_address):
    # Só os barrels prontos contam como ativos
    gateway.RegisterBarrel(googol_pb2.BarrelInfo(id="2", address=barrel_address, ready=False), None)
    assert barrel_stats(gateway) == {}


def test_barrel_que_passa_a_pronto_aparece_com_o_tamanho(gateway, barrel_address):
    gateway.RegisterBarrel(googol_pb2.BarrelInfo(id="2", address=barrel_address, ready=False), None)
    gateway.RegisterBarrel(googol_pb2.BarrelInfo(id="2", address=barrel_address, ready=True), None)
    assert barrel_stats(gateway) == {"2": 42}


def test_registo_nao_falha_se_o_barrel_nao_responder_ao_estado(gateway):
    # Se o GetStatus falhar, o registo continua; o tamanho fica para a verificação seguinte
    gateway.RegisterBarrel(googol_pb2.BarrelInfo(id="2", address=down_address(), ready=True), None)
    assert barrel_stats(gateway) == {"2": 0}
