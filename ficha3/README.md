# Ficha 3 — Distributed Web Indexing with RPC

Código base do PL3 (versão Python/gRPC), copiado de `PL/tutorial3-RMI-or-GRPC/python`.
O professor indicou que este código pode ser reutilizado no projeto, desde que a ficha esteja resolvida e percebida.

Enunciado: [../docs/ficha3_enunciado.pdf](../docs/ficha3_enunciado.pdf)

## O que falta fazer (resumo do enunciado)

**Parte 1: RPC**
- [ ] Gerar o código gRPC a partir de `search/protos/index.proto`
- [ ] `takeNext()` retira e devolve o primeiro URL da fila (hoje devolve sempre `urlsToIndex[0]` sem o remover)
- [ ] `addToIndex(word, url)` e `searchWord(word)` no servidor (ainda não existem em `indexServer.py`)
- [ ] `robot.py`: tokenizar o texto, chamar `addToIndex` por palavra e `putNew` por cada link (`select("a[href]")`), em ciclo

**Parte 2: Estruturas de dados**
- [ ] Fila de URLs como `Queue`/`deque` e índice como `dict[str, set[str]]`
- [ ] Testar com vários robots e garantir thread-safety (locks)

**Parte 3: UI, estatísticas e tolerância a falhas**
- [ ] Ciclo interativo no servidor (`http...` → indexar, resto → pesquisar)
- [ ] Separar para um `client.py`
- [ ] Estatísticas a cada 10 `takeNext()`: tempo e memória
- [ ] *(Opcional)* callback/stream de estatísticas dos robots, persistência, redistribuição de trabalho

## Nota

O `indexServer_with_stats.py` original tem erros: usa `request.item`, `index_pb2.PutResponse`, `self.timestamp` e `self.indexItems`, que não existem. Serve só como referência para as estatísticas.
