"""Model da ligação ao GitHub: a OAuth App e os tokens dos utilizadores ligados.

As rotas ``/github/login`` e ``/github/callback`` (``routes.py``) usam esta
classe; os pedidos REST ao GitHub estão no ``github_api.py``.

Onde fica cada coisa:

- o ``state`` do OAuth fica na sessão do browser. A sessão do Starlette guarda
  os dados no próprio cookie, assinado (o browser não os pode alterar) mas não
  cifrado (o browser consegue lê-los). O ``state`` não é secreto, por isso
  pode ficar lá;
- o token do GitHub fica no servidor, num dicionário em memória, e o cookie
  só leva um identificador aleatório que aponta para ele. Assim o token nunca
  chega ao browser. Se o servidor reiniciar, os tokens perdem-se e o
  utilizador volta a ligar-se ao GitHub.

As rotas são funções normais (``def``) e o FastAPI corre-as em várias threads
ao mesmo tempo, por isso o dicionário dos tokens é protegido por um lock.
"""
import secrets
import threading

from web import github_api

# Chaves usadas na sessão do browser
STATE_KEY = "github_state"
SESSION_ID_KEY = "github_session"


class InvalidCallback(github_api.GitHubError):
    """O callback não corresponde a um login começado neste browser (``state`` ou ``iss`` errados).

    É um pedido inválido (HTTP 400), e não uma falha do GitHub (HTTP 502).
    """


class GitHubAuth:
    """A OAuth App do Googol e os tokens de quem já autorizou o acesso ao GitHub.

    Há uma só instância para todo o servidor Web (``app.state.github``), como a
    ligação à Gateway.
    """

    def __init__(self, client_id, client_secret, timeout):
        """
        :param client_id: ``GITHUB_CLIENT_ID`` do ``secrets.env`` (``None`` se faltar).
        :param client_secret: ``GITHUB_CLIENT_SECRET`` do ``secrets.env`` (``None`` se faltar).
        :param timeout: segundos até desistir de um pedido ao GitHub.
        """
        self.client_id = client_id
        self.client_secret = client_secret
        self.timeout = timeout
        self._tokens = {}
        self._lock = threading.Lock()

    @property
    def enabled(self):
        """``False`` se falta a OAuth App no ``secrets.env``: a integração fica desligada."""
        return bool(self.client_id and self.client_secret)

    def login_url(self, session, redirect_uri):
        """URL da página de autorização do GitHub, com um ``state`` novo guardado na sessão."""
        state = github_api.new_state()
        session[STATE_KEY] = state
        return github_api.authorize_url(self.client_id, redirect_uri, state)

    def finish_login(self, session, code, state, issuer, redirect_uri):
        """Trata o regresso do GitHub ao callback e guarda o token do utilizador.

        O ``state`` guardado sai da sessão logo aqui, quer o login corra bem quer
        não: cada ``state`` só serve uma vez, e um callback repetido (ex.: o
        utilizador recarrega a página) é recusado.

        :param issuer: o parâmetro ``iss`` do callback (``None`` se não vier).
            Quando vem, tem de ser o do GitHub (RFC 9207): confirma que a
            resposta foi mesmo emitida pelo servidor de autorização do GitHub.
        :raises InvalidCallback: ``state`` ou ``iss`` errados.
        :raises github_api.GitHubError: a troca do ``code`` pelo token falhou.
        """
        expected = session.pop(STATE_KEY, None)
        if not github_api.check_state(expected, state):
            raise InvalidCallback("O pedido de autorização não é válido ou expirou: "
                                  "volte a carregar em \"Ligar ao GitHub\"")
        if issuer is not None and issuer != github_api.ISSUER:
            raise InvalidCallback("A resposta de autorização não veio do GitHub")
        token = github_api.exchange_code(self.client_id, self.client_secret, code,
                                         redirect_uri, self.timeout)
        session_id = secrets.token_urlsafe(16)
        with self._lock:
            # Um login novo substitui o anterior deste browser
            old = session.get(SESSION_ID_KEY)
            if old is not None:
                self._tokens.pop(old, None)
            self._tokens[session_id] = token
        session[SESSION_ID_KEY] = session_id

    def cancel_login(self, session):
        """Desiste do login em curso (ex.: o utilizador recusou no GitHub): o ``state`` deixa de valer."""
        session.pop(STATE_KEY, None)

    def token(self, session):
        """O token do GitHub deste browser, ou ``None`` se ainda não se ligou."""
        session_id = session.get(SESSION_ID_KEY)
        if session_id is None:
            return None
        with self._lock:
            return self._tokens.get(session_id)

    def forget(self, session):
        """Esquece o token deste browser (ex.: o GitHub recusou-o)."""
        session_id = session.pop(SESSION_ID_KEY, None)
        if session_id is not None:
            with self._lock:
                self._tokens.pop(session_id, None)
