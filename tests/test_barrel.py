"""Testes do Storage Barrel (``googol/barrel.py``): o que serve a recuperação.

Os testes usam o ``BarrelServicer`` diretamente, com o ficheiro de dados numa
pasta temporária do pytest, para não tocarem em ``googol/data/``. Os RPCs em
stream (``ListPages``, ``GetPages``) são testados também com um servidor gRPC
verdadeiro numa porta livre.
"""
import threading
from concurrent import futures

import grpc
import pytest
from google.protobuf import empty_pb2

import googol_pb2
import googol_pb2_grpc
from barrel import BarrelServicer, page_hash

PAGE = {"title": "Ação", "quote": "Citação.", "words": ["ação", "coimbra"], "links": ["https://a.pt/"]}


def store(barrel, url, page):
    """Chama o StorePage como faria um downloader."""
    barrel.StorePage(googol_pb2.PageData(url=url, **page), None)


@pytest.fixture
def barrel(tmp_path):
    """Um barrel novo, com o ficheiro de dados numa pasta temporária."""
    return BarrelServicer("1", str(tmp_path / "barrel1.json"))


@pytest.fixture
def grpc_barrel(barrel):
    """O mesmo barrel servido por gRPC numa porta livre. Devolve ``(servicer, stub)``."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    googol_pb2_grpc.add_BarrelServicer_to_server(barrel, server)
    port = server.add_insecure_port("127.0.0.1:0")  # 0 = o sistema escolhe uma porta livre
    server.start()
    channel = grpc.insecure_channel(f"127.0.0.1:{port}")
    yield barrel, googol_pb2_grpc.BarrelStub(channel)
    channel.close()
    server.stop(grace=None)


def page_from(data):
    """Converte um ``PageData`` recebido no dicionário que o barrel guarda."""
    return {"title": data.title, "quote": data.quote, "words": list(data.words), "links": list(data.links)}


# --------------------------------------------------------------------------
# Passo 1: hash de cada página
# --------------------------------------------------------------------------

def test_hash_e_sha256_em_hexadecimal_e_sempre_o_mesmo():
    # Valor fixo: se o formato do hash mudar, barrels com versões diferentes do
    # código deixavam de bater certo na recuperação, e este teste avisa
    assert page_hash(PAGE) == "f438089c62637b7f6fb984b3b91b448b50b88347aad296bfc014a72ad149a2ef"


def test_ordem_das_palavras_e_dos_links_nao_muda_o_hash():
    reordered = dict(PAGE, words=["coimbra", "ação"], links=list(reversed(PAGE["links"])))
    assert page_hash(reordered) == page_hash(PAGE)


@pytest.mark.parametrize("field, value", [
    ("title", "Outro título"),
    ("quote", "Outra citação."),
    ("words", ["ação", "coimbra", "nova"]),
    ("links", ["https://a.pt/", "https://b.pt/"]),
])
def test_qualquer_campo_diferente_muda_o_hash(field, value):
    assert page_hash(dict(PAGE, **{field: value})) != page_hash(PAGE)


def test_storePage_guarda_o_hash_da_pagina(barrel):
    store(barrel, "https://a.pt/", PAGE)
    assert barrel.hashes == {"https://a.pt/": page_hash(PAGE)}


def test_pagina_indexada_outra_vez_fica_com_o_hash_novo(barrel):
    store(barrel, "https://a.pt/", PAGE)
    changed = dict(PAGE, title="Título novo")
    store(barrel, "https://a.pt/", changed)
    assert barrel.hashes == {"https://a.pt/": page_hash(changed)}


def test_hashes_sao_reconstruidos_ao_carregar_o_ficheiro(barrel, tmp_path):
    store(barrel, "https://a.pt/", PAGE)
    store(barrel, "https://b.pt/", dict(PAGE, title="B"))
    reloaded = BarrelServicer("1", str(tmp_path / "barrel1.json"))
    assert reloaded.hashes == barrel.hashes


# --------------------------------------------------------------------------
# Passo 2: ListPages e GetPages
# --------------------------------------------------------------------------

def test_listPages_de_um_barrel_vazio(grpc_barrel):
    _, stub = grpc_barrel
    assert list(stub.ListPages(empty_pb2.Empty(), timeout=3)) == []


def test_listPages_da_o_url_e_o_hash_de_cada_pagina(grpc_barrel):
    barrel, stub = grpc_barrel
    other = dict(PAGE, title="B")
    store(barrel, "https://a.pt/", PAGE)
    store(barrel, "https://b.pt/", other)
    digests = {d.url: d.hash for d in stub.ListPages(empty_pb2.Empty(), timeout=3)}
    assert digests == {"https://a.pt/": page_hash(PAGE), "https://b.pt/": page_hash(other)}


def test_getPages_devolve_as_paginas_pedidas_inteiras(grpc_barrel):
    barrel, stub = grpc_barrel
    store(barrel, "https://a.pt/", PAGE)
    store(barrel, "https://b.pt/", dict(PAGE, title="B"))
    [data] = stub.GetPages(googol_pb2.UrlList(urls=["https://a.pt/"]), timeout=3)
    assert data.url == "https://a.pt/"
    assert page_from(data) == PAGE


def test_getPages_ignora_urls_desconhecidos_e_repetidos(grpc_barrel):
    barrel, stub = grpc_barrel
    store(barrel, "https://a.pt/", PAGE)
    urls = ["https://nao-existe.pt/", "https://a.pt/", "https://a.pt/"]
    assert [d.url for d in stub.GetPages(googol_pb2.UrlList(urls=urls), timeout=3)] == ["https://a.pt/"]


def test_getPages_sem_urls(grpc_barrel):
    barrel, stub = grpc_barrel
    store(barrel, "https://a.pt/", PAGE)
    assert list(stub.GetPages(googol_pb2.UrlList(urls=[]), timeout=3)) == []


def test_pagina_copiada_para_outro_barrel_fica_com_o_mesmo_hash(grpc_barrel, tmp_path):
    barrel, stub = grpc_barrel
    store(barrel, "https://a.pt/", PAGE)
    copy = BarrelServicer("2", str(tmp_path / "barrel2.json"))
    for data in stub.GetPages(googol_pb2.UrlList(urls=["https://a.pt/"]), timeout=3):
        store(copy, data.url, page_from(data))
    assert copy.hashes == barrel.hashes


def test_listPages_enquanto_chegam_paginas_novas_nao_falha(grpc_barrel):
    barrel, stub = grpc_barrel
    for i in range(50):
        store(barrel, f"https://a.pt/{i}", PAGE)

    def store_more():
        for i in range(50, 150):
            store(barrel, f"https://a.pt/{i}", PAGE)

    writer = threading.Thread(target=store_more)
    writer.start()
    sizes = []
    while writer.is_alive():
        sizes.append(len(list(stub.ListPages(empty_pb2.Empty(), timeout=3))))
    writer.join()
    assert sizes and all(50 <= n <= 150 for n in sizes)
    assert len(list(stub.ListPages(empty_pb2.Empty(), timeout=3))) == 150
