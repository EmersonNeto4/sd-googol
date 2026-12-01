"""Testes do servidor Web (``googol/web/main.py`` e ``routes.py``).

Usam o ``TestClient`` do FastAPI, como a ficha 4: faz pedidos HTTP à
aplicação sem arrancar o uvicorn nem abrir uma porta. Não é preciso nenhum
componente do Googol a correr: as páginas que falam com a Gateway usam a
Gateway falsa do ``test_web_models.py``, servida por gRPC numa porta livre.
"""
import os
from pathlib import Path

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

import config
from test_web_models import RETRIES, RETRY_WAIT, RPC_TIMEOUT, FakeGateway, start_server
from web.main import GOOGOL_DIR, create_app, ssl_options


def web_test_config(**extra):
    """A configuração dos testes: não lê o ``googol.env`` nem o ``secrets.env`` de quem os corre.

    Antes da ``create_app``, a app era criada no import do ``web.main`` com a
    configuração da máquina: com os caminhos do HTTPS preenchidos, os testes
    nem chegavam a correr. A Gateway aponta para uma porta onde nada escuta;
    os testes que precisam dela trocam o model por um ligado à Gateway falsa.
    """
    cfg = {"GATEWAY_HOST": "127.0.0.1", "GATEWAY_PORT": "1", "WEB_PORT": "8000",
           "WEB_RPC_TIMEOUT": "1", "WEB_RETRIES": "1", "WEB_RETRY_WAIT": "0.1",
           "RECONNECT_BACKOFF": "1", "GITHUB_HTTP_TIMEOUT": "5",
           "AI_API_URL": "https://ia.example/v1/chat/completions", "AI_MODEL": "modelo:free",
           "AI_HTTP_TIMEOUT": "5", "AI_REASONING": ""}
    cfg.update(extra)
    return cfg


app = create_app(web_test_config())
from web.models import Gateway

client = TestClient(app)


@pytest.fixture
def fake():
    """Liga a aplicação a uma Gateway falsa, só durante o teste. Devolve a Gateway falsa.

    A ligação original é guardada e reposta à mão no fim: o ``monkeypatch`` do
    pytest não a conseguia repor no ``app.state`` do Starlette.
    """
    servicer = FakeGateway()
    server, address = start_server(servicer)
    original = app.state.gateway
    app.state.gateway = Gateway(address, RPC_TIMEOUT, RETRIES, RETRY_WAIT)
    yield servicer
    app.state.gateway.close()
    app.state.gateway = original
    server.stop(grace=None)


def test_pagina_inicial():
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<h1>Googol</h1>" in response.text


def test_pagina_inicial_preparada_para_telemovel():
    # Sem o viewport, o telemóvel mostra a página em miniatura
    assert 'name="viewport"' in client.get("/").text


def test_css_servido_como_ficheiro_estatico():
    page = client.get("/").text
    assert "/static/style.css" in page
    response = client.get("/static/style.css")
    assert response.status_code == 200
    assert "text/css" in response.headers["content-type"]


def test_uma_ligacao_a_gateway_para_toda_a_aplicacao(monkeypatch):
    # Os pedidos usam sempre o mesmo model (o mesmo canal gRPC) e nunca criam outro
    created = []
    original_init = Gateway.__init__

    def counting_init(self, *args, **kwargs):
        created.append(self)
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(Gateway, "__init__", counting_init)
    model = app.state.gateway
    for _ in range(3):
        client.get("/")
    assert isinstance(model, Gateway)
    assert app.state.gateway is model
    assert created == []


def test_pagina_que_nao_existe_da_404():
    response = client.get("/nao-existe")
    assert response.status_code == 404
    # Página do Googol, e não o JSON do FastAPI
    assert response.headers["content-type"].startswith("text/html")
    assert "A página que procura não existe" in response.text


# --- Indexar um URL ---------------------------------------------------------

def test_pagina_inicial_tem_o_formulario_de_indexar():
    page = client.get("/").text
    assert 'action="/index-url"' in page
    assert 'name="url"' in page


