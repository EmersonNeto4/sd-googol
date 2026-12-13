# Ficha 3 — Distributed Web Indexing with RPC

Código base do PL3 (versão Python/gRPC), copiado de `PL/tutorial3-RMI-or-GRPC/python`.
O professor indicou que este código pode ser reutilizado no projeto, desde que a ficha esteja resolvida e percebida.

Enunciado: [docs/ficha3_enunciado.pdf](../../docs/ficha3_enunciado.pdf)

## Executar

A partir de `aulas/ficha3-grpc/search/`, depois de gerar o código gRPC (ver o [README principal](../../README.md)), cada um num terminal:

```bash
python indexServer.py   # servidor na porta 8183
python robot.py         # um ou mais robots
python client.py        # URL (http...) para indexar, qualquer outra coisa para pesquisar
```

## Estado (resumo do enunciado)

**Parte 1: RPC**
- [x] Gerar o código gRPC a partir de `search/protos/index.proto`
- [x] `takeNext()` retira e devolve o primeiro URL da fila
- [x] `addToIndex(word, url)` e `searchWord(word)` no servidor
- [x] `robot.py`: tokenizar o texto, chamar `addToIndex` por palavra e `putNew` por cada link, em ciclo

**Parte 2: Estruturas de dados**
- [x] Fila de URLs como `queue.Queue` e índice como `dict[str, set[str]]`
- [x] Thread-safety com um `threading.Lock` no índice e nas estatísticas

**Parte 3: UI, estatísticas e tolerância a falhas**
- [x] Interação com o utilizador, feita diretamente num `client.py` separado (passos 8 e 9)
- [x] Estatísticas a cada 10 `takeNext()`: tempo médio por página e memória
- [ ] *(Opcional)* callback/stream de estatísticas dos robots, persistência, redistribuição de trabalho

As decisões e as respostas às perguntas da ficha estão em [docs/defesa.md](../../docs/defesa.md).
