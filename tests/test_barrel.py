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
from barrel import BarrelServicer, heartbeat, page_hash, recover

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


# --------------------------------------------------------------------------
# Passo 3: recuperação no arranque (sync_from e recover)
# --------------------------------------------------------------------------

class FakeSource:
    """Stub falso de um barrel de origem, para o ``sync_from``.

    Tem as páginas de ``pages``. ``before_page`` corre antes de cada página do
    ``GetPages`` (para simular o que acontece entretanto) e ``fail_after`` faz
    o stream falhar depois de N páginas.
    """

    def __init__(self, pages, before_page=None, fail_after=None):
        self.pages = pages
        self.before_page = before_page
        self.fail_after = fail_after
        self.requested = None

    def ListPages(self, request, timeout=None):
        return iter([googol_pb2.PageDigest(url=url, hash=page_hash(p)) for url, p in self.pages.items()])

    def GetPages(self, request, timeout=None):
        self.requested = list(request.urls)
        for sent, url in enumerate(request.urls):
            if self.fail_after is not None and sent == self.fail_after:
                raise grpc.RpcError("a origem caiu a meio")
            if self.before_page:
                self.before_page(url)
            yield googol_pb2.PageData(url=url, **self.pages[url])


class FakeGateway(googol_pb2_grpc.GatewayServicer):
    """Gateway falsa: o ``GetBarrels`` devolve a lista ``barrels``.

    Cada ``RegisterBarrel`` fica em ``registered``, com o que ``on_register()``
    devolver nesse momento (ex.: quantas páginas o barrel já tinha).
    """

    def __init__(self, barrels, on_register=lambda: None):
        self.barrels = barrels
        self.on_register = on_register
        self.registered = []

    def GetBarrels(self, request, context):
        return googol_pb2.BarrelList(barrels=self.barrels)

    def RegisterBarrel(self, request, context):
        self.registered.append((request.id, request.ready, self.on_register()))
        return empty_pb2.Empty()


