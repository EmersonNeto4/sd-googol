"""Testes do Storage Barrel (``googol/barrel.py``): o que serve a recuperação.

Os testes usam o ``BarrelServicer`` diretamente, com o ficheiro de dados numa
pasta temporária do pytest, para não tocarem em ``googol/data/``.
"""
import pytest

import googol_pb2
from barrel import BarrelServicer, page_hash

PAGE = {"title": "Ação", "quote": "Citação.", "words": ["ação", "coimbra"], "links": ["https://a.pt/"]}


def store(barrel, url, page):
    """Chama o StorePage como faria um downloader."""
    barrel.StorePage(googol_pb2.PageData(url=url, **page), None)


@pytest.fixture
def barrel(tmp_path):
    """Um barrel novo, com o ficheiro de dados numa pasta temporária."""
    return BarrelServicer("1", str(tmp_path / "barrel1.json"))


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
