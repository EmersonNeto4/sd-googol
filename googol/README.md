# Googol — código do projeto

Estrutura do código. A instalação e o arranque estão no [README principal](../README.md).

```text
googol/
├── protos/googol.proto   # contrato gRPC partilhado (Gateway, Barrel, UrlQueue)
├── config/               # configuração em ficheiros .env (python-dotenv)
│   ├── googol.env        #   partilhada: Gateway, Queue, timeouts
│   └── barrelN.env       #   uma por barrel: id, porta, IP, ficheiro de dados
├── config.py             # leitura da configuração, usada por todos os componentes
├── parsing.py            # partilhado: normalizar URLs, palavras sem stopwords, título/citação/links
├── stopwords/            # listas do stopwords-iso (português e inglês), com fonte e licença
├── queue_server.py       # fila de URLs (por processar + em processamento com timer)
├── downloader.py         # download, parsing, multicast fiável para todos os barrels
├── barrel.py             # índice invertido, páginas, backlinks, persistência, recuperação a partir de outro barrel
├── gateway.py            # entrada dos clientes, registo dos barrels, failover, estatísticas
├── client.py             # interface de linha de comandos, fala só com a Gateway
└── web/                  # servidor Web (Meta 2), FastAPI com arquitetura MVC; é mais um cliente da Gateway
    ├── main.py           #   create_app(cfg): sessões, ligação à Gateway, rotas; o arranque lê a configuração e corre o uvicorn em 0.0.0.0
    ├── models.py         #   MODEL: acesso à Gateway por gRPC, com retry, e os dados das páginas
    ├── routes.py         #   CONTROLLERS: as rotas que o browser pede e o WebSocket /ws/stats
    ├── stats.py          #   estatísticas em tempo real: uma subscrição à Gateway reenviada por WebSocket
    ├── templates/        #   VIEWS: o HTML, em templates Jinja2 (base.html é o esqueleto comum)
    ├── static/           #   style.css, stats.js (o painel das estatísticas) e ai.js (pede a análise por IA)
    ├── github_auth.py    #   MODEL: a OAuth App do GitHub e os tokens de quem autorizou (guardados no servidor)
    ├── github_api.py     #   integração REST com o GitHub: OAuth 2.0 e pesquisa de código
    ├── ai_analysis.py    #   MODEL: o serviço de IA configurado e as caches dos resultados e das análises
    └── ai_api.py         #   integração REST com a IA: chat completions do OpenRouter
```

Todos os componentes correm a partir desta pasta, por exemplo `python barrel.py config/barrel1.env`. O servidor Web corre com `python -m web.main`.
