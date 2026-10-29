"""Testes da UrlQueue (``googol/queue_server.py``).

A maior parte chama os métodos do ``UrlQueueServicer`` diretamente, sem rede:
são rápidos e não dependem de portas livres. O último teste de cada grupo usa um
servidor gRPC verdadeiro, para confirmar que o serviço funciona pela rede.
"""
import threading
import time
from concurrent import futures

import grpc
import pytest
from google.protobuf import empty_pb2

import googol_pb2
import googol_pb2_grpc
from queue_server import UrlQueueServicer, normalize

SEED = "https://www.uc.pt/"
MAX_RETRIES = 3


def put(queue, urls, priority=False):
    """Chama o PutUrls como faria um cliente gRPC."""
    queue.PutUrls(googol_pb2.PutUrlsRequest(urls=urls, priority=priority), None)


def take(queue):
    """Chama o TakeUrl como faria um downloader e devolve o URL ("" = fila vazia)."""
    return queue.TakeUrl(empty_pb2.Empty(), None).url


def ack(queue, url):
    """Chama o AckUrl como faria um downloader que acabou o URL."""
    queue.AckUrl(googol_pb2.Url(url=url), None)


def fail(queue, url):
    """Chama o FailUrl como faria um downloader que não conseguiu o URL."""
    queue.FailUrl(googol_pb2.Url(url=url), None)


@pytest.fixture
def queue():
    """Uma Queue nova, sem URL inicial."""
    return UrlQueueServicer(timeout=30, max_retries=MAX_RETRIES)


@pytest.fixture
def grpc_queue():
    """Uma Queue servida por um servidor gRPC verdadeiro numa porta livre.

    Devolve ``(servicer, stub)``: o stub fala com o servidor pela rede e o
    servicer permite verificar o estado interno.
    """
    servicer = UrlQueueServicer(timeout=30, max_retries=MAX_RETRIES)
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    googol_pb2_grpc.add_UrlQueueServicer_to_server(servicer, server)
    port = server.add_insecure_port("127.0.0.1:0")  # 0 = o sistema escolhe uma porta livre
    server.start()
    channel = grpc.insecure_channel(f"127.0.0.1:{port}")
    yield servicer, googol_pb2_grpc.UrlQueueStub(channel)
    channel.close()
    server.stop(grace=None)


# --------------------------------------------------------------------------
# Passo 1: servidor
# --------------------------------------------------------------------------

def test_servidor_responde_aos_4_rpcs(grpc_queue):
    _, stub = grpc_queue
    stub.PutUrls(googol_pb2.PutUrlsRequest(urls=[]), timeout=3)
    stub.TakeUrl(empty_pb2.Empty(), timeout=3)
    stub.AckUrl(googol_pb2.Url(url=SEED), timeout=3)
    stub.FailUrl(googol_pb2.Url(url=SEED), timeout=3)


# --------------------------------------------------------------------------
# Passo 2: fila "por processar" e PutUrls
# --------------------------------------------------------------------------

def test_seed_entra_na_fila():
    assert list(UrlQueueServicer(timeout=30, max_retries=MAX_RETRIES, seed=SEED).pending) == [SEED]


def test_sem_seed_a_fila_comeca_vazia(queue):
    assert list(queue.pending) == []


def test_urls_entram_no_fim_pela_ordem(queue):
    put(queue, ["https://a.pt/", "https://b.pt/"])
    put(queue, ["https://c.pt/"])
    assert list(queue.pending) == ["https://a.pt/", "https://b.pt/", "https://c.pt/"]


def test_url_ja_visto_e_ignorado(queue):
    put(queue, ["https://a.pt/"])
    put(queue, ["https://a.pt/", "https://b.pt/"])
    assert list(queue.pending) == ["https://a.pt/", "https://b.pt/"]


