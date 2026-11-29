"""Controllers do servidor Web: as rotas que o browser pede.

Cada rota recebe o pedido HTTP, chama o model (``request.app.state.gateway``,
um ``web.models.Gateway``) e devolve um template (view) com os dados.

As rotas são funções normais (``def``) e não ``async def``: o FastAPI corre-as
numa pool de threads, por isso uma chamada gRPC que demore (ex.: a Gateway à
espera de um barrel) não bloqueia os pedidos dos outros browsers.
"""
import os

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from web.models import GatewayUnavailable

router = APIRouter()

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
    # Como no cliente de consola: só aceitamos endereços web. O browser também
    # verifica (input type="url"), mas o servidor nunca confia só no browser.
    if not (url.startswith("http://") or url.startswith("https://")):
        return templates.TemplateResponse(
            request, "index.html",
            {"error": "O URL tem de começar por http:// ou https://", "url": url},
            status_code=400)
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
    if not (url.startswith("http://") or url.startswith("https://")):
        return templates.TemplateResponse(
            request, "backlinks.html",
            {"url": url, "error": "O URL tem de começar por http:// ou https://"},
            status_code=400)
    try:
        links = request.app.state.gateway.backlinks(url)
    except GatewayUnavailable as e:
        return templates.TemplateResponse(request, "backlinks.html", {"url": url, "error": str(e)},
                                          status_code=503)
    return templates.TemplateResponse(request, "backlinks.html", {"url": url, "backlinks": links})
