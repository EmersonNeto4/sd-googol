# Googol — Relatório da Meta 1

Sistemas Distribuídos 2026/27 · LIACD, Universidade de Coimbra
**Grupo:** Emerson Neto · Gonçalo Bento

## 1. Arquitetura de software

O Googol tem cinco componentes, que comunicam por gRPC e podem correr em máquinas diferentes (Figura 1).

```mermaid
flowchart LR
    C["Cliente"] -->|"IndexUrl, Search,<br/>GetBacklinks, SubscribeStats"| G["Gateway"]
    G -->|"PutUrls (início da fila)"| Q["UrlQueue"]
    D["Downloaders"] -->|"TakeUrl, PutUrls,<br/>AckUrl, FailUrl"| Q
    D -->|"GetBarrels"| G
    D -->|"StorePage (para todos)"| B1["Barrel 1"]
    D -->|"StorePage (para todos)"| B2["Barrel 2"]
    G -->|"Search, GetBacklinks, GetStatus"| B1
    G -->|"Search, GetBacklinks, GetStatus"| B2
    B1 -.->|"RegisterBarrel, GetBarrels"| G
    B2 -.->|"RegisterBarrel, GetBarrels"| G
    B2 -.->|"ListPages, GetPages<br/>(recuperação)"| B1
    B1 --- F1[("barrel1.json")]
    B2 --- F2[("barrel2.json")]
```

*Figura 1: Arquitetura do Googol: os cinco programas e as chamadas gRPC entre eles.*

- **Cliente:** interface de linha de comandos. Fala apenas com a Gateway.
- **Gateway:** ponto de entrada. Não guarda dados em disco: mantém em memória o registo dos barrels e as estatísticas. Para cada pesquisa escolhe um barrel pronto e, se falhar, repete o pedido noutro.
- **UrlQueue:** processo separado que guarda os URLs por processar numa fila (`deque`) e os URLs em processamento num dicionário, com o instante em que o timer de cada um expira. Os URLs pedidos pelo cliente entram no início da fila. Um URL que falhe ou cujo timer expire volta à fila, até `QUEUE_MAX_RETRIES` vezes. Os URLs já vistos são ignorados. O `TakeUrl` move o URL da fila para o dicionário sob um lock, por isso cada URL está com um só downloader.
- **Downloaders:** processos independentes, cada um com um URL de cada vez. Descarregam a página e analisam-na com o BeautifulSoup, extraindo título, citação, palavras e links. Removem as stopwords com as listas do stopwords-iso. Enviam a página a todos os barrels e devolvem os links à fila.
- **Barrels:** réplicas idênticas. Cada um grava as páginas no seu próprio ficheiro JSON, que nenhum outro barrel lê, e deriva delas o índice invertido e as ligações recebidas. Só os barrels guardam dados em disco.

**Código e configuração:** cada programa é um módulo em `googol/`. O `parsing.py` é partilhado, e o contrato está em `googol/protos/googol.proto`. A configuração fica em ficheiros `.env`, lidos com o `python-dotenv`, o equivalente em Python aos `.properties`: um partilhado (`googol.env`) e um por barrel. Não há endereços no código, e os servidores fazem bind a `0.0.0.0`.

## 2. Funcionamento do RPC e failover

O contrato gRPC (`googol.proto`) define três serviços (Tabela 1):

*Tabela 1: Serviços do contrato gRPC, os seus métodos e quem os chama.*

| Serviço | Métodos | Chamado por |
|---|---|---|
| `Gateway` | `IndexUrl`, `Search`, `GetBacklinks`, `SubscribeStats` (stream), `RegisterBarrel`, `GetBarrels` | Cliente, barrels, downloaders |
| `Barrel` | `StorePage`, `Search`, `GetBacklinks`, `GetStatus`, `ListPages` (stream), `GetPages` (stream) | Downloaders, Gateway, barrels |
| `UrlQueue` | `PutUrls`, `TakeUrl`, `AckUrl`, `FailUrl` | Gateway, downloaders |

**Pesquisa:** o cliente só fala com a Gateway, que limpa os termos com a função usada na indexação (`tokenize`) e escolhe um barrel pronto por round-robin. O barrel devolve a interseção dos termos, ordenada pelas ligações recebidas, 10 resultados de cada vez. A página pedida segue em cada pedido e a ordem é determinista, por isso qualquer barrel pode responder a qualquer página.

**Estatísticas:** o cliente chama `SubscribeStats` uma vez e o stream fica aberto, sem refresh. A Gateway só envia uma mensagem quando algo muda: top 10 das pesquisas, barrels ativos com o tamanho do índice e tempo médio de resposta de cada barrel, medido na Gateway, em décimas de segundo. Cancelar o stream termina a subscrição.

**Failover:**

- *Barrel falha numa pesquisa:* a Gateway recebe `grpc.RpcError` e repete o pedido no barrel seguinte (T10).
- *Barrel deixa de responder:* a Gateway pede o `GetStatus` de 2 em 2 s e retira da lista quem não responde, e os downloaders deixam de lhe enviar páginas. Ao voltar, recupera antes de se registar como pronto (secção 3).
- *Gateway falha:* o cliente repete o pedido durante cerca de 20 s (T16). Os barrels repetem o registo de 5 em 5 s, por isso uma Gateway reiniciada volta a conhecê-los sem guardar nada em disco. Perdem-se só o top 10 e os tempos médios, que estão em memória.
- *Queue falha:* a Gateway devolve `UNAVAILABLE` ao cliente, que repete o pedido e, se continuar a falhar, avisa o utilizador (T28). Os downloaders esperam e voltam a tentar.
- *Downloader falha:* o URL fica em processamento até o timer expirar e volta à fila, para outro downloader o tratar (T15).