def test_duplicados_no_mesmo_pedido_entram_uma_vez(queue):
    put(queue, ["https://a.pt/", "https://a.pt/"])
    put(queue, ["https://p.pt/", "https://p.pt/"], priority=True)
    assert list(queue.pending) == ["https://p.pt/", "https://a.pt/"]


@pytest.mark.parametrize("raw, expected", [
    ("https://a.pt/pagina#secao", "https://a.pt/pagina"),
    ("  https://a.pt/  ", "https://a.pt/"),
    ("http://a.pt/", "http://a.pt/"),
    ("mailto:alguem@uc.pt", None),
    ("javascript:void(0)", None),
    ("", None),
])
def test_normalize(raw, expected):
    assert normalize(raw) == expected


def test_fragmentos_da_mesma_pagina_sao_um_so_url(queue):
    put(queue, ["https://a.pt/#um", "https://a.pt/#dois", "https://a.pt/"])
    assert list(queue.pending) == ["https://a.pt/"]


def test_urls_que_nao_sao_http_sao_ignorados(queue):
    put(queue, ["mailto:alguem@uc.pt", "tel:239000000", "https://a.pt/"])
    assert list(queue.pending) == ["https://a.pt/"]


def test_prioridade_vai_para_o_inicio_pela_ordem_pedida(queue):
    put(queue, ["https://a.pt/", "https://b.pt/"])
    put(queue, ["https://p1.pt/", "https://p2.pt/"], priority=True)
    assert list(queue.pending) == ["https://p1.pt/", "https://p2.pt/", "https://a.pt/", "https://b.pt/"]


def test_prioridade_aceita_url_ja_visto(queue):
    put(queue, ["https://a.pt/"])
    queue.pending.clear()  # como se já tivesse sido processado
    put(queue, ["https://a.pt/"], priority=True)
    assert list(queue.pending) == ["https://a.pt/"]


def test_prioridade_passa_para_o_inicio_um_url_que_ja_estava_na_fila(queue):
    put(queue, ["https://a.pt/", "https://b.pt/", "https://c.pt/"])
    put(queue, ["https://c.pt/"], priority=True)
    assert list(queue.pending) == ["https://c.pt/", "https://a.pt/", "https://b.pt/"]