def test_indexar_envia_o_url_para_a_gateway(fake):
    response = client.post("/index-url", data={"url": "https://www.uc.pt/"})
    assert response.status_code == 200
    assert fake.requests[0].url == "https://www.uc.pt/"
    assert "URL enviado para indexar: https://www.uc.pt/" in response.text


def test_indexar_tira_os_espacos_a_volta(fake):
    client.post("/index-url", data={"url": "  https://www.uc.pt/  "})
    assert fake.requests[0].url == "https://www.uc.pt/"


INVALID_URLS = [
    "www.uc.pt", "ftp://a.pt/", "", "   ",
    "http://",                   # sem máquina
    "http:///caminho",           # sem máquina
    "https://:80/",              # só a porta, sem máquina
    "http://exa mple.com/",      # espaço no meio
    "http://[::1",               # IPv6 sem o ], o urlparse lança ValueError
    "javascript:alert(1)",
]


@pytest.mark.parametrize("url", INVALID_URLS)
def test_indexar_recusa_o_que_nao_e_um_endereco_web(fake, url):
    response = client.post("/index-url", data={"url": url})
    assert response.status_code == 400
    assert "tem de começar por http:// ou https://" in response.text
    # Um URL inválido nem chega à Gateway
    assert fake.calls == 0


def test_indexar_sem_o_campo_url_nao_rebenta(fake):
    # Um pedido feito à mão, sem o campo, dá o mesmo erro e não uma exceção
    assert client.post("/index-url", data={}).status_code == 400


def test_indexar_com_a_gateway_em_baixo_mostra_o_erro(fake):
    fake.fail_times = RETRIES
    response = client.post("/index-url", data={"url": "https://www.uc.pt/"})
    assert response.status_code == 503
    assert "Nenhum barrel disponível" in response.text
    # O URL fica na caixa, para tentar outra vez
    assert 'value="https://www.uc.pt/"' in response.text


def test_html_no_url_nao_e_executado(fake):
    response = client.post("/index-url", data={"url": "https://a.pt/<script>alert(1)</script>"})
    assert "<script>alert(1)</script>" not in response.text
    assert "&lt;script&gt;" in response.text


# --- Pesquisa ---------------------------------------------------------------

def test_caixa_de_pesquisa_em_todas_as_paginas():
    page = client.get("/").text
    assert 'action="/search"' in page
    assert 'name="q"' in page


def test_pesquisa_mostra_a_primeira_pagina(fake):
    response = client.get("/search", params={"q": "universidade coimbra"})
    assert response.status_code == 200
    # O número da página no URL começa em 1; no SearchRequest, em 0
    assert fake.requests[0].page == 0
    assert list(fake.requests[0].terms) == ["universidade", "coimbra"]
    assert response.text.count('class="title"') == 10
    assert "25 resultado(s), página 1 de 3" in response.text
    # Título, URL, citação e ligações recebidas de cada resultado
    assert 'href="https://a.pt/0"' in response.text
    assert "Página 0" in response.text
    assert "citação" in response.text
    assert "25 ligação(ões) recebida(s)" in response.text
    # Só há "seguinte", para a página 2
    assert "Seguinte" in response.text
    assert "Anterior" not in response.text
    assert "q=universidade%20coimbra&page=2" in response.text


def test_pesquisa_mantem_os_termos_na_caixa(fake):
    response = client.get("/search", params={"q": "coimbra"})
    assert 'value="coimbra"' in response.text


def test_pesquisa_ultima_pagina(fake):
    response = client.get("/search", params={"q": "coimbra", "page": 3})
    assert fake.requests[0].page == 2
    assert response.text.count('class="title"') == 5
    # A numeração continua: a página 3 começa no resultado 21
    assert 'start="21"' in response.text
    assert "Anterior" in response.text
    assert "Seguinte" not in response.text


def test_pesquisa_sem_resultados(fake):
    fake.total = 0
    response = client.get("/search", params={"q": "nada"})
    assert response.status_code == 200
    assert "Nenhuma página contém todos os termos" in response.text


