"""Servidor Web do Googol: cria a aplicação FastAPI e arranca-a com o uvicorn.

Organização MVC do servidor Web (pasta ``web/``):

- **models** (``models.py``): o acesso à Gateway por gRPC e os dados das páginas;
- **views** (``templates/``): o HTML, em templates Jinja2, separado do Python;
- **controllers** (``routes.py``): as rotas, que recebem o pedido do browser,
  chamam o model e escolhem a view.

Este módulo só junta as peças: lê a configuração, cria a ligação à Gateway
(uma para todo o servidor, em ``app.state``), ativa as sessões e regista as
rotas e os ficheiros estáticos (CSS e JavaScript).

O servidor usa HTTP, ou HTTPS se ``WEB_SSL_CERTFILE`` e ``WEB_SSL_KEYFILE``
estiverem preenchidas (ver ``ssl_options``).

Arranque, a partir de ``googol/``::

    python -m web.main

O ``-m`` corre o módulo como parte do pacote ``web``; a pasta atual
(``googol/``) entra no caminho do Python, por isso ``import config`` funciona
como nos outros componentes.
"""
import asyncio
import os
import secrets
import sys
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

import config
from web import routes
from web.models import Gateway
from web.stats import StatsHub

# Pasta deste ficheiro: os caminhos não dependem da pasta onde o servidor é arrancado
WEB_DIR = os.path.dirname(os.path.abspath(__file__))

cfg = config.load_config()
try:
    PORT = int(config.get(cfg, "WEB_PORT"))
    RPC_TIMEOUT = float(config.get(cfg, "WEB_RPC_TIMEOUT"))
    RETRIES = int(config.get(cfg, "WEB_RETRIES"))
    RETRY_WAIT = float(config.get(cfg, "WEB_RETRY_WAIT"))
    RECONNECT_BACKOFF = float(config.get(cfg, "WEB_RECONNECT_BACKOFF"))
except ValueError as e:
    sys.exit(f"Erro: valor inválido na configuração do servidor Web: {e}")


def ssl_options(cfg):
    """Opções de HTTPS para o ``uvicorn.run``, a partir da configuração.

    O HTTPS é o HTTP dentro de uma ligação TLS: o tráfego vai cifrado e o
    servidor prova quem é com um certificado. O uvicorn trata do TLS; só
    precisa dos ficheiros do certificado e da chave privada.

    - ``WEB_SSL_CERTFILE`` e ``WEB_SSL_KEYFILE`` vazias: devolve ``{}`` (HTTP);
    - as duas preenchidas, com ficheiros que existem: devolve as opções do uvicorn;
    - só uma preenchida, ou um ficheiro que não existe: termina com uma mensagem
      clara, em vez de um erro do uvicorn difícil de perceber.

    Os caminhos contam a partir da pasta de onde se arranca (``googol/``),
    como o ``BARREL_DATA`` dos barrels.
    """
    certfile = config.optional(cfg, "WEB_SSL_CERTFILE")
    keyfile = config.optional(cfg, "WEB_SSL_KEYFILE")
    if certfile is None and keyfile is None:
        return {}
    if certfile is None or keyfile is None:
        sys.exit("Erro: para HTTPS, preencher WEB_SSL_CERTFILE e WEB_SSL_KEYFILE "
                 "(ou deixar as duas vazias, para HTTP)")
    for key, path in (("WEB_SSL_CERTFILE", certfile), ("WEB_SSL_KEYFILE", keyfile)):
        if not os.path.isfile(path):
            sys.exit(f"Erro: {key} aponta para '{path}', que não existe")
    return {"ssl_certfile": certfile, "ssl_keyfile": keyfile}


SSL_OPTIONS = ssl_options(cfg)

# O cookie da sessão é assinado com este segredo, para o browser não o poder alterar.
# Sem segredo configurado, gera-se um aleatório: tudo funciona, mas as sessões
# perdem-se quando o servidor reinicia (ver secrets.env.example).
session_secret = config.optional(cfg, "WEB_SESSION_SECRET")
if session_secret is None:
    print("Aviso: sem WEB_SESSION_SECRET no secrets.env, as sessões perdem-se ao reiniciar")
    session_secret = secrets.token_urlsafe(32)

@asynccontextmanager
async def lifespan(app):
    """Corre quando o servidor Web arranca (antes do ``yield``) e quando termina (depois).

    Arranca a thread que subscreve as estatísticas da Gateway e, no fim,
    cancela a subscrição, para a Gateway libertar a thread desse stream, e
    fecha a ligação à Gateway (por esta ordem: a thread usa a ligação).
    O lifespan corre dentro do ciclo de eventos do uvicorn: é daqui que o hub
    fica a saber em que ciclo de eventos vivem os WebSockets.
    """
    app.state.stats.start(asyncio.get_running_loop())
    yield
    # O stop() espera pela thread (join): numa thread à parte, para não parar o
    # ciclo de eventos enquanto espera
    await asyncio.to_thread(app.state.stats.stop)
    app.state.gateway.close()


app = FastAPI(title="Googol", lifespan=lifespan)

# Sessão por browser (ficha 4): guarda, por exemplo, o state e o token do OAuth do GitHub.
# Com HTTPS, o cookie leva a marca Secure (https_only): o browser nunca o envia sem cifra.
app.add_middleware(SessionMiddleware, secret_key=session_secret, https_only=bool(SSL_OPTIONS))

# Âmbito de aplicação (ficha 4): uma só ligação à Gateway, partilhada por todos os pedidos
app.state.gateway = Gateway(config.address(cfg, "gateway"), RPC_TIMEOUT, RETRIES, RETRY_WAIT,
                            RECONNECT_BACKOFF)

# Uma só subscrição das estatísticas para todos os browsers (ver web/stats.py).
# Volta a subscrever de WEB_RETRY_WAIT em WEB_RETRY_WAIT segundos se a Gateway cair.
app.state.stats = StatsHub(app.state.gateway, RETRY_WAIT)

# Rotas (controllers) e ficheiros estáticos (o CSS e, mais tarde, o JavaScript do WebSocket)
app.include_router(routes.router)
app.mount("/static", StaticFiles(directory=os.path.join(WEB_DIR, "static")), name="static")

# Páginas de erro do Googol em vez das respostas em JSON do FastAPI (handlers no routes.py)
app.add_exception_handler(StarletteHTTPException, routes.http_error)
app.add_exception_handler(RequestValidationError, routes.validation_error)
app.add_exception_handler(Exception, routes.unexpected_error)


if __name__ == "__main__":
    protocol = "https" if SSL_OPTIONS else "http"
    print(f"Servidor Web a escutar na porta {PORT} ({protocol})")
    # Bind a 0.0.0.0: aceita ligações de outras máquinas (o browser da defesa, um telemóvel).
    # Com SSL_OPTIONS preenchido, o uvicorn fala HTTPS (e os WebSockets passam a wss://).
    uvicorn.run(app, host="0.0.0.0", port=PORT, **SSL_OPTIONS)