def start_server(add_servicer, servicer):
    """Arranca um servidor gRPC numa porta livre. Devolve ``(server, endereço)``."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    add_servicer(servicer, server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    return server, f"127.0.0.1:{port}"


def down_address():
    """Endereço de um barrel em baixo: a porta de um servidor que já parou."""
    server, address = start_server(lambda servicer, server: None, None)
    server.stop(grace=None).wait()
    return address


@pytest.fixture
def servers():
    """Arranca servidores gRPC e para-os no fim do teste."""
    started = []

    def start(add_servicer, servicer):
        server, address = start_server(add_servicer, servicer)
        started.append(server)
        return address

    yield start
    for server in started:
        server.stop(grace=None)


def gateway_with(servers, barrels):
    """Stub de uma Gateway falsa com a lista de barrels dada."""
    address = servers(googol_pb2_grpc.add_GatewayServicer_to_server, FakeGateway(barrels))
    return googol_pb2_grpc.GatewayStub(grpc.insecure_channel(address))


TIMEOUTS = {"rpc_timeout": 3, "recovery_timeout": 5}
B = dict(PAGE, title="B", words=["bbb"])
C = dict(PAGE, title="C", words=["ccc"], links=["https://b.pt/"])


def test_sync_copia_as_paginas_em_falta_e_ficam_pesquisaveis(barrel, tmp_path):
    store(barrel, "https://a.pt/", PAGE)
    copied = barrel.sync_from(FakeSource({"https://a.pt/": PAGE, "https://b.pt/": B, "https://c.pt/": C}),
                              include_changed=True, timeout=5)
    assert copied == 2
    assert set(barrel.pages) == {"https://a.pt/", "https://b.pt/", "https://c.pt/"}
    assert barrel.index["ccc"] == {"https://c.pt/"}             # índice atualizado
    assert barrel.backlinks["https://b.pt/"] == {"https://c.pt/"}  # backlinks atualizados
    reloaded = BarrelServicer("1", str(tmp_path / "barrel1.json"))
    assert reloaded.hashes == barrel.hashes                      # e gravado no ficheiro


def test_sync_sem_nada_em_falta_nao_pede_paginas(barrel):
    store(barrel, "https://a.pt/", PAGE)
    source = FakeSource({"https://a.pt/": PAGE})
    assert barrel.sync_from(source, include_changed=True, timeout=5) == 0
    assert source.requested is None


def test_sync_no_arranque_tambem_copia_as_paginas_diferentes(barrel):
    store(barrel, "https://a.pt/", PAGE)
    newer = dict(PAGE, title="Versão nova")
    assert barrel.sync_from(FakeSource({"https://a.pt/": newer}), include_changed=True, timeout=5) == 1
    assert barrel.pages["https://a.pt/"]["title"] == "Versão nova"


def test_sync_periodico_nao_copia_as_paginas_diferentes(barrel):
    store(barrel, "https://a.pt/", PAGE)
    source = FakeSource({"https://a.pt/": dict(PAGE, title="Outra versão"), "https://b.pt/": B})
    assert barrel.sync_from(source, include_changed=False, timeout=5) == 1
    assert source.requested == ["https://b.pt/"]
    assert barrel.pages["https://a.pt/"]["title"] == PAGE["title"]


def test_sync_nunca_apaga_paginas_que_a_origem_nao_tem(barrel):
    store(barrel, "https://a.pt/", PAGE)
    store(barrel, "https://so-aqui.pt/", B)
    barrel.sync_from(FakeSource({"https://a.pt/": PAGE}), include_changed=True, timeout=5)
    assert "https://so-aqui.pt/" in barrel.pages


def test_pagina_em_falta_que_chega_pelo_multicast_durante_a_sync_nao_e_substituida(barrel):
    newest = dict(PAGE, title="A mais recente, do downloader")
    # Antes de a origem enviar a versão dela, chega a versão nova pelo StorePage
    source = FakeSource({"https://a.pt/": PAGE}, before_page=lambda url: store(barrel, url, newest))
    assert barrel.sync_from(source, include_changed=True, timeout=5) == 0
    assert barrel.pages["https://a.pt/"]["title"] == newest["title"]


def test_pagina_diferente_que_muda_outra_vez_durante_a_sync_nao_e_substituida(barrel):
    store(barrel, "https://a.pt/", PAGE)
    newest = dict(PAGE, title="A mais recente, do downloader")
    source = FakeSource({"https://a.pt/": dict(PAGE, title="Versão da origem")},
                        before_page=lambda url: store(barrel, url, newest))
    assert barrel.sync_from(source, include_changed=True, timeout=5) == 0
    assert barrel.pages["https://a.pt/"]["title"] == newest["title"]


def test_origem_que_cai_a_meio_deixa_gravado_o_que_ja_chegou(barrel, tmp_path):
    source = FakeSource({"https://a.pt/": PAGE, "https://b.pt/": B}, fail_after=1)
    with pytest.raises(grpc.RpcError):
        barrel.sync_from(source, include_changed=True, timeout=5)
    reloaded = BarrelServicer("1", str(tmp_path / "barrel1.json"))
    assert set(reloaded.pages) == {"https://a.pt/"}


def test_recover_sem_outro_barrel_pronto_fica_com_as_suas_paginas(barrel, servers):
    store(barrel, "https://a.pt/", PAGE)
    other = googol_pb2.BarrelInfo(id="2", address=down_address(), ready=False)  # a recuperar: não serve
    me = googol_pb2.BarrelInfo(id="1", address="127.0.0.1:1", ready=True)
    assert recover(barrel, gateway_with(servers, [me, other]), "1", startup=True, **TIMEOUTS) is True
    assert set(barrel.pages) == {"https://a.pt/"}


def test_recover_copia_de_um_barrel_pronto(barrel, servers, tmp_path):
    source = BarrelServicer("2", str(tmp_path / "barrel2.json"))
    store(source, "https://a.pt/", PAGE)
    store(source, "https://b.pt/", B)
    address = servers(googol_pb2_grpc.add_BarrelServicer_to_server, source)
    gateway = gateway_with(servers, [googol_pb2.BarrelInfo(id="2", address=address, ready=True)])
    assert recover(barrel, gateway, "1", startup=True, **TIMEOUTS) is True
    assert barrel.hashes == source.hashes


def test_recover_se_a_primeira_origem_falhar_usa_a_seguinte(barrel, servers, tmp_path):
    source = BarrelServicer("3", str(tmp_path / "barrel3.json"))
    store(source, "https://a.pt/", PAGE)
    address = servers(googol_pb2_grpc.add_BarrelServicer_to_server, source)
    gateway = gateway_with(servers, [googol_pb2.BarrelInfo(id="2", address=down_address(), ready=True),
                                     googol_pb2.BarrelInfo(id="3", address=address, ready=True)])
    assert recover(barrel, gateway, "1", startup=True, **TIMEOUTS) is True
    assert set(barrel.pages) == {"https://a.pt/"}


def test_recover_com_todas_as_origens_em_baixo_falha(barrel, servers):
    gateway = gateway_with(servers, [googol_pb2.BarrelInfo(id="2", address=down_address(), ready=True)])
    assert recover(barrel, gateway, "1", startup=True, **TIMEOUTS) is False


def test_recover_com_a_gateway_em_baixo_falha(barrel):
    gateway = googol_pb2_grpc.GatewayStub(grpc.insecure_channel(down_address()))
    assert recover(barrel, gateway, "1", startup=True, **TIMEOUTS) is False


# --------------------------------------------------------------------------
# Passo 4: comparação antes de cada registo como pronto (heartbeat)
# --------------------------------------------------------------------------

def fake_gateway(servers, barrels, on_register=lambda: None):
    """Gateway falsa servida por gRPC. Devolve ``(servicer, stub)``."""
    servicer = FakeGateway(barrels, on_register)
    address = servers(googol_pb2_grpc.add_GatewayServicer_to_server, servicer)
    return servicer, googol_pb2_grpc.GatewayStub(grpc.insecure_channel(address))


def ready_source(servers, tmp_path, pages):
    """Um barrel "2" pronto, servido por gRPC, com as páginas dadas. Devolve ``BarrelInfo``."""
    source = BarrelServicer("2", str(tmp_path / "barrel2.json"))
    for url, page in pages.items():
        store(source, url, page)
    address = servers(googol_pb2_grpc.add_BarrelServicer_to_server, source)
    return googol_pb2.BarrelInfo(id="2", address=address, ready=True)


def beat(barrel, gateway_stub):
    """Uma volta do ciclo de 5 s do barrel "1"."""
    return heartbeat(barrel, gateway_stub, "1", "127.0.0.1:50061", **TIMEOUTS)


def test_barrel_retirado_copia_o_que_perdeu_antes_de_voltar_como_pronto(barrel, servers, tmp_path):
    # O cenário do Gonçalo: enquanto o barrel 1 esteve fora da lista, só o 2 recebeu b.pt
    store(barrel, "https://a.pt/", PAGE)
    source = ready_source(servers, tmp_path, {"https://a.pt/": PAGE, "https://b.pt/": B})
    gateway, stub = fake_gateway(servers, [source], on_register=lambda: len(barrel.pages))
    assert beat(barrel, stub) is True
    assert gateway.registered == [("1", True, 2)]  # registou-se como pronto JÁ com as 2 páginas


def test_heartbeat_nao_copia_as_paginas_de_hash_diferente(barrel, servers, tmp_path):
    store(barrel, "https://a.pt/", PAGE)
    source = ready_source(servers, tmp_path, {"https://a.pt/": dict(PAGE, title="Outra versão")})
    gateway, stub = fake_gateway(servers, [source])
    assert beat(barrel, stub) is True
    assert barrel.pages["https://a.pt/"]["title"] == PAGE["title"]
    assert [ready for _, ready, _ in gateway.registered] == [True]


def test_heartbeat_sozinho_regista_se_na_mesma(barrel, servers):
    me = googol_pb2.BarrelInfo(id="1", address="127.0.0.1:50061", ready=True)
    gateway, stub = fake_gateway(servers, [me])
    assert beat(barrel, stub) is True
    assert gateway.registered == [("1", True, None)]


def test_heartbeat_com_a_origem_em_baixo_salta_o_registo(barrel, servers):
    dead = googol_pb2.BarrelInfo(id="2", address=down_address(), ready=True)
    gateway, stub = fake_gateway(servers, [dead])
    assert beat(barrel, stub) is False
    assert gateway.registered == []  # nem como pronto nem como "a recuperar"


def test_heartbeat_com_a_gateway_em_baixo_nao_lanca_excecao(barrel):
    stub = googol_pb2_grpc.GatewayStub(grpc.insecure_channel(down_address()))
    assert beat(barrel, stub) is False


def test_heartbeat_com_tudo_igual_nao_grava_o_ficheiro(barrel, servers, tmp_path):
    store(barrel, "https://a.pt/", PAGE)
    source = ready_source(servers, tmp_path, {"https://a.pt/": PAGE})
    _, stub = fake_gateway(servers, [source])
    data_file = tmp_path / "barrel1.json"
    before = data_file.stat().st_mtime_ns
    beat(barrel, stub)
    assert data_file.stat().st_mtime_ns == before
