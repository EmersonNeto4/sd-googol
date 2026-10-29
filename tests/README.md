# Testes

Um ficheiro por componente do Googol (`test_queue.py`, ...), com [pytest](https://docs.pytest.org/).

## Correr

A partir da raiz do repositório, com o ambiente ativo e o código gRPC gerado (ver o [README principal](../README.md)):

```bash
python -m pytest tests          # todos
python -m pytest tests -v       # com o nome de cada teste
python -m pytest tests/test_queue.py
```

Os testes não precisam de nenhum componente a correr: usam as classes diretamente ou arrancam o seu próprio servidor gRPC numa porta livre.
