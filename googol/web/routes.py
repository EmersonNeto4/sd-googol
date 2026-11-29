"""Controllers do servidor Web: as rotas que o browser pede.

Cada rota recebe o pedido HTTP, chama o model (``request.app.state.gateway``,
um ``web.models.Gateway``) e devolve um template (view) com os dados.

As rotas são funções normais (``def``) e não ``async def``: o FastAPI corre-as
numa pool de threads, por isso uma chamada gRPC que demore (ex.: a Gateway à
espera de um barrel) não bloqueia os pedidos dos outros browsers.
"""
import os

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from web.models import GatewayUnavailable

router = APIRouter()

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
