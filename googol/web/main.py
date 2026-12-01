"""Servidor Web do Googol: cria a aplicação FastAPI e arranca-a com o uvicorn.

Organização MVC do servidor Web (pasta ``web/``):

- **models** (``models.py``): o acesso à Gateway por gRPC e os dados das páginas;
- **views** (``templates/``): o HTML, em templates Jinja2, separado do Python;
- **controllers** (``routes.py``): as rotas, que recebem o pedido do browser,
  chamam o model e escolhem a view.

Este módulo só junta as peças, na ``create_app(cfg)``: cria a ligação à
Gateway (uma para todo o servidor, em ``app.state``), ativa as sessões e
regista as rotas e os ficheiros estáticos (CSS e JavaScript). A configuração
só é lida no arranque (``python -m web.main``): importar este módulo não lê
nada, por isso os testes criam a app com a sua própria configuração.

O servidor usa HTTP, ou HTTPS se ``WEB_SSL_CERTFILE`` e ``WEB_SSL_KEYFILE``
estiverem preenchidas no ``secrets.env`` (ver ``ssl_options``).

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
from web.ai_analysis import AIAnalyst, parse_models, parse_reasoning
from web.github_auth import GitHubAuth
from web.models import Gateway
from web.stats import StatsHub

# Pasta deste ficheiro: os caminhos não dependem da pasta onde o servidor é arrancado
WEB_DIR = os.path.dirname(os.path.abspath(__file__))
# Pasta googol/: os caminhos relativos da configuração contam a partir daqui
GOOGOL_DIR = os.path.dirname(WEB_DIR)


def ssl_options(cfg):
    """Opções de HTTPS para o ``uvicorn.run``, a partir da configuração.

    O HTTPS é o HTTP dentro de uma ligação TLS: o tráfego vai cifrado e o
    servidor prova quem é com um certificado. O uvicorn trata do TLS; só
    precisa dos ficheiros do certificado e da chave privada.

    - ``WEB_SSL_CERTFILE`` e ``WEB_SSL_KEYFILE`` vazias: devolve ``{}`` (HTTP);
    - as duas preenchidas, com ficheiros que existem: devolve as opções do uvicorn;
    - só uma preenchida, ou um ficheiro que não existe: termina com uma mensagem
      clara, em vez de um erro do uvicorn difícil de perceber.

    As chaves ficam no ``secrets.env``, que é de cada máquina e não vai para o
    Git: o certificado também é de cada máquina. Um caminho relativo conta a
    partir da pasta ``googol/``, e não da pasta de onde se arranca (o pytest,
    por exemplo, corre a partir da raiz do projeto).
    """
    certfile = config.optional(cfg, "WEB_SSL_CERTFILE")
    keyfile = config.optional(cfg, "WEB_SSL_KEYFILE")
    if certfile is None and keyfile is None:
        return {}
    if certfile is None or keyfile is None:
        sys.exit("Erro: para HTTPS, preencher WEB_SSL_CERTFILE e WEB_SSL_KEYFILE "
                 "(ou deixar as duas vazias, para HTTP)")
    # os.path.join com um caminho absoluto devolve-o tal como está
    certfile = os.path.join(GOOGOL_DIR, certfile)
    keyfile = os.path.join(GOOGOL_DIR, keyfile)
    for key, path in (("WEB_SSL_CERTFILE", certfile), ("WEB_SSL_KEYFILE", keyfile)):
        if not os.path.isfile(path):
            sys.exit(f"Erro: {key} aponta para '{path}', que não existe")
    return {"ssl_certfile": certfile, "ssl_keyfile": keyfile}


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


def create_app(cfg):
    """Cria a aplicação FastAPI a partir de uma configuração já lida (um dict).

    No arranque, a configuração vem do ``config.load_config()`` (``googol.env``,
    ``secrets.env`` e variáveis de ambiente); nos testes, de um dict próprio.
    Um valor inválido termina com uma mensagem clara, como nos outros
    componentes.
    """
    try:
        rpc_timeout = float(config.get(cfg, "WEB_RPC_TIMEOUT"))
        retries = int(config.get(cfg, "WEB_RETRIES"))
        retry_wait = float(config.get(cfg, "WEB_RETRY_WAIT"))
        reconnect_backoff = config.reconnect_backoff(cfg)
        github_timeout = float(config.get(cfg, "GITHUB_HTTP_TIMEOUT"))
        ai_timeout = float(config.get(cfg, "AI_HTTP_TIMEOUT"))
        ai_reasoning = parse_reasoning(config.get(cfg, "AI_REASONING"))
        ai_models = parse_models(config.get(cfg, "AI_MODEL"))
    except ValueError as e:
        sys.exit(f"Erro: valor inválido na configuração do servidor Web: {e}")

    app = FastAPI(title="Googol", lifespan=lifespan)
    # Guardadas para o arranque as dar ao uvicorn ({} = HTTP)
    app.state.ssl_options = ssl_options(cfg)

    # O cookie da sessão é assinado com este segredo, para o browser não o poder alterar.
    # Sem segredo configurado, gera-se um aleatório: tudo funciona, mas as sessões
    # perdem-se quando o servidor reinicia (ver secrets.env.example).
    session_secret = config.optional(cfg, "WEB_SESSION_SECRET")
    if session_secret is None:
        print("Aviso: sem WEB_SESSION_SECRET no secrets.env, as sessões perdem-se ao reiniciar")
        session_secret = secrets.token_urlsafe(32)

    # Sessão por browser (ficha 4): guarda, por exemplo, o state do OAuth do GitHub.
    # Com HTTPS, o cookie leva a marca Secure (https_only): o browser nunca o envia sem cifra.
    app.add_middleware(SessionMiddleware, secret_key=session_secret,
                       https_only=bool(app.state.ssl_options))

    # Âmbito de aplicação (ficha 4): uma só ligação à Gateway, partilhada por todos os pedidos
    app.state.gateway = Gateway(config.address(cfg, "gateway"), rpc_timeout, retries, retry_wait,
                                reconnect_backoff)

    # Uma só subscrição das estatísticas para todos os browsers (ver web/stats.py).
    # Volta a subscrever de WEB_RETRY_WAIT em WEB_RETRY_WAIT segundos se a Gateway cair.
    app.state.stats = StatsHub(app.state.gateway, retry_wait)

    # Ligação ao GitHub por OAuth 2.0 (web/github_auth.py). Sem a OAuth App no
    # secrets.env, a integração fica desligada e o resto do servidor funciona igual.
    app.state.github = GitHubAuth(config.optional(cfg, "GITHUB_CLIENT_ID"),
                                  config.optional(cfg, "GITHUB_CLIENT_SECRET"), github_timeout)
    if not app.state.github.enabled:
        print("Aviso: sem GITHUB_CLIENT_ID e GITHUB_CLIENT_SECRET no secrets.env, "
              "a indexação de ficheiros do GitHub fica desligada")

    # Análise por IA dos resultados (web/ai_analysis.py). Sem a chave no secrets.env,
    # a análise fica desligada e os resultados aparecem igual.
    app.state.ai = AIAnalyst(config.get(cfg, "AI_API_URL"), config.optional(cfg, "OPENROUTER_API_KEY"),
                             ai_models, ai_timeout, ai_reasoning)
    if not app.state.ai.enabled:
        print("Aviso: sem OPENROUTER_API_KEY no secrets.env, a análise por IA fica desligada")

    # Rotas (controllers) e ficheiros estáticos (o CSS e o JavaScript do painel)
    app.include_router(routes.router)
    app.mount("/static", StaticFiles(directory=os.path.join(WEB_DIR, "static")), name="static")

    # Páginas de erro do Googol em vez das respostas em JSON do FastAPI (handlers no routes.py)
    app.add_exception_handler(StarletteHTTPException, routes.http_error)
    app.add_exception_handler(RequestValidationError, routes.validation_error)
    app.add_exception_handler(Exception, routes.unexpected_error)
    return app


if __name__ == "__main__":
    cfg = config.load_config()
    try:
        port = int(config.get(cfg, "WEB_PORT"))
    except ValueError as e:
        sys.exit(f"Erro: valor inválido na configuração do servidor Web: {e}")
    app = create_app(cfg)
    protocol = "https" if app.state.ssl_options else "http"
    print(f"Servidor Web a escutar na porta {port} ({protocol})")
    # Bind a 0.0.0.0: aceita ligações de outras máquinas (o browser da defesa, um telemóvel).
    # Com as opções de HTTPS, o uvicorn fala HTTPS (e os WebSockets passam a wss://).
    uvicorn.run(app, host="0.0.0.0", port=port, **app.state.ssl_options)
