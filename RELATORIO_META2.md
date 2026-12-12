# Googol — Relatório da Meta 2

Sistemas Distribuídos 2026/27 · LIACD, Universidade de Coimbra
**Grupo:** Emerson Neto · Gonçalo Bento

<!--
NOTAS PARA NÓS (comentários HTML: não aparecem no documento final; apagar antes da entrega)

- Relatório final da Meta 2: cerca de 1200 palavras no total (enunciado, 6.1), sem contar as notas.
  O rascunho completo, sem limite de palavras, está em docs/relatorio.md (parte "Meta 2");
  as decisões e o porquê estão em docs/defesa.md.
- Estrutura da secção 6.1 do enunciado e da checklist da Meta 2. Orçamento de palavras por secção:
    1. Arquitetura e integração com o gRPC .... ~380  (checklist: 2 pontos)
    2. WebSockets ............................. ~250  (2 pontos)
    3. Integração REST (GitHub, OAuth, IA) .... ~250  (2 pontos) -> Emerson
    4. Distribuição de tarefas ................. ~60  (1 ponto)
    5. Testes ............................... tabela (2 pontos)
    6. Limitações conhecidas ................... ~80
- A arquitetura do motor (Gateway, barrels, Queue, downloaders, multicast fiável, failover) está
  no relatório da Meta 1 (RELATORIO.md): aqui só se refere o que a Web usa.
-->

## 1. Arquitetura de software

<!-- ~380 palavras (Gonçalo). MVC (models, views, controllers), processos, threads e sockets,
     organização do código, integração do FastAPI com o servidor gRPC da Meta 1, HTTPS. -->

O servidor Web é mais um cliente da Gateway, ao lado do cliente de consola: usa os mesmos métodos gRPC (`IndexUrl`, `Search`, `GetBacklinks`, `SubscribeStats`) e nunca fala com os barrels nem com a Queue. Por isso, a Web e a consola veem a mesma informação (Figura 1).

```mermaid
flowchart LR
    B["Browser"] -->|"HTTP(S): páginas<br/>WebSocket: estatísticas"| W["Servidor Web<br/>(FastAPI)"]
    C["Cliente de consola"] -->|gRPC| G["Gateway"]
    W -->|gRPC| G
    W -->|REST| E["GitHub e API de IA"]
    G --> M["Barrels, Queue, Downloaders<br/>(Meta 1)"]
```

*Figura 1: O servidor Web na arquitetura do Googol.*

**MVC** (pasta `googol/web/`):

| Parte | Ficheiros | Papel |
|---|---|---|
| Model | `models.py` | Classe `Gateway`, o único sítio que usa o gRPC; dados das páginas (`SearchPage`, `stats_to_dict`) |
| Views | `templates/` | HTML em Jinja2, separado do Python; `base.html` é o esqueleto comum |
| Controllers | `routes.py` | Rotas: recebem o pedido, chamam o model e escolhem a view |

O `main.py` cria a aplicação (`create_app`) a partir da configuração. As páginas são montadas no servidor, com os parâmetros no URL: indexar (`POST /index-url`), pesquisar 10 de cada vez (`/search?q=...&page=N`), ver as ligações de cada resultado (`/backlinks?url=...`), e páginas de erro próprias (404, 405, 422, 500).

**Processos, threads e sockets:** o servidor é um processo uvicorn que escuta em `0.0.0.0:WEB_PORT`. As rotas são funções normais (`def`): o FastAPI corre cada pedido numa thread de uma pool, por isso uma chamada gRPC demorada não bloqueia os outros browsers. Há uma só ligação gRPC à Gateway (um canal HTTP/2), partilhada por todos os pedidos (`app.state`), e uma thread que mantém a subscrição das estatísticas (secção 2).

**Integração com o gRPC:** o model repete cada pedido falhado até `WEB_RETRIES` vezes, exceto depois de um timeout, em que a Gateway está viva mas lenta. Se todas as tentativas falharem, a rota mostra o erro na própria página (503), e nunca um traceback. Só aparecem ao utilizador as mensagens da própria Gateway ("Nenhum barrel disponível"); as do gRPC, com endereços internos, ficam no log. O canal volta a ligar no máximo 5 s depois de a Gateway regressar de uma falha longa. Os URLs recebidos são validados (`http`/`https` com máquina) e o HTML é escapado.