## 3. Replicação e multicast fiável

**Envio:** antes de cada URL, o downloader pede à Gateway a lista de barrels (`GetBarrels`), incluindo os que estão a recuperar, para não perderem páginas novas. Chama `StorePage` em todos, com a página inteira numa só mensagem. Cada envio tem timeout e é repetido até `DOWNLOADER_STORE_RETRIES` vezes. Só quando todos confirmam é que devolve os links à fila e faz `AckUrl`, que significa sempre "a página está em todos os barrels da lista". Se algum não confirmar, faz `FailUrl` e o URL volta à fila. A Gateway retira entretanto o barrel morto da lista, por isso a indexação continua nos restantes (T20).

**Sem duplicados:** o `StorePage` é idempotente: guardar a mesma página duas vezes deixa o mesmo estado, por isso repetir um envio é seguro.

**Recuperação:** um barrel que volta carrega o seu ficheiro e regista-se com `ready=false`: recebe páginas novas, mas não responde a pesquisas. Pede a um barrel pronto a lista de páginas, só com URL e hash SHA-256 (`ListPages`), e pede-lhe apenas as que faltam ou mudaram (`GetPages`). Tudo passa por gRPC: nenhum barrel lê o ficheiro de outro (T29). Depois regista-se com `ready=true` (T11). Registar antes de pedir as páginas garante que nenhuma enviada entretanto se perde. Um barrel novo faz o mesmo e recebe todas as páginas (T27). Sem nenhum barrel pronto, fica pronto com o seu ficheiro, para não ficarem todos à espera uns dos outros.

**Barrel retirado da lista sem morrer:** um barrel que congele uns segundos perde as páginas desse intervalo. Por isso, antes de cada `RegisterBarrel(ready=true)`, compara-se com um barrel pronto e pede-lhe o que falta. Se a comparação falhar, não se regista nesse ciclo, por isso só volta à lista já completo (T23).

## 4. Distribuição de tarefas

Seguimos a primeira divisão proposta no enunciado. O **Emerson Neto** fez a UrlQueue, os Downloaders, o multicast fiável e a recuperação dos barrels. O **Gonçalo Bento** fez a Gateway, o componente RPC dos barrels (pesquisa, ligações, estatísticas) e o Cliente. O contrato gRPC, os testes de falhas e este relatório foram feitos em conjunto.

## 5. Testes

A Tabela 2 lista os testes realizados e o resultado de cada um.

*Tabela 2: Testes realizados e respetivos resultados.*

| # | Teste | Resultado |
|---|---|---|
| T1 | Indexar URL do utilizador | Pass |
| T2 | Indexação iterativa dos links | Pass |
| T3 | Pesquisa com vários termos (AND) | Pass |
| T4 | Ordenação por ligações recebidas | Pass |
| T5 | Ligações para uma página | Pass |
| T6 | Paginação de 10 em 10 | Pass |
| T7 | Estatísticas em tempo real, sem refresh | Pass |
| T8 | Barrels idênticos | Pass |
| T9 | Serviço com um só barrel | Pass |
| T10 | Barrel falha a meio de uma pesquisa | Pass |
| T11 | Recuperação de um barrel | Pass |
| T12 | Balanceamento de carga | Pass |
| T13 | Downloaders em paralelo | Pass |
| T14 | Cada URL num só downloader | Pass |
| T15 | Downloader falha a meio | Pass |
| T16 | Gateway falha, cliente faz retry | Pass |
| T17 | Várias máquinas (Windows e macOS, por VPN) | Pass |
| T18 | Apagar os dados e arrancar limpo | Pass |
| T19 | Unitários da Queue (35) | Pass |
| T20 | Barrel falha durante a indexação | Pass |
| T21 | Unitários do parsing (46) | Pass |
| T22 | Unitários dos downloaders (36) | Pass |
| T23 | Barrel retirado da lista sem morrer | Pass |
| T24 | Unitários do barrel (35) | Pass |
| T25 | Termos da pesquisa limpos como o índice | Pass |
| T26 | Gateway presa no registo do barrel | Pass |
| T27 | Barrel novo sincroniza-se | Pass |
| T28 | Queue falha com um cliente a indexar | Pass |
| T29 | Recuperação só por gRPC, sem o ficheiro do outro barrel | Pass |

## 6. Limitações conhecidas

- O top 10 e os tempos médios estão só em memória na Gateway e perdem-se se ela reiniciar.
- A UrlQueue não é replicada e o seu estado está em memória: enquanto está em baixo, a indexação para, mas as pesquisas continuam. Se reiniciar, perde os URLs que estavam na fila e recomeça do URL inicial.
- Os URLs já vistos só são revisitados a pedido do utilizador.
- Duas versões da mesma página em barrels diferentes só se acertam ao reindexar a página ou reiniciar um barrel.
- As listas de stopwords excluem algumas palavras com conteúdo, como "sistema".
