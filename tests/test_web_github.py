"""Testes da ligação ao GitHub pelo servidor Web: ``/github/login`` e ``/github/callback``.

Usam o ``TestClient`` do FastAPI, como o ``test_web_app.py``. Nenhum teste fala
com o GitHub: a troca do ``code`` pelo token (``requests.post`` no
``github_api``) é substituída por uma função que devolve uma resposta escolhida
pelo teste. O ``TestClient`` guarda o cookie da sessão entre pedidos, como um browser.
"""
import base64
import json
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from fastapi.testclient import TestClient

from test_github_api import FakeRequest, FakeResponse
from test_web_app import web_test_config
from web import github_api
from web.github_auth import SESSION_ID_KEY
from web.main import create_app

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
    """O token guardado no servidor para o browser deste cliente."""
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
