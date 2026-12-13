# Googol: regras do projeto

Motor de pesquisa distribuído em **Python + gRPC**, com frontend Web em **FastAPI**: Sistemas Distribuídos 2026/27.
Grupo de 2: Emerson Neto · Gonçalo Bento.

- **Meta 1** (motor distribuído em gRPC): entregue a 01/11/2026.
- **Meta 2** (frontend Web, WebSockets, pesquisa de código no GitHub com OAuth 2.0 e análise por IA via REST): entrega a **13/12/2026**. As tarefas estão no milestone *Meta 2* do GitHub.

As regras abaixo são para cumprir sempre, por qualquer elemento do grupo e por qualquer sessão do Claude Code. Se um pedido entrar em conflito com uma delas, para e pergunta antes de avançar.

Contexto completo: [docs/WORKFLOW.md](docs/WORKFLOW.md) (divisão e plano da Meta 1), [docs/mini_guide.md](docs/mini_guide.md) (arquitetura das aulas), [docs/enunciado_meta1.pdf](docs/enunciado_meta1.pdf) e [docs/checklist_meta1.pdf](docs/checklist_meta1.pdf) (grelha de avaliação da Meta 1), [docs/enunciado_meta2.pdf](docs/enunciado_meta2.pdf) e [docs/checklist_meta2.pdf](docs/checklist_meta2.pdf) (grelha de avaliação da Meta 2).

Fichas das aulas práticas em [aulas/](aulas/), com os enunciados em `docs/fichaN_enunciado.pdf`: [ficha3-grpc](aulas/ficha3-grpc/) (base da Meta 1), [ficha4-fastapi](aulas/ficha4-fastapi/) (FastAPI e MVC), [ficha5-rest](aulas/ficha5-rest/) (consumir REST e IA) e [ficha6-websockets](aulas/ficha6-websockets/) (WebSockets). O código da Meta 2 segue o estilo destas fichas.

---

## 1. Git

- **`main`** só tem versões estáveis e só recebe merges vindos de `dev`. O ZIP de entrega sai de `main`.
- **`dev`** é o branch de integração e o branch principal do repositório no GitHub. Todo o trabalho entra primeiro em `dev`.
- **Ninguém faz push direto para `main` nem para `dev`.** Tudo entra por Pull Request, incluindo documentação.
- **Um branch por tarefa, criado a partir de `dev`:** `feat/...`, `fix/...`, `docs/...`.
- **Os PRs vão para `dev`** (`gh pr create --base dev`). Quem revê e faz o merge (*Merge pull request*: o repositório só permite merge commits) é **o outro elemento**, nunca o autor.
- **A descrição do PR leva `Closes #N`** para cada issue que resolve. Como o `dev` é o branch principal, a issue fecha-se sozinha no merge. Uma issue que nenhum PR resolve (ex.: perguntas ao professor) fecha-se à mão, com um comentário que diz como ficou resolvida.
- **Mensagens de commit** no formato `componente: o que mudou`, em português (ex.: `barrel: ordenar resultados por backlinks`).
- **Nunca fazer commit de** `.venv/`, `__pycache__/`, `*_pb2.py`, `*_pb2_grpc.py` nem dos dados dos barrels ou da queue.

### Regras para o Claude
- **Nunca fazer commit, push, merge ou abrir PR sem a aprovação explícita do utilizador.** Antes de um commit, mostra o que vai entrar.
- Pode correr sem perguntar os comandos para manter o repositório atualizado: `fetch`, `pull`, `switch`, `rebase dev` no branch de trabalho e apagar branches locais que já foram integrados.
- Nunca usar `push --force` em `main` ou em `dev`, nem reescrever o histórico desses branches.
- **Uma funcionalidade nova faz-se passo a passo, com o utilizador.** Nunca escrever a funcionalidade inteira de uma vez:
  1. Primeiro mostrar o plano, dividido em passos pequenos (o quê e a mensagem de commit de cada um), sem código, e esperar pela aprovação.
  2. Fazer um passo de cada vez: explicar o que vai ser feito, fazê-lo, mostrar o resultado e as decisões tomadas.
  3. Cada passo concluído tem o seu commit, com a aprovação do utilizador, antes de avançar para o seguinte.

## 2. O contrato gRPC

- **`googol/protos/googol.proto` é o contrato entre os componentes.** Uma alteração ao `.proto` vai num PR próprio, só com essa alteração, e com os dois de acordo.
- Depois de mudar o `.proto`, cada elemento volta a gerar o código gRPC. O código gerado não vai para o repositório.

## 3. Divisão do trabalho

| | Emerson | Gonçalo |
|---|---|---|
| **Meta 1** | Queue · Downloaders · multicast fiável para os Barrels · recuperação dos Barrels | Gateway · componente RPC dos Barrels (pesquisa, backlinks, estatísticas) · Cliente |
| **Meta 2** | GitHub com OAuth 2.0 (indexar 5 ficheiros via `/search/code`) · análise por IA via REST | Servidor Web FastAPI (MVC) · páginas Web · estatísticas por WebSocket |

- Testes, relatório, README e entrega são feitos em conjunto.

- Para alterar um componente do outro elemento é preciso o acordo dele, e o PR é revisto por ele.
- **A defesa é individual:** cada elemento tem de conseguir explicar todo o código, não só a sua parte. Quando o Claude escreve código, explica as decisões e não deixa nada que o utilizador não perceba.

## 4. Arquitetura (não mudar sem acordo do grupo)

