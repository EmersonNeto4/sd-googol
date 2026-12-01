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

<!-- ~250 palavras. EMERSON (#51, #52): GitHub /search/code com OAuth 2.0 feito à mão
     (redirect, state, troca do code pelo token, onde fica o token) e análise por IA via REST
     (fornecedor, pedido, falhas). -->

## 4. Distribuição de tarefas

<!-- ~60 palavras. -->

## 5. Testes

<!-- Tabela: uma linha por teste, # | Teste | Resultado (como no relatório da Meta 1).
     Os detalhes de cada teste (como, resultado esperado, valores medidos) estão em docs/relatorio.md. -->

## 6. Limitações conhecidas

<!-- ~80 palavras. -->
