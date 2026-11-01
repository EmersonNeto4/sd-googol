# Googol — código do projeto

Estrutura (ver [../docs/WORKFLOW.md](../docs/WORKFLOW.md)). Os ficheiros marcados com *por fazer* ainda não existem.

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
└── client.py             # por fazer: UI de linha de comandos
```

Todos os componentes correm a partir desta pasta, por exemplo `python barrel.py config/barrel1.env`.