**Configuração e HTTPS:** as chaves `WEB_*` ficam no `googol.env`; o segredo das sessões e, para o HTTPS (extra), os caminhos do certificado ficam no `secrets.env` de cada máquina, fora do Git. Com HTTPS, o uvicorn cifra a ligação com um certificado autoassinado, e o WebSocket passa a `wss://`.

## 2. WebSockets

<!-- ~250 palavras (Gonçalo). Do stream gRPC SubscribeStats ao browser: uma subscrição,
     a fila e a tarefa de envio, o endpoint /ws/stats, o stats.js, as falhas. -->

As estatísticas (top 10 das pesquisas, barrels ativos com o tamanho do índice e tempo médio de resposta de cada barrel, em décimas de segundo, medido na Gateway) chegam ao browser por *server push*, só quando algo muda, sem refresh nem polling:

```text
Gateway --stream gRPC SubscribeStats--> thread do StatsHub --fila--> tarefa de envio --WebSocket /ws/stats--> browsers
```

**Integração com o gRPC:** o servidor Web abre **uma só** subscrição `SubscribeStats` para todos os browsers. Na Gateway, cada stream ocupa uma thread enquanto está aberto, por isso uma subscrição por browser esgotava-as. A thread do `StatsHub` fica parada no `for stats in stream` até a Gateway enviar uma mensagem, converte-a em JSON e guarda-a como a última.

**Do gRPC ao WebSocket:** os WebSockets vivem no ciclo de eventos do uvicorn, onde a thread não pode mexer. A thread põe cada mensagem numa `asyncio.Queue` com `call_soon_threadsafe`, e uma só tarefa envia-as por ordem, a todos os browsers ao mesmo tempo, com 2 s de limite por browser: quem deixou de ler é desligado ao fim desse tempo.

**O endpoint `/ws/stats`** aceita a ligação e manda logo a última mensagem, para o painel não ficar vazio. No browser, o `stats.js` abre o WebSocket quando a página carrega (`wss://` em HTTPS), desenha cada mensagem com `textContent` (as pesquisas vêm de utilizadores) e, se a ligação cair, volta a ligar ao fim de 2 s (não é polling: só repõe o canal).

**Falhas:** se a Gateway cair, o painel mostra "Estatísticas indisponíveis" uma só vez, e a thread volta a subscrever sozinha. Ao terminar, o servidor cancela a subscrição, e a Gateway liberta a thread.

## 3. Integração REST

<!-- ~250 palavras (Emerson). GitHub /search/code com OAuth 2.0 feito à mão (redirect, state,
     troca do code pelo token, onde fica o token) e análise por IA via REST (fornecedor, pedido,
     falhas). Detalhes em docs/relatorio.md, secções 3.1 e 3.2. -->

O servidor Web consome duas APIs REST com pedidos HTTP escritos à mão (`requests`), sem PyGithub nem SDKs. Cada integração tem um módulo testado com respostas simuladas (`github_api.py`, `ai_api.py`) e um model com o estado (`GitHubAuth`, `AIAnalyst`). As chaves ficam no `secrets.env`, fora do Git.

**GitHub com OAuth 2.0:** o botão "Indexar 5 ficheiros do GitHub" pesquisa os termos no `/search/code`, que exige autenticação, com o fluxo *authorization code* (Figura 2). O `state`, aleatório e de uso único, impede o CSRF no login; o `code` que passa pelo browser só se troca pelo token com o `client_secret`, que nunca sai do servidor. O token também fica no servidor, porque o cookie da sessão não é cifrado. Os 5 URLs entram no início da fila pelo `IndexUrl` da Gateway.

```mermaid
sequenceDiagram
    participant B as Browser
    participant W as Servidor Web
    participant GH as GitHub
    B->>W: GET /github/login
    W-->>B: redirect para o GitHub (client_id, state)
    B->>GH: o utilizador autoriza
    GH-->>B: redirect para /github/callback (code, state)
    B->>W: GET /github/callback
    W->>GH: POST access_token (code, client_secret)
    GH-->>W: token
    W->>GH: GET /search/code (Bearer token)
```

