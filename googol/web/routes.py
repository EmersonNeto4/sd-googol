"""Controllers do servidor Web: as rotas que o browser pede.

Cada rota recebe o pedido HTTP, chama o model (``request.app.state.gateway``,
um ``web.models.Gateway``) e devolve um template (view) com os dados.

As rotas são funções normais (``def``) e não ``async def``: o FastAPI corre-as
numa pool de threads, por isso uma chamada gRPC que demore (ex.: a Gateway à
espera de um barrel) não bloqueia os pedidos dos outros browsers.
"""
import os
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Form, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from web import github_api
from web.ai_api import AIError
from web.github_api import GitHubAuthError, GitHubError
from web.github_auth import InvalidCallback
from web.models import GatewayUnavailable

router = APIRouter()

# Mensagem para um URL que não é um endereço web
INVALID_URL = ("O URL tem de começar por http:// ou https:// e ter o nome de uma máquina, "
               "sem espaços (ex.: https://docs.python.org/3/)")


def clean_web_url(url):
    """O URL pronto a enviar à Gateway, ou ``None`` se não for um endereço web completo.

    Um endereço web completo tem o esquema ``http`` ou ``https``, o nome de uma
    máquina e nenhum espaço. Validar o que o utilizador escreve é trabalho do
    controller. O resto da normalização (tirar o ``#fragmento``, ...) fica para
    a Queue, que a faz a tudo o que recebe (``normalize_url``).

    - O esquema pode vir em maiúsculas (``HTTP://...``): o ``urlparse`` passa-o
      a minúsculas, e o URL é devolvido assim (``geturl``). É preciso: o
      ``normalize_url`` da Queue só aceita ``http://`` e ``https://`` em
      minúsculas, e deitava fora um ``HTTP://`` sem avisar;
    - é preciso um ``hostname``, e não só um ``netloc``: em ``https://:80`` o
      ``netloc`` é ``":80"``, mas não há máquina nenhuma;
    - o ``urlparse`` não recusa espaços (``http://exa mple.com``), por isso
      verificam-se à parte;
    - um URL mal formado (ex.: ``http://[::1``, um IPv6 sem o ``]``) faz o
      ``urlparse`` lançar ``ValueError``: conta como inválido, e não como um erro 500.
    """
    if any(char.isspace() for char in url):
        return None
    try:
        parts = urlparse(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return parts.geturl()


# Maior número de página aceite: o maior int32, o tipo do campo page no googol.proto
MAX_PAGE = 2**31 - 1

# Os templates (views) estão em web/templates/, ao lado deste ficheiro
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates"))


@router.get("/", response_class=HTMLResponse)
def index(request: Request):
    """Página inicial do Googol, com o formulário para indexar um URL."""
    return templates.TemplateResponse(request, "index.html")


@router.post("/index-url", response_class=HTMLResponse)
def index_url(request: Request, url: str = Form("")):
    """Recebe o formulário "Indexar um URL" e envia o URL para o início da fila.

    Mostra de novo a página inicial com o resultado: a confirmação, ou o erro
    (URL inválido, ou a Gateway ou a fila sem responder). Num erro, o URL
    continua na caixa de texto, para o utilizador o poder corrigir.
    """
    url = url.strip()
    # Só aceitamos endereços web. O browser também verifica (input type="url"),
    # mas o servidor nunca confia só no browser: um pedido pode ser feito à mão.
    clean = clean_web_url(url)
    if clean is None:
        return templates.TemplateResponse(request, "index.html", {"error": INVALID_URL, "url": url},
                                          status_code=400)
    url = clean
    try:
        request.app.state.gateway.index_url(url)
    except GatewayUnavailable as e:
        # 503 = serviço indisponível: o pedido era válido, mas o Googol não o conseguiu tratar agora
        return templates.TemplateResponse(request, "index.html", {"error": str(e), "url": url},
                                          status_code=503)
    return templates.TemplateResponse(request, "index.html", {"message": f"URL enviado para indexar: {url}"})


@router.get("/search", response_class=HTMLResponse)
def search(request: Request, q: str = "", page: int = 1):
    """Resultados da pesquisa ``q``, 10 de cada vez, ordenados pelas ligações recebidas.

    O número da página no URL começa em 1 (é o que o utilizador vê); o
    ``SearchRequest`` começa em 0, por isso a rota subtrai 1. Uma página menor
    do que 1 conta como a primeira. Cada página é um pedido novo à Gateway,
    que só conta a primeira para o top 10.
    """
    if not q.strip():
        # Pesquisa vazia: não há nada para mostrar, volta à página inicial
        return RedirectResponse("/", status_code=303)
    # O page do SearchRequest é um int32 no .proto: um número maior (ex.: page=99999999999
    # escrito no URL) fazia o protobuf lançar ValueError. Fica uma página que não existe.
    page = min(max(page, 1), MAX_PAGE)
    # O bloco "Indexar ficheiros do GitHub" da página (ver github_context)
    github = github_context(request)
    try:
        result = request.app.state.gateway.search(q, page - 1)
    except GatewayUnavailable as e:
        return templates.TemplateResponse(request, "results.html", {"q": q, "error": str(e), **github},
                                          status_code=503)
    # A análise por IA usa os resultados da primeira página, guardados aqui (ver web/ai_analysis.py)
    # A página só mostra o bloco da análise (e só carrega o ai.js) quando eles foram guardados
    ai = request.app.state.ai
    ai_analysis = ai.enabled and result.page == 0 and bool(result.results)
    if ai_analysis:
        ai.remember_results(q, result.results)
    return templates.TemplateResponse(request, "results.html",
                                      {"q": q, "search": result, "ai_analysis": ai_analysis, **github})


@router.get("/backlinks", response_class=HTMLResponse)
def backlinks(request: Request, url: str = ""):
    """Lista das páginas que têm uma ligação para ``url``.

    É a opção associada a cada resultado da pesquisa: o link "ver páginas" do
    ``results.html`` traz o URL do resultado neste parâmetro.
    """
    url = url.strip()
    if not url:
        return RedirectResponse("/", status_code=303)
    # Só endereços web, como no indexar: todos os URLs do índice são assim. O template
    # mostra este URL como link, e um "javascript:..." vindo de um link preparado por
    # outra pessoa seria executado no browser de quem clicasse (o escape do Jinja2 não
    # impede isso, porque não há HTML para escapar).
    clean = clean_web_url(url)
    if clean is None:
        return templates.TemplateResponse(request, "backlinks.html", {"url": url, "error": INVALID_URL},
                                          status_code=400)
    url = clean
    try:
        links = request.app.state.gateway.backlinks(url)
    except GatewayUnavailable as e:
        return templates.TemplateResponse(request, "backlinks.html", {"url": url, "error": str(e)},
                                          status_code=503)
    return templates.TemplateResponse(request, "backlinks.html", {"url": url, "backlinks": links})


# ----------------------------------------------------------------------------
# Ligação ao GitHub por OAuth 2.0 (fluxo authorization code)
#
# 1. /github/login guarda um state na sessão e manda o browser para o GitHub;
# 2. o utilizador autoriza no GitHub, que manda o browser para /github/callback
#    com um code e o mesmo state;
# 3. o callback confere o state e troca o code por um token, que fica no
#    servidor (web/github_auth.py), e volta à pesquisa onde o utilizador estava.
#
# O redirect_uri é o endereço do callback tal como o browser chega a este
# servidor (url_for): apanha sozinho o http/https e o IP da máquina. Tem de ser
# igual ao "Authorization callback URL" registado na OAuth App do GitHub.
# ----------------------------------------------------------------------------

GITHUB_DISABLED = ("A indexação de ficheiros do GitHub não está configurada neste servidor "
                   "(faltam GITHUB_CLIENT_ID e GITHUB_CLIENT_SECRET no secrets.env).")
# Chave da sessão com a pesquisa para onde voltar depois do login
GITHUB_RETURN_KEY = "github_return_q"
# Chave da sessão com o resultado do último "Indexar ficheiros do GitHub", mostrado uma vez
GITHUB_RESULT_KEY = "github_result"


def github_context(request):
    """Variáveis do bloco do GitHub no ``results.html``.

    - ``github_enabled``: há OAuth App configurada (senão o bloco não aparece);
    - ``github_connected``: este browser já autorizou o acesso ao GitHub;
    - ``github_result``: o resultado do último pedido de indexação, se houver.
      Sai da sessão aqui, por isso só aparece uma vez (recarregar a página
      não o mostra outra vez).
    """
    github = request.app.state.github
    return {"github_enabled": github.enabled,
            "github_connected": github.token(request.session) is not None,
            "github_result": request.session.pop(GITHUB_RESULT_KEY, None)}


def error_page(request, status, message):
    """A página de erro do Googol com o código HTTP ``status`` e a explicação ``message``."""
    return templates.TemplateResponse(request, "error.html", {"status": status, "message": message},
                                      status_code=status)


@router.get("/github/login")
def github_login(request: Request, q: str = ""):
    """Começa o login no GitHub: guarda a pesquisa ``q`` e redireciona para a página de autorização."""
    github = request.app.state.github
    if not github.enabled:
        return error_page(request, 503, GITHUB_DISABLED)
    request.session[GITHUB_RETURN_KEY] = q.strip()
    redirect_uri = str(request.url_for("github_callback"))
    # 303: o browser segue o redirect com um GET
    return RedirectResponse(github.login_url(request.session, redirect_uri), status_code=303)


@router.get("/github/callback")
def github_callback(request: Request, code: str = "", state: str = "", iss: str | None = None,
                    error: str = ""):
    """O GitHub devolve o browser para aqui depois de o utilizador autorizar (ou recusar).

    - ``error`` (ex.: ``access_denied``): o utilizador recusou, ou o GitHub não
      concluiu a autorização. Mostra o motivo; não há token;
    - ``state`` ou ``iss`` errados: o callback não pertence a um login começado
      neste browser (400). É a proteção contra CSRF;
    - a troca do ``code`` falhou (GitHub sem responder, ``code`` expirado): 502;
    - tudo certo: o token fica guardado no servidor e o browser volta à pesquisa.
    """
    github = request.app.state.github
    if not github.enabled:
        return error_page(request, 503, GITHUB_DISABLED)
    if error:
        github.cancel_login(request.session)
        if error == "access_denied":
            return error_page(request, 400, "O acesso ao GitHub não foi autorizado.")
        return error_page(request, 400, f"O GitHub não concluiu a autorização ({error}).")
    if not code:
        return error_page(request, 400, "Falta o código de autorização do GitHub.")
    try:
        github.finish_login(request.session, code, state, iss, str(request.url_for("github_callback")))
    except InvalidCallback as e:
        return error_page(request, 400, str(e))
    except GitHubError as e:
        # 502 = o servidor Web funcionou, mas o serviço de que depende (o GitHub) falhou
        return error_page(request, 502, str(e))
    q = request.session.pop(GITHUB_RETURN_KEY, "")
    return RedirectResponse(f"/search?{urlencode({'q': q})}" if q else "/", status_code=303)


@router.post("/github/index")
def github_index(request: Request, q: str = Form("")):
    """Indexa os 5 ficheiros do GitHub que contêm os termos da pesquisa ``q``.

    É o botão do ``results.html``. Pesquisa no GitHub (``/search/code``) e envia
    os URLs encontrados para o início da fila, pela Gateway, como um URL
    escrito pelo utilizador.

    - Sem token (o browser ainda não autorizou o acesso, ou o servidor
      reiniciou): vai primeiro ao login no GitHub, que volta a esta pesquisa;
    - token recusado pelo GitHub (expirado ou revogado): esquece-o e volta ao login;
    - noutros casos, guarda o resultado (ou o erro) na sessão e volta à página
      de resultados, que o mostra (Post/Redirect/Get: recarregar a página não
      volta a enviar o formulário nem gasta outra pesquisa no GitHub).
    """
    q = q.strip()
    if not q:
        return RedirectResponse("/", status_code=303)
    github = request.app.state.github
    if not github.enabled:
        return error_page(request, 503, GITHUB_DISABLED)
    results_page = f"/search?{urlencode({'q': q})}"
    login_page = f"/github/login?{urlencode({'q': q})}"
    token = github.token(request.session)
    if token is None:
        return RedirectResponse(login_page, status_code=303)
    try:
        urls = github_api.search_code(q.split(), token, github.timeout)
    except GitHubAuthError:
        github.forget(request.session)
        return RedirectResponse(login_page, status_code=303)
    except GitHubError as e:
        request.session[GITHUB_RESULT_KEY] = {"error": str(e), "urls": []}
        return RedirectResponse(results_page, status_code=303)
    request.session[GITHUB_RESULT_KEY] = send_to_index(request.app.state.gateway, urls)
    return RedirectResponse(results_page, status_code=303)


class AnalysisRequest(BaseModel):
    """Corpo JSON do ``POST /ai/analysis``: os termos da pesquisa a analisar."""

    q: str = ""


@router.post("/ai/analysis")
def ai_analysis(request: Request, body: AnalysisRequest):
    """Análise por IA dos resultados da pesquisa ``q``, em JSON: ``{"text": ...}`` ou ``{"error": ...}``.

    É pedida pelo JavaScript da página de resultados (``static/ai.js``) depois
    de a página abrir: o serviço de IA demora segundos, e a página não fica à
    espera dele. Só analisa pesquisas cuja primeira página este servidor
    mostrou (os resultados ficam guardados pela rota ``/search``).

    O pedido é um POST com corpo JSON: o browser não deixa outro site enviá-lo
    sem autorização do nosso servidor (CORS), por isso outro site não pode
    gastar os pedidos diários do serviço de IA através dos browsers de quem o
    visita.

    Códigos: 200 com o texto; 400 sem pesquisa, ou sem resultados guardados
    para ela; 502 se o serviço de IA falhar; 503 se a análise estiver desligada.
    """
    ai = request.app.state.ai
    if not ai.enabled:
        return JSONResponse({"error": "A análise por IA não está configurada neste servidor."},
                            status_code=503)
    q = body.q.strip()
    if not q:
        return JSONResponse({"error": "Falta a pesquisa a analisar."}, status_code=400)
    try:
        text = ai.analysis(q)
    except LookupError:
        return JSONResponse({"error": "Não há resultados desta pesquisa para analisar."},
                            status_code=400)
    except AIError as e:
        # 502: o servidor Web funcionou, mas o serviço de que depende (a IA) falhou
        print(f"Análise por IA falhou para '{q}': {e}")
        return JSONResponse({"error": f"Não foi possível gerar a análise: {e}."}, status_code=502)
    return {"text": text}


def send_to_index(gateway, urls):
    """Envia os ``urls`` do GitHub para a fila pela Gateway e descreve o resultado para a página.

    O ``IndexUrl`` põe cada URL à frente de todos, por isso são enviados do
    último para o primeiro: no fim, a fila fica pela ordem de relevância do
    GitHub. Se a Gateway deixar de responder a meio, os restantes já não são
    tentados (cada um esperava as tentativas todas), e a mensagem diz quantos
    entraram. Repetir o pedido não faz mal: um URL que já está na fila passa
    só outra vez para o início.

    Cada URL passa pelo ``clean_web_url``, como o que o utilizador escreve: a
    página mostra-os como links, e só endereços ``http``/``https`` são seguros.

    :return: ``dict`` com ``message`` ou ``error`` e a lista ``urls`` enviada.
    """
    urls = [clean for clean in map(clean_web_url, urls) if clean]
    if not urls:
        return {"message": "O GitHub não encontrou ficheiros com estes termos.", "urls": []}
    sent = []
    for url in reversed(urls):
        try:
            gateway.index_url(url)
        except GatewayUnavailable as e:
            return {"error": f"Só {len(sent)} de {len(urls)} ficheiro(s) do GitHub foram enviados "
                             f"para indexar. {e}",
                    "urls": sent[::-1]}
        sent.append(url)
    return {"message": f"{len(urls)} ficheiro(s) do GitHub enviados para indexar. "
                       "Aparecem nas pesquisas depois de os downloaders os processarem.",
            "urls": urls}



@router.websocket("/ws/stats")
async def stats_websocket(websocket: WebSocket):
    """Estatísticas em tempo real: o browser liga-se e recebe uma mensagem JSON a cada mudança.

    Como o ``/my-websocket`` da ficha 6. O ``StatsHub`` aceita a ligação e
    envia logo a última mensagem; depois, a thread do hub envia cada mensagem
    nova a todos os browsers. O browser nunca envia nada: o ``receive_text``
    fica à espera só para o servidor saber quando a ligação fecha
    (``WebSocketDisconnect``), e tirar o browser da lista.

    Ao contrário das outras rotas, é ``async def``: a API do WebSocket do
    FastAPI é assíncrona, e aqui nada bloqueia (o gRPC está na thread do hub).
    """
    hub = websocket.app.state.stats
    try:
        # Dentro do try: se a ligação cair a meio do connect (ex.: o browser
        # fechou logo), o finally tira o browser da lista na mesma
        await hub.connect(websocket)
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(websocket)

# ----------------------------------------------------------------------------
# Páginas de erro
#
# Sem isto, o FastAPI responde aos erros com JSON (ex.: {"detail": "Not Found"}).
# Os handlers são controllers como as rotas: recebem o erro e escolhem a view.
# São registados na aplicação, no main.py (app.add_exception_handler).
# ----------------------------------------------------------------------------

# Explicação para o utilizador de cada código HTTP que pode chegar aqui
ERROR_MESSAGES = {
    404: "A página que procura não existe.",
    405: "Este endereço não aceita este tipo de pedido.",
}


def http_error(request: Request, exc: StarletteHTTPException):
    """Página de erro para os erros HTTP: página que não existe (404), método errado (405), ...

    Também apanha os ``HTTPException`` do FastAPI, que são uma subclasse deste.
    """
    message = ERROR_MESSAGES.get(exc.status_code, "Não foi possível tratar o pedido.")
    return templates.TemplateResponse(request, "error.html",
                                      {"status": exc.status_code, "message": message},
                                      status_code=exc.status_code, headers=exc.headers)


def validation_error(request: Request, exc: RequestValidationError):
    """Página de erro para um parâmetro inválido (422), ex.: ``/search?q=x&page=abc``.

    O FastAPI converte os parâmetros para o tipo da função da rota (``page: int``);
    quando não consegue, lança ``RequestValidationError`` antes de a rota correr.
    """
    return templates.TemplateResponse(
        request, "error.html",
        {"status": 422, "message": "O pedido tem um valor inválido (por exemplo, o número da "
                                   "página tem de ser um número inteiro)."},
        status_code=422)


def unexpected_error(request: Request, exc: Exception):
    """Página de erro para uma exceção que nenhuma rota tratou (500).

    Não devia acontecer: todas as falhas previstas (Gateway em baixo, URL
    inválido, ...) são tratadas nas rotas. Se acontecer, o utilizador vê uma
    página do Googol em vez de um traceback.

    O traceback fica no log do servidor, para se poder corrigir o erro, mas não
    é escrito aqui: depois de enviar esta resposta, o Starlette volta a lançar a
    exceção, e o uvicorn regista-a. Escrevê-la aqui também repetia o traceback.
    """
    return templates.TemplateResponse(
        request, "error.html",
        {"status": 500, "message": "Ocorreu um erro inesperado no servidor Web. Tente outra vez."},
        status_code=500)
