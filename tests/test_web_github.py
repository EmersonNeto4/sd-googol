"""Testes da integração com o GitHub no servidor Web.

``/github/login`` e ``/github/callback`` (ligar ao GitHub por OAuth 2.0) e
``/github/index`` (indexar 5 ficheiros a partir dos resultados).

Usam o ``TestClient`` do FastAPI, como o ``test_web_app.py``. Nenhum teste fala
com o GitHub: a troca do ``code`` pelo token (``requests.post``) e a pesquisa de
código (``requests.get``) do ``github_api`` são substituídas por funções que
devolvem respostas escolhidas pelo teste. A Gateway é a falsa do
``test_web_models.py``. O ``TestClient`` guarda o cookie da sessão entre
pedidos, como um browser.
"""
import base64
import json
from urllib.parse import parse_qs, urlparse

import grpc
import pytest
import requests
from fastapi.testclient import TestClient

from test_github_api import FakeRequest, FakeResponse, search_result
from test_web_app import web_test_config
from test_web_models import RETRIES, RETRY_WAIT, RPC_TIMEOUT, FakeGateway, start_server
from web import github_api
from web.github_auth import SESSION_ID_KEY
from web.main import create_app
from web.models import Gateway

CLIENT_ID = "id-da-app"
SECRET = "segredo-da-app"
TOKEN = "token-do-utilizador"
CALLBACK = "http://testserver/github/callback"


def make_client(**extra):
    """Uma app nova (com tokens e sessões vazios) e um cliente que não segue os redirects."""
    cfg = web_test_config(GITHUB_CLIENT_ID=CLIENT_ID, GITHUB_CLIENT_SECRET=SECRET, **extra)
    app = create_app(cfg)
    return app, TestClient(app, follow_redirects=False)


@pytest.fixture
def web(monkeypatch):
    """App com a OAuth App configurada e a troca do code simulada (devolve ``TOKEN``)."""
    exchange = FakeRequest(FakeResponse(json_data={"access_token": TOKEN, "token_type": "bearer"}))
    monkeypatch.setattr(github_api.requests, "post", exchange)
    app, client = make_client()
    client.exchange = exchange
    client.app_ = app
    return client


