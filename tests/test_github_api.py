"""Testes da integração com o GitHub (``googol/web/github_api.py``): OAuth 2.0.

Nenhum teste faz pedidos reais ao GitHub: o ``requests.post`` é substituído
por uma função que regista o pedido e devolve uma resposta escolhida pelo teste.
"""
from urllib.parse import parse_qs, urlparse

import pytest
import requests

from web import github_api
from web.github_api import GitHubError

CLIENT_ID = "id123"
SECRET = "segredo456"
REDIRECT = "http://127.0.0.1:8000/github/callback"


class FakeResponse:
    """Resposta HTTP mínima, com o que o ``exchange_code`` usa."""

    def __init__(self, status_code=200, json_data=None, invalid_json=False):
        self.status_code = status_code
        self._json = json_data
        self._invalid = invalid_json

    def json(self):
        if self._invalid:
            raise ValueError("não é JSON")
        return self._json


@pytest.fixture
def fake_post(monkeypatch):
    """Substitui o ``requests.post``. O teste escolhe a resposta (ou a exceção) em ``fake.result``."""

    class Fake:
        result = FakeResponse(json_data={"access_token": "tok", "token_type": "bearer", "scope": ""})
        calls = []

        def __call__(self, url, **kwargs):
            self.calls.append((url, kwargs))
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

    fake = Fake()
    fake.calls = []
    monkeypatch.setattr(github_api.requests, "post", fake)
    return fake


def exchange():
    return github_api.exchange_code(CLIENT_ID, SECRET, "code789", REDIRECT, timeout=5)


# --- state ---------------------------------------------------------------

def test_state_e_aleatorio_e_comprido():
    a, b = github_api.new_state(), github_api.new_state()
    assert a != b
    assert len(a) >= 32


def test_check_state():
    assert github_api.check_state("abc", "abc")
    assert not github_api.check_state("abc", "abd")
    # Sem state guardado na sessão, ou sem state no callback: recusa sempre
    assert not github_api.check_state(None, "abc")
    assert not github_api.check_state("abc", None)
    assert not github_api.check_state("", "")


# --- URL de autorização --------------------------------------------------

def test_url_de_autorizacao_tem_os_parametros():
    url = github_api.authorize_url(CLIENT_ID, REDIRECT, "st")
    parts = urlparse(url)
    params = parse_qs(parts.query)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == github_api.AUTHORIZE_URL
    assert params["client_id"] == [CLIENT_ID]
    assert params["redirect_uri"] == [REDIRECT]
    assert params["state"] == ["st"]
    # Sem scope: só acesso público
    assert "scope" not in params


def test_url_de_autorizacao_com_scope():
    params = parse_qs(urlparse(github_api.authorize_url(CLIENT_ID, REDIRECT, "st", "read:user")).query)
    assert params["scope"] == ["read:user"]


def test_url_de_autorizacao_nao_leva_o_secret():
    # O secret nunca pode ir para o browser
    assert SECRET not in github_api.authorize_url(CLIENT_ID, REDIRECT, "st")


# --- troca do code pelo token --------------------------------------------

def test_troca_devolve_o_token(fake_post):
    assert exchange() == "tok"


def test_troca_pede_json_com_timeout_e_secret_no_corpo(fake_post):
    exchange()
    url, kwargs = fake_post.calls[0]
    assert url == github_api.TOKEN_URL
    assert kwargs["headers"]["Accept"] == "application/json"
    assert kwargs["timeout"] == 5
    # O secret vai no corpo do POST, não no URL
    assert kwargs["data"]["client_secret"] == SECRET
    assert SECRET not in url
    assert kwargs["data"]["code"] == "code789"
    assert kwargs["data"]["redirect_uri"] == REDIRECT


def test_github_recusa_com_200_e_campo_error(fake_post):
    # É assim que o GitHub responde a um code expirado ou já usado
    fake_post.result = FakeResponse(json_data={
        "error": "bad_verification_code",
        "error_description": "The code passed is incorrect or expired.",
    })
    with pytest.raises(GitHubError, match="incorrect or expired"):
        exchange()


def test_codigo_http_diferente_de_200(fake_post):
    fake_post.result = FakeResponse(status_code=503)
    with pytest.raises(GitHubError, match="503"):
        exchange()


@pytest.mark.parametrize("error", [requests.ConnectionError(), requests.Timeout()])
def test_falha_de_rede_ou_timeout(fake_post, error):
    fake_post.result = error
    with pytest.raises(GitHubError, match="contactar o GitHub"):
        exchange()


def test_resposta_que_nao_e_json(fake_post):
    fake_post.result = FakeResponse(invalid_json=True)
    with pytest.raises(GitHubError, match="inválida"):
        exchange()


def test_resposta_sem_token(fake_post):
    fake_post.result = FakeResponse(json_data={"token_type": "bearer"})
    with pytest.raises(GitHubError, match="nenhum token"):
        exchange()
