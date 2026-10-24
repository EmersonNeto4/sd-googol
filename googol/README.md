# Googol — código do projeto

Estrutura prevista (ver [../docs/WORKFLOW.md](../docs/WORKFLOW.md)):

```text
googol/
├── protos/googol.proto   # contrato gRPC partilhado: definir em conjunto ANTES de programar
├── queue_server.py       # fila de URLs (por processar + em processamento com timer)
├── downloader.py         # crawler: download, parsing, envio para todos os barrels
├── barrel.py             # índice invertido, páginas, backlinks, persistência
├── gateway.py            # ponto de entrada dos clientes, failover entre barrels, estatísticas
└── client.py             # UI de linha de comandos
```