*Figura 2: Login OAuth 2.0 e pesquisa de código no GitHub.*

**Análise por IA:** na primeira página de resultados, o OpenRouter (*chat completions*, modelos gratuitos, com reservas no campo `models`) resume em 3 a 5 frases os títulos e as citações dos 10 resultados. A página chega logo, e o `ai.js` pede a análise depois (`POST /ai/analysis`). A rota usa os resultados guardados pela pesquisa, sem outro `Search`, e guarda cada análise até os resultados mudarem, para poupar o limite diário.

**Falhas:** timeouts, recusas e limites de pedidos chegam como `GitHubError` ou `AIError` e aparecem na página como mensagem, nunca como traceback.

## 4. Distribuição de tarefas

<!-- ~60 palavras. -->

Seguimos a divisão do `CLAUDE.md`. O **Gonçalo Bento** fez o servidor Web FastAPI (MVC), as páginas, as estatísticas por WebSocket e o HTTPS. O **Emerson Neto** fez a integração com o GitHub (OAuth 2.0 e `/search/code`) e a análise por IA. Os testes em 2 máquinas, este relatório e o README foram feitos em conjunto, e cada um reviu os PRs do outro.

## 5. Testes

<!-- Tabela: testes agrupados por tipo, # | Teste | Resultado. Os números W são os do docs/relatorio.md.
     Os detalhes de cada teste (como, resultado esperado, valores medidos) estão em docs/relatorio.md. -->

| # | Teste | Resultado |
|---|---|---|
| W1–W3, W44 | Arranque: página inicial, acesso a partir de outra máquina, sem `secrets.env`, e instalação numa pasta limpa só com o README | Pass |
| W4, W5, W12, W23, W33, W34, W39, W40 | Testes unitários (pytest, 393): model, rotas, estatísticas, GitHub e IA, independentes da máquina | Pass |
| W6–W8 | Indexar, pesquisar 10 a 10 e ver as ligações pela Web, igual à consola | Pass |
| W9–W11 | Gateway ou Queue em baixo, páginas de erro e entradas inválidas | Pass |
| W13–W16 | WebSocket: push só com mudanças, painel sem recarregar, Gateway que reinicia, servidor que termina | Pass |
| W17, W51 | Página no telemóvel: em emulação e num telemóvel verdadeiro | Pass |
| W18–W21 | HTTPS: certificado, `wss://` e configuração errada | Pass |
| W22, W24, W25, W45–W47 | Falhas de 4 minutos da Gateway, da Queue e de um barrel: todos os componentes recuperam em menos de 7 s | Pass |
| W26–W31 | Ensaio em 2 máquinas: instalação só com o README, pesquisa, indexar, recuperação de um barrel, painel e HTTPS | Pass |
| W32 | Barrel que volta aparece logo com o tamanho do índice | Pass |
| W35–W37 | GitHub verdadeiro: OAuth, pesquisa de código e 5 ficheiros indexados de ponta a ponta | Pass |
| W38 | Servidor gRPC arrancado duas vezes na mesma porta termina com uma mensagem clara | Pass |
| W41–W43 | OpenRouter verdadeiro: pedido, análise no browser e modelos de reserva | Pass |
| W48–W50 | Ensaio final em 2 máquinas verdadeiras: todas as funcionalidades, GitHub e IA em HTTPS, e 9 falhas vistas a partir da Web | Pass |

## 6. Limitações conhecidas

<!-- ~80 palavras. -->

- O certificado do HTTPS é autoassinado (o browser avisa) e inclui o IP da máquina, por isso gera-se na rede onde se usa.
- Sem `WEB_SESSION_SECRET`, as sessões perdem-se quando o servidor reinicia.
- O WebSocket não verifica a origem do browser: as estatísticas são públicas.
- O texto da interface do GitHub (menus, "Sign in") também entra no índice.
- Os modelos gratuitos mudam e têm limites diários; a análise só vê títulos e citações e pode errar.
