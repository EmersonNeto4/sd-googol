"""Testes do tratamento de texto e de URLs (``googol/parsing.py``).

Os testes do ``tokenize`` usam um conjunto pequeno de stopwords, para o
resultado não depender das listas completas. As listas verdadeiras têm os
seus próprios testes no fim.
"""
import unicodedata

import pytest

from parsing import load_stopwords, normalize_url, tokenize

STOPWORDS = frozenset({"de", "que", "the", "and", "os"})


# --------------------------------------------------------------------------
# normalize_url
# --------------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("https://a.pt/pagina#secao", "https://a.pt/pagina"),
    ("  https://a.pt/  ", "https://a.pt/"),
    ("http://a.pt/", "http://a.pt/"),
    ("mailto:alguem@uc.pt", None),
    ("javascript:void(0)", None),
    ("ftp://a.pt/ficheiro", None),
    ("/pagina-relativa", None),
    ("", None),
])
def test_normalize_url(raw, expected):
    assert normalize_url(raw) == expected


# --------------------------------------------------------------------------
# tokenize
# --------------------------------------------------------------------------

def test_passa_a_minusculas_e_mantem_os_acentos():
    assert tokenize("Coimbra Ação PÃO", STOPWORDS) == ["coimbra", "ação", "pão"]


def test_tira_a_pontuacao():
    assert tokenize("Olá, mundo! (teste) «aspas» ... fim.", STOPWORDS) == ["olá", "mundo", "teste", "aspas", "fim"]


def test_hifens_e_apostrofos_separam_palavras():
    assert tokenize("sistemas-distribuídos copo d'água", STOPWORDS) == ["sistemas", "distribuídos", "copo", "água"]


def test_tira_palavras_de_1_letra():
    assert tokenize("a e o x y casa", STOPWORDS) == ["casa"]


def test_tira_as_stopwords():
    assert tokenize("os motores de pesquisa que the engines and", STOPWORDS) == ["motores", "pesquisa", "engines"]


def test_stopwords_tambem_em_maiusculas():
    assert tokenize("De QUE The", STOPWORDS) == []


def test_cada_palavra_so_uma_vez_pela_ordem_em_que_aparece():
    assert tokenize("rede gRPC rede Rede grpc barrel", STOPWORDS) == ["rede", "grpc", "barrel"]


def test_mantem_os_numeros():
    assert tokenize("Meta 1 de 2026", STOPWORDS) == ["meta", "2026"]


def test_underscore_separa_palavras():
    assert tokenize("store_page", STOPWORDS) == ["store", "page"]


def test_acento_separado_conta_como_a_mesma_palavra():
    # "café" com o acento como carácter à parte (forma NFD): "e" + U+0301
    decomposed = unicodedata.normalize("NFD", "café")
    assert len(decomposed) == 5
    assert tokenize(decomposed, STOPWORDS) == tokenize("café", STOPWORDS) == ["café"]


def test_texto_vazio_ou_so_pontuacao():
    assert tokenize("", STOPWORDS) == []
    assert tokenize(" ... !!! --- ", STOPWORDS) == []


# --------------------------------------------------------------------------
# load_stopwords (listas verdadeiras do stopwords-iso)
# --------------------------------------------------------------------------

def test_listas_verdadeiras_tem_portugues_e_ingles():
    stopwords = load_stopwords()
    assert {"de", "que", "não", "também"} <= stopwords
    assert {"the", "and", "which"} <= stopwords
    assert "coimbra" not in stopwords and "googol" not in stopwords


def test_listas_verdadeiras_estao_em_minusculas_e_sem_espacos():
    for word in load_stopwords():
        assert word == word.strip().lower() and word


def test_tokenize_com_as_listas_verdadeiras():
    text = "A Universidade de Coimbra é uma das mais antigas universidades do mundo."
    assert tokenize(text, load_stopwords()) == ["universidade", "coimbra", "antigas", "universidades", "mundo"]


def test_falta_um_ficheiro_de_stopwords(tmp_path):
    with pytest.raises(OSError):
        load_stopwords(tmp_path)
