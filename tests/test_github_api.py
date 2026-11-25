"""Testes da integração com o GitHub (``googol/web/github_api.py``): OAuth 2.0 e pesquisa de código.

Nenhum teste faz pedidos reais ao GitHub: o ``requests.post`` e o ``requests.get``
são substituídos por funções que registam o pedido e devolvem uma resposta
escolhida pelo teste.
"""
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from requests.structures import CaseInsensitiveDict

from web import github_api
from web.github_api import GitHubAuthError, GitHubError

CLIENT_ID = "id123"
SECRET = "segredo456"
REDIRECT = "http://127.0.0.1:8000/github/callback"


class FakeResponse:
    """Resposta HTTP mínima, com o que o módulo usa.

    Os cabeçalhos são um ``CaseInsensitiveDict``, como no ``requests``: o GitHub
    pode mandar ``Retry-After`` ou ``retry-after``.
    """

    def __init__(self, status_code=200, json_data=None, invalid_json=False, headers=None):
        self.status_code = status_code
        self._json = json_data
        self._invalid = invalid_json
        self.headers = CaseInsensitiveDict(headers or {})

    def json(self):
        if self._invalid:
            raise ValueError("não é JSON")
        return self._json


class FakeRequest:
    """Substituto do ``requests.post``/``get``: regista as chamadas e devolve ``result``.

    Se ``result`` for uma exceção, lança-a, para simular falhas de rede.
    """

    def __init__(self, result):
        self.result = result
        self.calls = []

    def __call__(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def fake_post(monkeypatch):
    """Troca do code pelo token, com uma resposta de sucesso por omissão."""
    fake = FakeRequest(FakeResponse(json_data={"access_token": "tok", "token_type": "bearer", "scope": ""}))
    monkeypatch.setattr(github_api.requests, "post", fake)
    return fake


def search_result(*paths):
    """Corpo de uma resposta do ``/search/code`` com um ficheiro por caminho."""
    return {
        "total_count": len(paths),
        "incomplete_results": False,
        "items": [{"name": p.rsplit("/", 1)[-1], "path": p,
                   "html_url": f"https://github.com/dono/repo/blob/main/{p}"} for p in paths],
    }


@pytest.fixture
def fake_get(monkeypatch):
    """Pesquisa de código, com 2 ficheiros encontrados por omissão."""
    fake = FakeRequest(FakeResponse(json_data=search_result("a.py", "src/b.py")))
    monkeypatch.setattr(github_api.requests, "get", fake)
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


# --- pesquisa de código ----------------------------------------------------

def search(terms=("universidade", "coimbra")):
    return github_api.search_code(list(terms), "tok", timeout=5)


def test_pesquisa_devolve_os_html_url(fake_get):
    assert search() == [
        "https://github.com/dono/repo/blob/main/a.py",
        "https://github.com/dono/repo/blob/main/src/b.py",
    ]


def test_pesquisa_junta_os_termos_e_pede_5(fake_get):
    search()
    url, kwargs = fake_get.calls[0]
    assert url == github_api.SEARCH_CODE_URL
    assert kwargs["params"] == {"q": "universidade coimbra", "per_page": 5}
    assert kwargs["headers"]["Authorization"] == "Bearer tok"
    assert kwargs["headers"]["Accept"] == "application/vnd.github+json"
    assert kwargs["headers"]["X-GitHub-Api-Version"] == github_api.API_VERSION
    assert kwargs["timeout"] == 5


def test_nunca_devolve_mais_do_que_o_limite(fake_get):
    fake_get.result = FakeResponse(json_data=search_result(*[f"f{i}.py" for i in range(8)]))
    assert len(search()) == 5


def test_ignora_itens_sem_html_url(fake_get):
    body = search_result("a.py")
    body["items"].append({"name": "x"})
    fake_get.result = FakeResponse(json_data=body)
    assert search() == ["https://github.com/dono/repo/blob/main/a.py"]


def test_sem_resultados(fake_get):
    fake_get.result = FakeResponse(json_data=search_result())
    assert search() == []


def test_sem_termos_nao_faz_pedido(fake_get):
    assert search(terms=[]) == []
    assert search(terms=["  "]) == []
    assert fake_get.calls == []


def test_token_recusado_da_erro_de_autenticacao(fake_get):
    fake_get.result = FakeResponse(status_code=401, json_data={"message": "Bad credentials"})
    with pytest.raises(GitHubAuthError):
        search()


@pytest.mark.parametrize("status, headers", [
    (429, {}),
    (403, {"x-ratelimit-remaining": "0"}),
    (403, {"Retry-After": "30"}),
])
def test_limite_de_pedidos(fake_get, status, headers):
    fake_get.result = FakeResponse(status_code=status, json_data={}, headers=headers)
    with pytest.raises(GitHubError, match="Limite de pesquisas") as info:
        search()
    # O limite não é um problema do token: não pode obrigar a voltar a autorizar
    assert not isinstance(info.value, GitHubAuthError)


def test_limite_secundario_diz_quanto_esperar(fake_get):
    fake_get.result = FakeResponse(status_code=403, json_data={}, headers={"Retry-After": "30"})
    with pytest.raises(GitHubError, match="30 s"):
        search()


def test_403_sem_limite_e_outra_recusa(fake_get):
    fake_get.result = FakeResponse(status_code=403, json_data={"message": "Forbidden"})
    with pytest.raises(GitHubError, match="403"):
        search()


def test_pesquisa_invalida(fake_get):
    fake_get.result = FakeResponse(status_code=422, json_data={"message": "Validation Failed"})
    with pytest.raises(GitHubError, match="não aceitou"):
        search()


@pytest.mark.parametrize("error", [requests.ConnectionError(), requests.Timeout()])
def test_pesquisa_com_falha_de_rede(fake_get, error):
    fake_get.result = error
    with pytest.raises(GitHubError, match="contactar o GitHub"):
        search()


@pytest.mark.parametrize("response", [
    FakeResponse(invalid_json=True),
    FakeResponse(json_data=["não", "é", "um", "objeto"]),
])
def test_pesquisa_com_resposta_invalida(fake_get, response):
    fake_get.result = response
    with pytest.raises(GitHubError, match="inválida"):
        search()