def start_login(client, q="grpc servicer"):
    """Faz o /github/login e devolve os parâmetros do URL de autorização do GitHub."""
    response = client.get("/github/login", params={"q": q})
    assert response.status_code == 303
    location = urlparse(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == github_api.AUTHORIZE_URL
    return {k: v[0] for k, v in parse_qs(location.query).items()}


def session_cookie(client):
    """O conteúdo da sessão tal como está no cookie (é só base64, assinado mas não cifrado)."""
    data = client.cookies["session"].split(".")[0]
    return json.loads(base64.b64decode(data + "=" * (-len(data) % 4)))


def user_token(client):
    """O token guardado no servidor para o browser deste cliente.

    Quando a sessão fica vazia, o Starlette apaga o cookie: sem cookie, não há token.
    """
    if "session" not in client.cookies:
        return None
    session_id = session_cookie(client).get(SESSION_ID_KEY)
    return client.app_.state.github._tokens.get(session_id)


# --- login ------------------------------------------------------------------

def test_login_redireciona_para_o_github_com_state(web):
    params = start_login(web)
    assert params["client_id"] == CLIENT_ID
    # O redirect_uri é o endereço do callback tal como o browser chega ao servidor
    assert params["redirect_uri"] == CALLBACK
    assert len(params["state"]) >= 32
    # O state fica na sessão para o callback o conferir
    assert session_cookie(web)["github_state"] == params["state"]


def test_login_nunca_leva_o_secret(web):
    response = web.get("/github/login")
    assert SECRET not in response.headers["location"]


def test_sem_oauth_app_configurada_mostra_erro(monkeypatch):
    app = create_app(web_test_config())
    client = TestClient(app, follow_redirects=False)
    for path in ("/github/login", "/github/callback?code=x&state=y"):
        response = client.get(path)
        assert response.status_code == 503
        assert "secrets.env" in response.text


# --- callback ---------------------------------------------------------------

def test_callback_guarda_o_token_e_volta_a_pesquisa(web):
    state = start_login(web, q="grpc servicer")["state"]
    response = web.get("/github/callback", params={"code": "c0de", "state": state,
                                                   "iss": github_api.ISSUER})
    assert response.status_code == 303
    assert response.headers["location"] == "/search?q=grpc+servicer"
    assert user_token(web) == TOKEN
    # A troca usou o code recebido e o mesmo redirect_uri do pedido de autorização
    _, kwargs = web.exchange.calls[0]
    assert kwargs["data"]["code"] == "c0de"
    assert kwargs["data"]["redirect_uri"] == CALLBACK


def test_callback_sem_pesquisa_volta_a_pagina_inicial(web):
    state = start_login(web, q="")["state"]
    response = web.get("/github/callback", params={"code": "c0de", "state": state})
    assert response.headers["location"] == "/"


def test_token_nunca_vai_para_o_cookie(web):
    state = start_login(web)["state"]
    web.get("/github/callback", params={"code": "c0de", "state": state})
    session = session_cookie(web)
    assert TOKEN not in json.dumps(session)
    # O cookie só leva o identificador que aponta para o token no servidor
    assert SESSION_ID_KEY in session


def test_state_errado_e_recusado_sem_trocar_o_code(web):
    start_login(web)
    response = web.get("/github/callback", params={"code": "c0de", "state": "outro"})
    assert response.status_code == 400
    assert web.exchange.calls == []
    assert user_token(web) is None


def test_callback_sem_login_comecado_e_recusado(web):
    # Ex.: outro site manda o browser para o callback com um code da conta do atacante (CSRF)
    response = web.get("/github/callback", params={"code": "c0de", "state": "qualquer"})
    assert response.status_code == 400
    assert web.exchange.calls == []


def test_cada_state_so_serve_uma_vez(web):
    state = start_login(web)["state"]
    web.get("/github/callback", params={"code": "c0de", "state": state})
    # Ex.: o utilizador recarrega a página do callback
    response = web.get("/github/callback", params={"code": "c0de", "state": state})
    assert response.status_code == 400
    assert len(web.exchange.calls) == 1


def test_iss_de_outro_emissor_e_recusado(web):
    state = start_login(web)["state"]
    response = web.get("/github/callback", params={"code": "c0de", "state": state,
                                                   "iss": "https://outro.example/oauth"})
    assert response.status_code == 400
    assert web.exchange.calls == []


def test_utilizador_recusa_no_github(web):
    state = start_login(web)["state"]
    response = web.get("/github/callback", params={"error": "access_denied", "state": state})
    assert response.status_code == 400
    assert "não foi autorizado" in response.text
    assert web.exchange.calls == []
    # O state deixa de valer: não pode ser reaproveitado
    assert "github_state" not in session_cookie(web)


def test_callback_sem_code(web):
    state = start_login(web)["state"]
    assert web.get("/github/callback", params={"state": state}).status_code == 400


@pytest.mark.parametrize("result", [
    requests.ConnectionError(),
    FakeResponse(json_data={"error": "bad_verification_code",
                            "error_description": "The code passed is incorrect or expired."}),
])
def test_troca_falhada_mostra_erro_502(web, result):
    web.exchange.result = result
    state = start_login(web)["state"]
    response = web.get("/github/callback", params={"code": "c0de", "state": state})
    assert response.status_code == 502
    assert "Erro 502" in response.text
    assert user_token(web) is None


def test_novo_login_substitui_o_token_anterior(web):
    state = start_login(web)["state"]
    web.get("/github/callback", params={"code": "c1", "state": state})
    first_session = session_cookie(web)[SESSION_ID_KEY]
    web.exchange.result = FakeResponse(json_data={"access_token": "token-novo"})
    state = start_login(web)["state"]
    web.get("/github/callback", params={"code": "c2", "state": state})
    assert user_token(web) == "token-novo"
    # O token antigo não fica esquecido no servidor
    assert first_session not in web.app_.state.github._tokens


# --- indexar os ficheiros do GitHub a partir dos resultados -----------------

FILES = [f"src/f{i}.py" for i in range(5)]
FILE_URLS = [f"https://github.com/dono/repo/blob/main/{p}" for p in FILES]


class GatewayThatDies(FakeGateway):
    """Gateway falsa que aceita ``ok`` pedidos de indexação e depois deixa de responder."""

    def __init__(self, ok):
        super().__init__()
        self.ok = ok

    def IndexUrl(self, request, context):
        if len(self.requests) >= self.ok:
            context.abort(grpc.StatusCode.UNAVAILABLE, "fila em baixo")
        return super().IndexUrl(request, context)


@pytest.fixture
def gateway(web):
    """Liga a app do ``web`` a uma Gateway falsa. O teste pode trocá-la com ``use_gateway``."""
    started = []

    def use_gateway(servicer):
        server, address = start_server(servicer)
        started.append(server)
        web.app_.state.gateway = Gateway(address, RPC_TIMEOUT, RETRIES, RETRY_WAIT)
        return servicer

    fake = use_gateway(FakeGateway())
    fake.use = use_gateway
    yield fake
    web.app_.state.gateway.close()
    for server in started:
        server.stop(grace=None)


@pytest.fixture
def code_search(monkeypatch):
    """Simula o /search/code do GitHub, com os 5 ficheiros de ``FILES`` por omissão."""
    fake = FakeRequest(FakeResponse(json_data=search_result(*FILES)))
    monkeypatch.setattr(github_api.requests, "get", fake)
    return fake


def connect(client):
    """Faz o login no GitHub (login + callback) para este browser ficar com token."""
    state = start_login(client)["state"]
    client.get("/github/callback", params={"code": "c0de", "state": state})
    assert user_token(client) == TOKEN


def indexed(gateway):
    """URLs que a Gateway falsa recebeu no IndexUrl, pela ordem em que chegaram."""
    return [r.url for r in gateway.requests if hasattr(r, "url") and not hasattr(r, "terms")]


def test_resultados_mostram_o_botao_e_o_aviso_de_autorizacao(web, gateway):
    page = web.get("/search", params={"q": "grpc"}).text
    assert 'action="/github/index"' in page
    assert "pede para autorizar" in page


def test_depois_de_ligado_o_aviso_desaparece(web, gateway):
    connect(web)
    page = web.get("/search", params={"q": "grpc"}).text
    assert 'action="/github/index"' in page
    assert "pede para autorizar" not in page


def test_sem_oauth_app_nao_ha_botao():
    app = create_app(web_test_config())
    servicer = FakeGateway()
    server, address = start_server(servicer)
    app.state.gateway = Gateway(address, RPC_TIMEOUT, RETRIES, RETRY_WAIT)
    try:
        page = TestClient(app).get("/search", params={"q": "grpc"}).text
        assert "/github/index" not in page
    finally:
        app.state.gateway.close()
        server.stop(grace=None)


def test_sem_token_vai_primeiro_ao_login(web, code_search):
    response = web.post("/github/index", data={"q": "grpc servicer"})
    assert response.status_code == 303
    assert response.headers["location"] == "/github/login?q=grpc+servicer"
    assert code_search.calls == []


def test_indexa_os_5_ficheiros_pela_ordem_do_github(web, gateway, code_search):
    connect(web)
    response = web.post("/github/index", data={"q": "grpc servicer"})
    assert response.status_code == 303
    assert response.headers["location"] == "/search?q=grpc+servicer"
    # A pesquisa no GitHub usou os termos e o token deste browser
    _, kwargs = code_search.calls[0]
    assert kwargs["params"]["q"] == "grpc servicer"
    assert kwargs["headers"]["Authorization"] == f"Bearer {TOKEN}"
    # Enviados do último para o primeiro: cada um vai para o início da fila,
    # por isso no fim a fila fica pela ordem de relevância do GitHub
    assert indexed(gateway) == FILE_URLS[::-1]


def test_resultado_aparece_uma_so_vez(web, gateway, code_search):
    connect(web)
    web.post("/github/index", data={"q": "grpc"})
    page = web.get("/search", params={"q": "grpc"}).text
    assert "5 ficheiro(s) do GitHub enviados para indexar" in page
    for url in FILE_URLS:
        assert f'href="{url}"' in page
    # Recarregar a página não mostra outra vez nem volta a pesquisar no GitHub
    assert "enviados para indexar" not in web.get("/search", params={"q": "grpc"}).text
    assert len(code_search.calls) == 1


def test_github_sem_resultados(web, gateway, code_search):
    connect(web)
    code_search.result = FakeResponse(json_data=search_result())
    web.post("/github/index", data={"q": "xyzzy"})
    assert "não encontrou ficheiros" in web.get("/search", params={"q": "xyzzy"}).text
    assert indexed(gateway) == []


def test_token_recusado_esquece_o_token_e_volta_ao_login(web, gateway, code_search):
    connect(web)
    code_search.result = FakeResponse(status_code=401, json_data={"message": "Bad credentials"})
    response = web.post("/github/index", data={"q": "grpc"})
    assert response.headers["location"] == "/github/login?q=grpc"
    assert user_token(web) is None


def test_limite_de_pedidos_mostra_o_erro_e_mantem_o_token(web, gateway, code_search):
    connect(web)
    code_search.result = FakeResponse(status_code=403, json_data={}, headers={"Retry-After": "30"})
    response = web.post("/github/index", data={"q": "grpc"})
    assert response.headers["location"] == "/search?q=grpc"
    assert "Limite de pesquisas" in web.get("/search", params={"q": "grpc"}).text
    assert user_token(web) == TOKEN


def test_gateway_cai_a_meio(web, gateway, code_search):
    connect(web)
    dying = gateway.use(GatewayThatDies(ok=2))
    web.post("/github/index", data={"q": "grpc"})
    page = web.get("/search", params={"q": "grpc"}).text
    assert "Só 2 de 5" in page
    # Entraram os 2 últimos (os primeiros a ser enviados); os outros não foram tentados outra vez
    assert indexed(dying) == [FILE_URLS[4], FILE_URLS[3]]


def test_urls_que_nao_sao_web_nao_sao_enviados(web, gateway, code_search):
    connect(web)
    body = search_result("a.py")
    body["items"].append({"name": "x", "html_url": "javascript:alert(1)"})
    code_search.result = FakeResponse(json_data=body)
    web.post("/github/index", data={"q": "grpc"})
    assert indexed(gateway) == ["https://github.com/dono/repo/blob/main/a.py"]


def test_pesquisa_vazia_volta_ao_inicio(web, code_search):
    response = web.post("/github/index", data={"q": "  "})
    assert response.headers["location"] == "/"
    assert code_search.calls == []


def test_indexar_sem_oauth_app_configurada():
    client = TestClient(create_app(web_test_config()), follow_redirects=False)
    assert client.post("/github/index", data={"q": "grpc"}).status_code == 503
