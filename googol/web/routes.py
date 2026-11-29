"""Controllers do servidor Web: as rotas que o browser pede.

Cada rota recebe o pedido HTTP, chama o model (``request.app.state.gateway``,
um ``web.models.Gateway``) e devolve um template (view) com os dados.

As rotas são funções normais (``def``) e não ``async def``: o FastAPI corre-as
numa pool de threads, por isso uma chamada gRPC que demore (ex.: a Gateway à
espera de um barrel) não bloqueia os pedidos dos outros browsers.
"""
import os

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

router = APIRouter()

# Os templates (views) estão em web/templates/, ao lado deste ficheiro
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates"))


@router.get("/", response_class=HTMLResponse)
def index(request: Request):
    """Página inicial do Googol."""
    return templates.TemplateResponse(request, "index.html")