def test_putUrls_em_paralelo_nao_duplica(queue):
    """8 threads a enviar os mesmos 200 URLs: cada um entra uma só vez."""
    urls = [f"https://site{i}.pt/" for i in range(200)]
    threads = [threading.Thread(target=put, args=(queue, urls)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(queue.pending) == sorted(urls)


def test_putUrls_pela_rede(grpc_queue):
    servicer, stub = grpc_queue
    stub.PutUrls(googol_pb2.PutUrlsRequest(urls=["https://a.pt/"]), timeout=3)
    stub.PutUrls(googol_pb2.PutUrlsRequest(urls=["https://p.pt/"], priority=True), timeout=3)
    assert list(servicer.pending) == ["https://p.pt/", "https://a.pt/"]


# --------------------------------------------------------------------------
# Passo 3: fila "em processamento", TakeUrl e timers
# --------------------------------------------------------------------------

def test_take_entrega_pela_ordem_da_fila(queue):
    put(queue, ["https://a.pt/", "https://b.pt/"])
    put(queue, ["https://p.pt/"], priority=True)
    assert [take(queue), take(queue), take(queue)] == ["https://p.pt/", "https://a.pt/", "https://b.pt/"]


def test_take_com_a_fila_vazia_devolve_url_vazio(queue):
    assert take(queue) == ""


def test_take_passa_o_url_para_em_processamento(queue):
    put(queue, ["https://a.pt/"])
    take(queue)
    assert list(queue.pending) == []
    assert list(queue.in_progress) == ["https://a.pt/"]


def test_timer_expirado_volta_a_fila():
    queue = UrlQueueServicer(timeout=0.1, max_retries=MAX_RETRIES)
    put(queue, ["https://a.pt/"])
    assert take(queue) == "https://a.pt/"
    time.sleep(0.2)
    assert take(queue) == "https://a.pt/"  # expirou e foi entregue outra vez


def test_timer_por_expirar_nao_volta():
    queue = UrlQueueServicer(timeout=30, max_retries=MAX_RETRIES)
    put(queue, ["https://a.pt/"])
    take(queue)
    assert take(queue) == ""


def test_url_expirado_vai_para_o_fim_da_fila():
    queue = UrlQueueServicer(timeout=0.1, max_retries=MAX_RETRIES)
    put(queue, ["https://a.pt/"])
    take(queue)
    put(queue, ["https://b.pt/"])
    time.sleep(0.2)
    assert [take(queue), take(queue)] == ["https://b.pt/", "https://a.pt/"]


def test_url_em_processamento_nao_entra_outra_vez_nem_com_prioridade(queue):
    put(queue, ["https://a.pt/"])
    take(queue)
    put(queue, ["https://a.pt/"], priority=True)
    assert list(queue.pending) == []


def test_takeUrl_em_paralelo_nunca_entrega_o_mesmo_url_duas_vezes(queue):
    """8 downloaders a pedir URLs ao mesmo tempo: cada URL é entregue a um só."""
    urls = [f"https://site{i}.pt/" for i in range(300)]
    put(queue, urls)
    delivered, lock = [], threading.Lock()

    def downloader():
        while url := take(queue):
            with lock:
                delivered.append(url)

    threads = [threading.Thread(target=downloader) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(delivered) == sorted(urls)  # todos entregues, nenhum repetido


def test_takeUrl_pela_rede(grpc_queue):
    servicer, stub = grpc_queue
    stub.PutUrls(googol_pb2.PutUrlsRequest(urls=["https://a.pt/"]), timeout=3)
    assert stub.TakeUrl(empty_pb2.Empty(), timeout=3).url == "https://a.pt/"
    assert stub.TakeUrl(empty_pb2.Empty(), timeout=3).url == ""
    assert list(servicer.in_progress) == ["https://a.pt/"]


# --------------------------------------------------------------------------
# Passo 4: AckUrl, FailUrl e limite de tentativas
# --------------------------------------------------------------------------

def test_ack_tira_o_url_de_em_processamento(queue):
    put(queue, ["https://a.pt/"])
    ack(queue, take(queue))
    assert list(queue.in_progress) == []
    assert list(queue.pending) == []


def test_url_com_ack_nao_volta_a_entrar_sem_prioridade(queue):
    put(queue, ["https://a.pt/"])
    ack(queue, take(queue))
    put(queue, ["https://a.pt/"])
    assert list(queue.pending) == []
    put(queue, ["https://a.pt/"], priority=True)  # o utilizador pode pedi-lo outra vez
    assert list(queue.pending) == ["https://a.pt/"]


def test_ack_depois_do_timer_expirar_tira_o_url_da_fila():
    """O downloader era lento: o timer expirou, mas acabou o URL na mesma."""
    queue = UrlQueueServicer(timeout=0.1, max_retries=MAX_RETRIES)
    put(queue, ["https://a.pt/"])
    take(queue)
    time.sleep(0.2)
    take(queue)  # o TakeUrl devolve o URL expirado à fila e entrega-o outra vez
    ack(queue, "https://a.pt/")
    assert list(queue.in_progress) == []
    assert list(queue.pending) == []


def test_fail_devolve_o_url_ao_fim_da_fila(queue):
    put(queue, ["https://a.pt/", "https://b.pt/"])
    fail(queue, take(queue))
    assert list(queue.in_progress) == []
    assert list(queue.pending) == ["https://b.pt/", "https://a.pt/"]
    assert queue.failures["https://a.pt/"] == 1


def test_ack_e_fail_de_url_que_nao_esta_em_processamento_sao_ignorados(queue):
    put(queue, ["https://a.pt/"])
    fail(queue, "https://nunca-entregue.pt/")
    ack(queue, "https://nunca-entregue.pt/")
    fail(queue, "")
    assert list(queue.pending) == ["https://a.pt/"]
    assert queue.failures == {}


def test_fail_desiste_ao_fim_de_max_retries_regressos(queue):
    put(queue, ["https://a.pt/"])
    for _ in range(MAX_RETRIES):
        fail(queue, take(queue))
        assert list(queue.pending) == ["https://a.pt/"]  # ainda volta
    fail(queue, take(queue))  # falha número MAX_RETRIES + 1
    assert list(queue.pending) == []
    assert list(queue.in_progress) == []
    put(queue, ["https://a.pt/"])  # continua em seen: não volta sem prioridade
    assert list(queue.pending) == []


def test_timer_expirado_tambem_conta_para_o_limite():
    queue = UrlQueueServicer(timeout=0.05, max_retries=1)
    put(queue, ["https://a.pt/"])
    take(queue)
    time.sleep(0.1)
    assert take(queue) == "https://a.pt/"  # 1.ª expiração: volta
    time.sleep(0.1)
    assert take(queue) == ""               # 2.ª expiração: desiste
    assert list(queue.in_progress) == []


def test_prioridade_recomeca_a_contagem_de_falhas(queue):
    put(queue, ["https://a.pt/"])
    fail(queue, take(queue))
    put(queue, ["https://a.pt/"], priority=True)
    assert "https://a.pt/" not in queue.failures


def test_ack_e_fail_pela_rede(grpc_queue):
    servicer, stub = grpc_queue
    stub.PutUrls(googol_pb2.PutUrlsRequest(urls=["https://a.pt/", "https://b.pt/"]), timeout=3)
    a = stub.TakeUrl(empty_pb2.Empty(), timeout=3).url
    b = stub.TakeUrl(empty_pb2.Empty(), timeout=3).url
    stub.AckUrl(googol_pb2.Url(url=a), timeout=3)
    stub.FailUrl(googol_pb2.Url(url=b), timeout=3)
    assert list(servicer.in_progress) == []
    assert list(servicer.pending) == ["https://b.pt/"]


# --------------------------------------------------------------------------
# Pedidos do utilizador voltam ao início da fila
# --------------------------------------------------------------------------

def test_pedido_do_utilizador_que_falha_volta_ao_inicio(queue):
    put(queue, ["https://a.pt/", "https://b.pt/"])
    put(queue, ["https://p.pt/"], priority=True)
    fail(queue, take(queue))
    assert list(queue.pending) == ["https://p.pt/", "https://a.pt/", "https://b.pt/"]


def test_pedidos_do_utilizador_expirados_voltam_ao_inicio_pela_ordem():
    queue = UrlQueueServicer(timeout=0.1, max_retries=MAX_RETRIES)
    put(queue, ["https://p1.pt/", "https://p2.pt/"], priority=True)
    take(queue)
    take(queue)
    put(queue, ["https://a.pt/"])
    time.sleep(0.2)
    assert [take(queue), take(queue), take(queue)] == ["https://p1.pt/", "https://p2.pt/", "https://a.pt/"]


def test_pedido_do_utilizador_deixa_de_o_ser_depois_do_ack_ou_da_desistencia(queue):
    put(queue, ["https://p1.pt/", "https://p2.pt/"], priority=True)
    ack(queue, take(queue))
    for _ in range(MAX_RETRIES + 1):
        fail(queue, take(queue))
    assert queue.requested == set()
    assert list(queue.pending) == []


def test_url_do_crawler_pedido_pelo_utilizador_passa_a_voltar_ao_inicio(queue):
    put(queue, ["https://a.pt/", "https://b.pt/"])
    put(queue, ["https://b.pt/"], priority=True)
    fail(queue, take(queue))  # b, agora pedido do utilizador
    assert list(queue.pending) == ["https://b.pt/", "https://a.pt/"]
