"""Integração com o GitHub por REST: autenticação OAuth 2.0.

Usa o fluxo *authorization code* de uma OAuth App do GitHub:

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


class GitHubError(Exception):
    """Falha ao falar com o GitHub. A mensagem pode ser mostrada ao utilizador."""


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
