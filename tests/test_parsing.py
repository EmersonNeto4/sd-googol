"""Testes do tratamento de texto e de URLs (``googol/parsing.py``).

Os testes do ``tokenize`` usam um conjunto pequeno de stopwords, para o
resultado não depender das listas completas. As listas verdadeiras têm os
seus próprios testes no fim.
"""
import unicodedata

import pytest

from parsing import load_stopwords, normalize_url, parse_page, shorten, tokenize

STOPWORDS = frozenset({"de", "que", "the", "and", "os"})
URL = "https://a.pt/dir/pagina.html"


def html(head="", body=""):
    """Uma página HTML mínima, em bytes UTF-8 como chega no ``response.content``."""
    return (f'<html><head><meta charset="utf-8">{head}</head>'
            f"<body>{body}</body></html>").encode("utf-8")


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


# --------------------------------------------------------------------------
# shorten (citação)
# --------------------------------------------------------------------------

def test_shorten_texto_curto_fica_igual():
    assert shorten("uma frase curta", 20) == "uma frase curta"


def test_shorten_corta_no_fim_de_uma_palavra():
    assert shorten("sistemas distribuídos em python", 15) == "sistemas…"


def test_shorten_corte_que_cai_num_espaco_mantem_a_palavra_inteira():
    assert shorten("sistemas distribuídos", 8) == "sistemas…"


def test_shorten_palavra_maior_do_que_o_limite_e_cortada_a_meio():
    assert shorten("a" * 50, 10) == "a" * 10 + "…"


# --------------------------------------------------------------------------
# parse_page
# --------------------------------------------------------------------------

def test_titulo_vem_do_title_sem_espacos_a_mais():
    page = parse_page(URL, html("<title>\n  Googol   Motor\n</title>"), STOPWORDS)
    assert page["title"] == "Googol Motor"


@pytest.mark.parametrize("head", ["", "<title>   </title>"])
def test_sem_titulo_usa_o_url(head):
    assert parse_page(URL, html(head, "<p>texto</p>"), STOPWORDS)["title"] == URL


def test_script_style_e_noscript_nao_contam_como_texto():
    body = ("<script>var segredo = 1;</script><style>.vermelho{}</style>"
            "<noscript>ativar javascript</noscript><p>visível</p>")
    page = parse_page(URL, html(body=body), STOPWORDS)
    assert page["words"] == ["visível"]
    assert page["quote"] == "visível"


def test_palavras_incluem_o_titulo_e_nao_se_colam_entre_elementos():
    page = parse_page(URL, html("<title>Googol</title>", "<p>rede</p><p>barrel</p>"), STOPWORDS)
    assert page["words"] == ["googol", "rede", "barrel"]


def test_citacao_vem_da_meta_description():
    head = '<meta name="Description" content="Resumo  da página.">'
    page = parse_page(URL, html(head, "<p>Primeiro parágrafo</p>"), STOPWORDS)
    assert page["quote"] == "Resumo da página."
    assert "resumo" in page["words"]  # as palavras da description também se pesquisam


def test_sem_description_a_citacao_e_o_primeiro_paragrafo_com_texto():
    body = "<div>menu</div><p>  </p><p>O primeiro <b>parágrafo</b>.</p><p>O segundo.</p>"
    assert parse_page(URL, html(body=body), STOPWORDS)["quote"] == "O primeiro parágrafo."


def test_sem_description_nem_paragrafos_a_citacao_e_o_inicio_do_texto():
    assert parse_page(URL, html(body="<div>Só um div</div>"), STOPWORDS)["quote"] == "Só um div"


def test_citacao_comprida_e_cortada():
    body = "<p>" + "palavra " * 100 + "</p>"
    quote = parse_page(URL, html(body=body), STOPWORDS)["quote"]
    assert quote.endswith("palavra…") and len(quote) <= 201


def test_links_absolutos_normalizados_e_sem_repetidos():
    body = ('<a href="outra.html">1</a>'          # relativo à pasta da página
            '<a href="/raiz">2</a>'               # relativo à raiz do site
            '<a href="https://b.pt/x#parte">3</a>'
            '<a href="https://b.pt/x">4</a>'      # repetido, sem o fragmento
            '<a href="//c.pt/">5</a>'             # mesmo protocolo da página
            '<a href="mailto:a@uc.pt">6</a>'
            '<a href="javascript:void(0)">7</a>'
            '<a>sem href</a>')
    assert parse_page(URL, html(body=body), STOPWORDS)["links"] == [
        "https://a.pt/dir/outra.html", "https://a.pt/raiz", "https://b.pt/x", "https://c.pt/",
    ]


def test_link_para_a_propria_pagina_nao_conta():
    body = '<a href="#topo">topo</a><a href="pagina.html">eu</a><a href="/">raiz</a>'
    assert parse_page(URL, html(body=body), STOPWORDS)["links"] == ["https://a.pt/"]


def test_base_href_muda_o_ponto_de_partida_dos_links():
    page = parse_page(URL, html('<base href="https://cdn.pt/v2/">', '<a href="img.html">x</a>'), STOPWORDS)
    assert page["links"] == ["https://cdn.pt/v2/img.html"]


def test_link_malformado_e_ignorado_sem_excecao():
    body = '<a href="http://[abc">mau</a><a href="/bom">bom</a>'
    assert parse_page(URL, html(body=body), STOPWORDS)["links"] == ["https://a.pt/bom"]


def test_acentos_certos_em_utf8():
    page = parse_page(URL, html("<title>Ação</title>", "<p>Coração de Coimbra</p>"), STOPWORDS)
    assert page["title"] == "Ação"
    assert page["words"] == ["ação", "coração", "coimbra"]


def test_acentos_certos_numa_pagina_em_iso_8859_1():
    content = ('<html><head><meta charset="iso-8859-1"><title>Ação</title></head>'
               "<body><p>Coração</p></body></html>").encode("iso-8859-1")
    page = parse_page(URL, content, STOPWORDS)
    assert page["title"] == "Ação"
    assert page["words"] == ["ação", "coração"]


@pytest.mark.parametrize("content", [b"", b"isto nao e html", b"<html><body><p>sem fim",
                                     b"\xff\xfe\x00 lixo binario \x00\x01"])
def test_conteudo_vazio_ou_estragado_nao_lanca_excecao(content):
    page = parse_page(URL, content, STOPWORDS)
    assert set(page) == {"title", "quote", "words", "links"}
    assert page["title"] == URL