@pytest.mark.parametrize("page", [99, 99999999999])
def test_pesquisa_pagina_que_nao_existe(fake, page):
    # Inclui um número maior do que um int32, que o protobuf não aceitava
    response = client.get("/search", params={"q": "coimbra", "page": page})
    assert response.status_code == 200
    assert "Esta página não existe: a pesquisa tem 3 página(s)" in response.text


@pytest.mark.parametrize("page", [0, -5])
def test_pesquisa_pagina_menor_do_que_1_e_a_primeira(fake, page):
    client.get("/search", params={"q": "coimbra", "page": page})
    assert fake.requests[0].page == 0


def test_pesquisa_vazia_volta_ao_inicio(fake):
    response = client.get("/search", params={"q": "   "}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert fake.calls == 0


def test_pesquisa_com_caracteres_especiais_nos_links(fake):
    # Sem o urlencode, o & partia o URL da página seguinte em dois parâmetros
    response = client.get("/search", params={"q": "a&b"})
    assert "q=a%26b&page=2" in response.text


def test_pesquisa_com_a_gateway_em_baixo(fake):
    fake.fail_times = RETRIES
    response = client.get("/search", params={"q": "coimbra"})
    assert response.status_code == 503
    assert "Nenhum barrel disponível" in response.text


# --- Páginas que apontam para um URL ----------------------------------------

def test_cada_resultado_tem_o_link_para_as_paginas_que_apontam_para_ele(fake):
    response = client.get("/search", params={"q": "coimbra"})
    # O URL do resultado vai codificado: o ":" passa a %3A
    assert 'href="/backlinks?url=https%3A//a.pt/0"' in response.text
    assert response.text.count('href="/backlinks?url=') == 10


def test_link_do_resultado_chega_a_gateway_com_o_url_certo(fake):
    # Ida e volta: o href do resultado, pedido tal como o browser o pediria
    page = client.get("/search", params={"q": "coimbra"}).text
    href = page.split('href="/backlinks?url=')[1].split('"')[0]
    client.get("/backlinks?url=" + href)
    assert fake.requests[-1].url == "https://a.pt/0"


def test_backlinks_mostra_a_lista(fake):
    response = client.get("/backlinks", params={"url": "https://a.pt/"})
    assert response.status_code == 200
    assert fake.requests[0].url == "https://a.pt/"
    assert "2 página(s)" in response.text
    assert '<a href="https://b.pt/">https://b.pt/</a>' in response.text
    assert '<a href="https://c.pt/">https://c.pt/</a>' in response.text


def test_backlinks_url_com_parametros(fake):
    # O ? e o & do URL não se perdem pelo caminho
    client.get("/backlinks", params={"url": "https://a.pt/?x=1&y=2"})
    assert fake.requests[0].url == "https://a.pt/?x=1&y=2"


def test_backlinks_sem_nenhuma_pagina(fake):
    fake.backlinks = []
    response = client.get("/backlinks", params={"url": "https://a.pt/"})
    assert response.status_code == 200
    assert "Nenhuma página conhecida aponta para este URL" in response.text


def test_backlinks_sem_url_volta_ao_inicio(fake):
    response = client.get("/backlinks", follow_redirects=False)
    assert response.status_code == 303
    assert fake.calls == 0


def test_backlinks_recusa_o_que_nao_e_um_endereco_web(fake):
    # Um link preparado com javascript: não pode virar um link clicável na página
    response = client.get("/backlinks", params={"url": "javascript:alert(1)"})
    assert response.status_code == 400
    assert 'href="javascript:' not in response.text
    assert fake.calls == 0


def test_backlinks_com_a_gateway_em_baixo(fake):
    fake.fail_times = RETRIES
    response = client.get("/backlinks", params={"url": "https://a.pt/"})
    assert response.status_code == 503
    assert "Nenhum barrel disponível" in response.text


# --- Páginas de erro --------------------------------------------------------

def test_ficheiro_estatico_que_nao_existe_tambem_da_a_pagina_de_erro():
    response = client.get("/static/nao-existe.css")
    assert response.status_code == 404
    assert "Erro 404" in response.text


def test_metodo_errado_da_405():
    # /index-url só aceita o POST do formulário
    response = client.get("/index-url")
    assert response.status_code == 405
    assert "Este endereço não aceita este tipo de pedido" in response.text


def test_parametro_invalido_da_422(fake):
    response = client.get("/search", params={"q": "coimbra", "page": "abc"})
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("text/html")
    assert "o número da página tem de ser um número inteiro" in response.text
    # A rota nem chegou a correr
    assert fake.calls == 0


class BrokenGateway:
    """Model que falha com uma exceção que nenhuma rota trata (um erro de programação)."""

    def search(self, query, page=0):
        raise RuntimeError("erro de programação simulado")


def test_erro_inesperado_da_pagina_500_sem_traceback():
    # raise_server_exceptions=False: o TestClient devolve a resposta do servidor em vez
    # de lançar a exceção no teste, como faria um browser
    broken_client = TestClient(app, raise_server_exceptions=False)
    original = app.state.gateway
    app.state.gateway = BrokenGateway()
    try:
        response = broken_client.get("/search", params={"q": "coimbra"})
    finally:
        app.state.gateway = original
    assert response.status_code == 500
    assert "Ocorreu um erro inesperado" in response.text
    # O utilizador não vê o traceback nem a mensagem interna
    assert "Traceback" not in response.text
    assert "erro de programação simulado" not in response.text


# --- Painel das estatísticas ------------------------------------------------

def test_pagina_inicial_tem_o_painel_das_estatisticas():
    page = client.get("/").text
    for element_id in ("stats-status", "stats-top", "stats-barrels"):
        assert f'id="{element_id}"' in page
    assert "Tempo médio (décimas de segundo)" in page
    assert '<script src="/static/stats.js"></script>' in page


def test_stats_js_servido_e_sem_polling():
    response = client.get("/static/stats.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    script = response.text
    assert "/ws/stats" in script
    # Sem refresh periódico: nenhum setInterval nem pedidos HTTP repetidos
    assert "setInterval" not in script
    assert "fetch(" not in script
    # Texto posto com textContent, nunca com .innerHTML (as pesquisas vêm de utilizadores);
    # a palavra aparece no comentário que o explica, por isso procura-se o uso, com o ponto
    assert ".innerHTML" not in script


def test_so_a_pagina_inicial_abre_o_websocket():
    assert "stats.js" not in client.get("/nao-existe").text


# --- HTTPS (extra) ----------------------------------------------------------

def test_sem_certificado_o_servidor_usa_http():
    assert ssl_options({}) == {}
    # Chaves vazias, como no googol.env do repositório
    assert ssl_options({"WEB_SSL_CERTFILE": "", "WEB_SSL_KEYFILE": ""}) == {}


def test_com_certificado_e_chave_o_servidor_usa_https(tmp_path):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert.write_text("x")
    key.write_text("x")
    assert ssl_options({"WEB_SSL_CERTFILE": str(cert), "WEB_SSL_KEYFILE": str(key)}) == {
        "ssl_certfile": str(cert), "ssl_keyfile": str(key)}


def test_https_so_com_uma_das_chaves_termina_com_mensagem(tmp_path):
    cert = tmp_path / "cert.pem"
    cert.write_text("x")
    with pytest.raises(SystemExit) as error:
        ssl_options({"WEB_SSL_CERTFILE": str(cert), "WEB_SSL_KEYFILE": ""})
    assert "preencher WEB_SSL_CERTFILE e WEB_SSL_KEYFILE" in str(error.value)


def test_https_com_ficheiro_que_nao_existe_termina_com_mensagem(tmp_path):
    cert = tmp_path / "cert.pem"
    cert.write_text("x")
    with pytest.raises(SystemExit) as error:
        ssl_options({"WEB_SSL_CERTFILE": str(cert), "WEB_SSL_KEYFILE": str(tmp_path / "nao.pem")})
    assert "WEB_SSL_KEYFILE aponta para" in str(error.value)
    assert "que não existe" in str(error.value)


def test_certificados_fora_do_git():
    # A chave privada nunca pode ir para o repositório
    gitignore = (Path(__file__).parent.parent / ".gitignore").read_text(encoding="utf-8")
    assert "googol/config/certs/" in gitignore


def test_cookie_da_sessao_so_e_secure_com_https():
    # Nos testes não há certificado: HTTP, por isso o cookie não pode exigir HTTPS
    # (senão o browser nunca o enviaria). Com HTTPS, https_only=True (ver main.py).
    session = next(m for m in app.user_middleware if m.cls is SessionMiddleware)
    assert session.kwargs["https_only"] is False


class ClosingGateway:
    """Model falso que só regista se a ligação foi fechada."""

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_ligacao_a_gateway_fechada_quando_o_servidor_termina():
    # O "with" corre o lifespan: o arranque e, à saída, o fim do servidor
    original = app.state.gateway
    app.state.gateway = spy = ClosingGateway()
    try:
        with TestClient(app):
            assert not spy.closed
        assert spy.closed
    finally:
        app.state.gateway = original



@pytest.mark.parametrize("url, sent", [
    ("https://www.uc.pt", "https://www.uc.pt"),
    ("http://127.0.0.1:8000/x?a=1&b=2", "http://127.0.0.1:8000/x?a=1&b=2"),
    # Esquema em maiúsculas: aceite, e enviado em minúsculas (a Queue só aceita assim)
    ("HTTP://www.uc.pt/", "http://www.uc.pt/"),
])
def test_indexar_aceita_enderecos_web(fake, url, sent):
    assert client.post("/index-url", data={"url": url}).status_code == 200
    assert fake.requests[0].url == sent


@pytest.mark.parametrize("url", [u for u in INVALID_URLS if u.strip()])
def test_backlinks_recusa_o_que_nao_e_um_endereco_web_com_urlparse(fake, url):
    response = client.get("/backlinks", params={"url": url})
    assert response.status_code == 400
    assert fake.calls == 0



def test_criar_a_app_nao_le_a_configuracao_da_maquina(monkeypatch):
    # Os testes não podem depender do googol.env nem do secrets.env de quem os corre
    def no_config(*args, **kwargs):
        raise AssertionError("a create_app não devia ler a configuração da máquina")

    monkeypatch.setattr(config, "load_config", no_config)
    assert create_app(web_test_config()) is not None


def test_com_https_o_cookie_da_sessao_e_secure(tmp_path):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert.write_text("x")
    key.write_text("x")
    https_app = create_app(web_test_config(WEB_SSL_CERTFILE=str(cert), WEB_SSL_KEYFILE=str(key)))
    session = next(m for m in https_app.user_middleware if m.cls is SessionMiddleware)
    assert session.kwargs["https_only"] is True
    assert https_app.state.ssl_options == {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}


def test_caminho_relativo_do_certificado_conta_a_partir_de_googol():
    # O pytest corre a partir da raiz do projeto: "config/googol.env" só existe se o
    # caminho contar a partir de googol/ (aqui usa-se um ficheiro que existe sempre)
    options = ssl_options({"WEB_SSL_CERTFILE": "config/googol.env", "WEB_SSL_KEYFILE": "config/googol.env"})
    assert options["ssl_certfile"] == os.path.join(GOOGOL_DIR, "config/googol.env")


def test_https_no_secrets_env_e_nao_no_googol_env():
    # O certificado é de cada máquina: as chaves ficam no secrets.env (fora do Git)
    googol_env = dotenv_values(os.path.join(GOOGOL_DIR, "config", "googol.env"))
    example = dotenv_values(os.path.join(GOOGOL_DIR, "config", "secrets.env.example"))
    assert "WEB_SSL_CERTFILE" not in googol_env
    assert "WEB_SSL_CERTFILE" in example
