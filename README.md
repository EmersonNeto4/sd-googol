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
│   ├── relatorio.md       # Rascunho do relatório: notas para redigir o relatório final
│   ├── defesa.md          # Registo das decisões técnicas e preparação da defesa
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

Googol (gera `googol/googol_pb2.py` e `googol/googol_pb2_grpc.py`), a partir da raiz do repositório:

```bash
cd googol/protos
python -m grpc_tools.protoc -I. --python_out=.. --grpc_python_out=.. googol.proto
```

Ficha 3, a partir da raiz do repositório:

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

### Configuração

Toda a configuração está em `googol/config/`, em ficheiros `.env` (uma `CHAVE=valor` por linha) lidos com o [`python-dotenv`](https://pypi.org/project/python-dotenv/), o equivalente em Python aos `.properties`. Mudar endereços ou portas não obriga a mexer no código.

| Ficheiro | Para quê |
|---|---|
| `googol.env` | Partilhado, igual em todas as máquinas: endereço e porta da Gateway e da Queue, timeouts, URL inicial |
| `barrel1.env`, `barrel2.env` | Um por barrel: id, porta, IP da máquina e ficheiro de dados próprio |

Para correr em **várias máquinas**, mudar `GATEWAY_HOST` e `QUEUE_HOST` em `googol.env` para o IP da máquina onde cada um corre. Em cada `barrelN.env`, `BARREL_HOST` é o IP da máquina desse barrel. Os servidores fazem sempre bind a `0.0.0.0`.

Qualquer valor pode ser substituído só para uma execução, com uma variável de ambiente com o mesmo nome:

```bash
# Linux / macOS
GATEWAY_HOST=192.168.1.10 python barrel.py config/barrel1.env
# Windows (PowerShell)
$env:GATEWAY_HOST="192.168.1.10"; python barrel.py config/barrel1.env
```

### Arranque

Todos os comandos correm a partir de `googol/`, cada um num terminal (ou noutra máquina).

1. **Queue:** `python queue_server.py`. Começa com o URL de `QUEUE_SEED`. O estado é só em memória: reiniciar a Queue começa uma fila limpa.
2. **Gateway:** `python gateway.py`.
3. **Barrels:** um por terminal ou máquina, cada um com o seu ficheiro de configuração:

   ```bash
   python barrel.py config/barrel1.env
   python barrel.py config/barrel2.env
   ```

   Um barrel que arranca carrega o seu ficheiro e, antes de responder a pesquisas, copia de um barrel pronto as páginas que lhe faltam. Isto também acontece com um barrel novo ou que volta depois de uma falha, por isso a ordem entre barrels não importa. Depois, de 5 em 5 s, compara-se outra vez com outro barrel e copia o que lhe faltar. As chaves `BARREL_*_TIMEOUT` do `googol.env` definem quanto tempo espera por cada pedido da recuperação.

4. **Downloaders:** um ou mais, cada um num terminal ou máquina. Para ter vários, corre-se o mesmo comando várias vezes:

   ```bash
   python downloader.py
   ```

   Cada downloader trata um URL de cada vez e envia cada página para todos os barrels registados na Gateway. Se a Queue ou a Gateway ainda não estiverem a correr, ou se não houver barrels, o downloader espera e volta a tentar sozinho, por isso a ordem de arranque não o afeta. Termina com Ctrl+C. As chaves `DOWNLOADER_*` do `googol.env` definem os timeouts, as repetições do envio aos barrels e a espera com a fila vazia.
5. **Cliente:** `python client.py`. Pode haver vários, em qualquer máquina: só precisam de `GATEWAY_HOST` e `GATEWAY_PORT` no `googol.env`. O menu tem 4 opções: indexar um URL, pesquisar (10 resultados por página: `s` seguinte, `a` anterior, o número de um resultado mostra as páginas que apontam para ele), estatísticas em tempo real (Enter para voltar) e sair. Se a Gateway não responder, o cliente tenta outra vez durante cerca de 20 s. As chaves `CLIENT_*` do `googol.env` definem o timeout, as tentativas e a espera entre elas.

Para começar com o estado limpo, apagar a pasta `googol/data/`, que tem as páginas dos barrels e as estatísticas da Gateway.

### Testes

A partir da raiz do repositório, com o ambiente ativo e o código gRPC gerado:

```bash
python -m pytest tests
```

Os testes não precisam de nenhum componente a correr. Mais detalhes em [tests/README.md](tests/README.md).

## Documentação

- [Relatório](docs/relatorio.md)
- [Regras do projeto](CLAUDE.md) (também lidas automaticamente pelo Claude Code)
- [Plano de trabalho e regras de git](docs/WORKFLOW.md)
- [Notas das aulas](docs/mini_guide.md)
- [Enunciado da Meta 1](docs/enunciado_meta1.pdf)
- [Checklist de avaliação da Meta 1](docs/checklist_meta1.pdf)
