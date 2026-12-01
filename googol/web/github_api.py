"""Integração com o GitHub por REST: autenticação OAuth 2.0 e pesquisa de código.

Depois de uma pesquisa no Googol, o utilizador pode pedir para indexar 5
ficheiros do GitHub que contenham os mesmos termos (``search_code``). A API de
pesquisa de código exige autenticação, que é obtida com o fluxo
*authorization code* de uma OAuth App do GitHub:

1. o servidor Web redireciona o browser para ``AUTHORIZE_URL`` (ver
   ``authorize_url``), com um ``state`` aleatório guardado na sessão;
2. o utilizador autoriza no GitHub, e o GitHub manda o browser de volta para o
   ``redirect_uri`` com um ``code`` e o mesmo ``state``;
3. o servidor confirma o ``state`` (``check_state``) e troca o ``code`` por um
   token (``exchange_code``). Este pedido leva o *client secret*, por isso é
   feito pelo servidor e nunca passa pelo browser.

Os pedidos são feitos à mão com o ``requests``, sem bibliotecas do GitHub
(ex.: PyGithub), como pede o enunciado. O módulo não lê a configuração nem
depende do FastAPI: recebe tudo por parâmetro, e quem o chama (as rotas do
servidor Web) lê os valores do ``config``.
"""
import secrets
from urllib.parse import urlencode

import requests

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
# Valor do parâmetro iss que o GitHub junta ao callback (RFC 9207): identifica quem emitiu a resposta
ISSUER = "https://github.com/login/oauth"
SEARCH_CODE_URL = "https://api.github.com/search/code"
# Versão da API REST indicada no enunciado; o GitHub mantém o formato das
# respostas enquanto a versão pedida for suportada
API_VERSION = "2026-03-10"
# O enunciado pede 5 ficheiros por pesquisa
FILES_PER_SEARCH = 5


class GitHubError(Exception):
    """Falha ao falar com o GitHub. A mensagem pode ser mostrada ao utilizador."""


class GitHubAuthError(GitHubError):
    """O token foi recusado (inválido, expirado ou revogado).

    É uma classe à parte porque pede outra reação: esquecer o token da sessão
    e voltar a pedir a autorização ao utilizador.
    """


def new_state():
    """Valor aleatório para o parâmetro ``state`` (proteção contra CSRF).

    Fica guardado na sessão do utilizador antes do redirect e tem de voltar igual
    no callback. Sem isto, outro site podia mandar o browser da vítima para o
    nosso callback com um ``code`` da conta do atacante.
    """
    return secrets.token_urlsafe(32)


def check_state(expected, received):
    """``True`` se o ``state`` recebido no callback é o que foi guardado na sessão.

    Usa ``compare_digest``, que demora o mesmo tempo quer as strings sejam
    parecidas ou não, para não dar pistas sobre o valor certo.
    """
    if not expected or not received:
        return False
    return secrets.compare_digest(expected, received)


def authorize_url(client_id, redirect_uri, state, scope=""):
    """URL da página do GitHub onde o utilizador autoriza a nossa app.

    :param scope: permissões pedidas, separadas por espaços. Vazio = só acesso
        público, que chega para pesquisar código em repositórios públicos.
    """
    params = {"client_id": client_id, "redirect_uri": redirect_uri, "state": state}
    if scope:
        params["scope"] = scope
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def exchange_code(client_id, client_secret, code, redirect_uri, timeout):
    """Troca o ``code`` recebido no callback por um token de acesso.

    O ``redirect_uri`` tem de ser o mesmo do pedido de autorização. O GitHub só
    devolve JSON com ``Accept: application/json``. Quando recusa o pedido
    (ex.: ``code`` expirado ou já usado), responde 200 com um campo ``error``,
    por isso não basta ver o código HTTP.

    :param timeout: segundos até desistir do pedido.
    :return: o ``access_token``.
    :raises GitHubError: se o GitHub não responder, recusar ou responder sem token.
    """
    try:
        response = requests.post(
            TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
            headers={"Accept": "application/json"},
            timeout=timeout,
        )
    except requests.RequestException as e:
        raise GitHubError(f"Não foi possível contactar o GitHub ({type(e).__name__})") from e

    if response.status_code != 200:
        raise GitHubError(f"O GitHub respondeu com o código HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as e:
        raise GitHubError("O GitHub devolveu uma resposta inválida") from e

    if "error" in data:
        reason = data.get("error_description") or data["error"]
        raise GitHubError(f"O GitHub recusou a autorização: {reason}")
    token = data.get("access_token")
    if not token:
        raise GitHubError("O GitHub não devolveu nenhum token")
    return token


def search_code(terms, token, timeout, limit=FILES_PER_SEARCH):
    """URLs de ficheiros do GitHub que contêm todos os termos, no máximo ``limit``.

    Chama ``GET /search/code`` com os termos separados por espaços, que o
    GitHub trata como AND (tal como a pesquisa do Googol). Devolve o
    ``html_url`` de cada ficheiro, a página ``github.com/.../blob/...``: é HTML,
    o único tipo de conteúdo que os downloaders indexam.

    A pesquisa de código tem um limite de pedidos próprio, mais baixo do que o
    resto da API (cerca de 10 por minuto por utilizador).

    :param terms: lista de termos da pesquisa. Sem termos, devolve ``[]`` sem
        fazer nenhum pedido.
    :param token: token obtido com ``exchange_code``.
    :param timeout: segundos até desistir do pedido.
    :raises GitHubAuthError: se o GitHub recusar o token (401).
    :raises GitHubError: noutras falhas: rede, limite de pedidos, pesquisa inválida.
    """
    query = " ".join(term for term in terms if term.strip())
    if not query:
        return []
    try:
        response = requests.get(
            SEARCH_CODE_URL,
            params={"q": query, "per_page": limit},
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
            },
            timeout=timeout,
        )
    except requests.RequestException as e:
        raise GitHubError(f"Não foi possível contactar o GitHub ({type(e).__name__})") from e

    _check_search_status(response)
    try:
        items = response.json().get("items", [])
    except (ValueError, AttributeError) as e:
        raise GitHubError("O GitHub devolveu uma resposta inválida") from e
    urls = [item["html_url"] for item in items if isinstance(item, dict) and item.get("html_url")]
    return urls[:limit]


def _check_search_status(response):
    """Converte uma resposta de erro do ``/search/code`` num ``GitHubError`` com uma mensagem clara.

    O GitHub assinala o limite de pedidos com 429, ou com 403 e o cabeçalho
    ``x-ratelimit-remaining: 0`` (limite principal) ou ``retry-after`` (limite
    secundário). Um 403 sem nenhum destes é uma recusa por permissões.
    """
    status = response.status_code
    if status == 200:
        return
    if status == 401:
        raise GitHubAuthError("O GitHub recusou o token: é preciso voltar a autorizar o acesso")
    headers = response.headers
    if status == 429 or (status == 403 and (headers.get("x-ratelimit-remaining") == "0"
                                            or "retry-after" in headers)):
        wait = headers.get("retry-after")
        when = f"daqui a {wait} s" if wait else "daqui a um minuto"
        raise GitHubError(f"Limite de pesquisas no GitHub atingido: tente outra vez {when}")
    if status == 422:
        raise GitHubError("O GitHub não aceitou esta pesquisa")
    raise GitHubError(f"O GitHub respondeu com o código HTTP {status}")
