"""Controllers do servidor Web: as rotas que o browser pede.

Cada rota recebe o pedido HTTP, chama o model (``request.app.state.gateway``,
um ``web.models.Gateway``) e devolve um template (view) com os dados.

As rotas são funções normais (``def``) e não ``async def``: o FastAPI corre-as
numa pool de threads, por isso uma chamada gRPC que demore (ex.: a Gateway à
espera de um barrel) não bloqueia os pedidos dos outros browsers.
"""
import os
from urllib.parse import urlparse

from fastapi import APIRouter, Form, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from web.models import GatewayUnavailable

router = APIRouter()

# Mensagem para um URL que não é um endereço web
INVALID_URL = ("O URL tem de começar por http:// ou https:// e ter o nome de uma máquina, "
               "sem espaços (ex.: https://www.uc.pt/)")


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
    try:
        result = request.app.state.gateway.search(q, page - 1)
    except GatewayUnavailable as e:
        return templates.TemplateResponse(request, "results.html", {"q": q, "error": str(e)},
                                          status_code=503)
    return templates.TemplateResponse(request, "results.html", {"q": q, "search": result})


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