- **O cliente fala apenas com a Gateway.**
- **A Gateway não guarda dados do índice.** Escolhe um barrel ativo para cada pesquisa (balanceamento de carga). Se esse barrel falhar, repete o pedido noutro.
- **Os barrels são réplicas idênticas.** Os downloaders enviam a informação para **todos** eles (multicast fiável sobre gRPC).
- **Cada barrel tem a sua própria persistência.** Nunca partilham ficheiros.
- **Um barrel que volte depois de uma avaria recupera o estado** até ficar igual aos outros.
- **Cada URL é processado por um único downloader.**
- **A Queue tem 2 filas:** URLs por processar e URLs em processamento, estes com timer. Um URL com erro ou cujo timer expire volta à fila de URLs por processar. Os URLs pedidos pelo cliente entram **no início** da fila.
- **A pesquisa devolve a interseção (AND) de todos os termos**, ordenada pelo número de ligações recebidas, com **10 resultados por página**. Cada resultado mostra o URL, o título e uma citação.
- **Stopwords:** são removidas com uma lista existente da internet.
- **Estatísticas por subscrição (stream gRPC), nunca por refresh periódico:** top 10 das pesquisas, barrels ativos com o tamanho do índice, e tempo médio de resposta por barrel em décimas de segundo, medido na Gateway.

### Meta 2

- **O servidor Web é mais um cliente da Gateway**, por gRPC. Nunca fala diretamente com os barrels nem com a Queue.
- **O cliente de consola da Meta 1 continua a funcionar** ao mesmo tempo que a Web, com a mesma informação.
- **FastAPI com arquitetura MVC:** models, views (templates) e controllers (rotas) separados.
- **Tempo real no browser só por WebSocket (server push).** Nunca meta-refresh, iframes escondidas nem polling.
- **REST e OAuth 2.0 feitos com pedidos HTTP escritos por nós.** Nada de bibliotecas que escondam os detalhes da integração (ex.: PyGithub, SDK da OpenAI), como pede o enunciado.
- **Credenciais (GitHub, API de IA) nunca vão para o Git.** Ficam num ficheiro de configuração à parte, ignorado pelo Git, com um exemplo sem valores no repositório.

## 5. Pontos obrigatórios (penalizações das checklists)

- **O projeto tem de correr em várias máquinas (-10 na Meta 1, -5 na Meta 2).** Nunca escrever `localhost`, IPs ou portas fixos no código. Os servidores fazem bind a `0.0.0.0`.
- **A configuração fica em ficheiros `.env` lidos no arranque com o `python-dotenv` (-5).** É o equivalente em Python aos `.properties` que a checklist pede, como indicado pelo professor. Todo o acesso passa pelo `googol/config.py`. Mudar endereços ou portas não pode obrigar a mexer no código.
- **Sem crashes nem exceções por tratar (-5).** Tratar sempre `grpc.RpcError`, timeouts e falhas de rede ou de download. O cliente faz retry se a Gateway falhar, e nenhuma operação fica a meio.
- **Código legível e documentado (-5).** Cada módulo, classe e método RPC tem docstring. O relatório pode ser escrito nas próprias docstrings.
- **HTML separado do Python (-5, Meta 2).** O HTML fica nos templates Jinja2 do servidor Web, nunca em strings no código Python.
- **Pontualidade no dia da defesa (-10, Meta 2).** Chegar 15 minutos antes, com 2 máquinas: a máquina 1 corre 1 downloader, 1 barrel, o cliente de consola e a Gateway (e a Queue, que no nosso projeto é um processo à parte); a máquina 2 corre 1 barrel, o servidor Web e o browser.
- **Tem de ser possível apagar os dados de teste** e arrancar com o estado limpo.
- **O código corre em Python 3.10 ou superior.** Cada dependência nova é acrescentada ao `requirements.txt`.
- **O `README.md` tem de chegar para instalar e executar o projeto** sem nenhum de nós presente: ordem de arranque, configuração e comandos. Atualizar o README sempre que um componente muda a forma de arrancar.
- **Relatório com cerca de 1200 palavras no máximo**, com a tabela de testes (descrição + pass/fail). O que tem de incluir depende da meta:
  - **Meta 1:** arquitetura, RPC e failover, replicação e multicast fiável, distribuição de tarefas e testes.
  - **Meta 2:** arquitetura (models, views, controllers, processos, threads e sockets, e a integração do FastAPI com o servidor gRPC), WebSockets e a sua integração com o gRPC, integração REST (com OAuth 2.0), distribuição de tarefas e testes.

## 6. Documentação

- **[docs/relatorio.md](docs/relatorio.md) é o rascunho do relatório, não o texto de entrega.** Vamos anotando lá tudo o que fazemos, para não nos escaparem detalhes quando redigirmos o relatório final. Segue a estrutura da checklist, mas **não se corta nada por causa do limite de palavras**: as cerca de 1200 palavras aplicam-se só ao relatório final, redigido a partir deste ficheiro no fim. Quando um componente fica pronto, a secção dele é atualizada no mesmo PR, e cada teste feito entra na tabela de testes.
- **[docs/defesa.md](docs/defesa.md) é o registo interno das decisões** (o quê, porquê, alternativa rejeitada) e a preparação da defesa. Não vai para o ZIP como relatório: é a fonte de onde o relatório resume.
- **O `defesa.md` tem as perguntas e respostas para a defesa**, por componente. Quem muda uma decisão atualiza no mesmo PR as respostas que dependem dela.
