# Googol — Motor de pesquisa distribuído

Projeto de Sistemas Distribuídos 2026/27 (LIACD, Universidade de Coimbra), Meta 1.
Implementação em **Python + gRPC**.

**Grupo:** Emerson Neto · Gonçalo Bento

## Estrutura

```text
.
├── ficha3/            # Ficha 3 (PL3) resolvida, base do projeto
│   └── search/
│       ├── protos/    # index.proto + script para gerar o código gRPC
│       ├── indexServer.py
│       └── robot.py
├── googol/            # Código do projeto (Gateway, Barrels, Downloaders, Queue, Cliente)
├── docs/
│   ├── WORKFLOW.md        # Divisão de tarefas, plano até à entrega e regras de git
│   ├── mini_guide.md      # Notas das aulas sobre a arquitetura
│   ├── enunciado_meta1.pdf
│   ├── checklist_meta1.pdf   # Grelha de avaliação (cotações e pontos obrigatórios)
│   ├── ficha3_enunciado.pdf
│   └── img/               # Fotos dos quadros
└── requirements.txt
```

## Instalação

Requer Python 3.10+.

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
```

### Gerar o código gRPC

Os ficheiros `*_pb2.py` e `*_pb2_grpc.py` não estão no repositório. Têm de ser gerados sempre que o `.proto` muda:

```bash
cd ficha3/search/protos
python -m grpc_tools.protoc -I. --python_out=.. --grpc_python_out=.. index.proto
```

## Executar a Ficha 3

Em terminais separados, a partir de `ficha3/search/`:

```bash
python indexServer.py   # servidor na porta 8183
python robot.py         # um ou mais robots
```

## Executar o Googol

*A preencher à medida que os componentes ficam prontos (ordem de arranque, portas, argumentos).*

## Documentação

- [Regras do projeto](CLAUDE.md) (também lidas automaticamente pelo Claude Code)
- [Plano de trabalho e regras de git](docs/WORKFLOW.md)
- [Notas das aulas](docs/mini_guide.md)
- [Enunciado da Meta 1](docs/enunciado_meta1.pdf)
- [Checklist de avaliação da Meta 1](docs/checklist_meta1.pdf)
