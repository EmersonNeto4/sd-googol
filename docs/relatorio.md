# Googol — Relatório da Meta 1

Sistemas Distribuídos 2026/27 · LIACD, Universidade de Coimbra
**Grupo:** Emerson Neto · Gonçalo Bento

<!--
NOTAS PARA NÓS (comentários HTML: não aparecem no documento final)

- ESTE FICHEIRO É UM RASCUNHO. Vamos anotando aqui tudo o que fazemos, para não nos escaparem
  detalhes quando redigirmos o relatório final. Aqui não se corta nada por causa do limite de palavras.
- O relatório final é redigido a partir deste ficheiro, no fim, e tem cerca de 1200 palavras no total
  (enunciado, 5.2). Orçamento por secção NO RELATÓRIO FINAL:
    1. Arquitetura ............ ~350   (checklist: 2 pontos)
    2. RPC e failover .......... ~300   (2 pontos)
    3. Replicação .............. ~300   (2 pontos)
    4. Distribuição de tarefas .. ~80   (1 ponto)
    5. Testes .................. tabela (2 pontos)
    6. Limitações conhecidas ... ~80
- Quando um componente fica pronto, a secção dele é atualizada NO MESMO PR, e os testes feitos entram na tabela.
- A tabela completa das decisões (o quê, porquê, alternativa rejeitada) está em docs/defesa.md. Aqui fica o porquê das decisões principais, numa frase cada.
- Texto marcado com [RASCUNHO] descreve o desenho decidido; confirmar quando estiver implementado.
-->

## 1. Arquitetura de software

<!-- No relatório final: ~350 palavras. Componentes, quem comunica com quem, organização do código, configuração. -->

O Googol tem cinco programas, que comunicam por gRPC e podem correr em máquinas diferentes:

```mermaid
flowchart LR
    C["Cliente"] -->|gRPC| GW["Gateway"]
    GW -->|PutUrls| Q["UrlQueue"]
    D["Downloaders"] -->|TakeUrl / AckUrl / FailUrl / PutUrls| Q
    D -->|StorePage, para todos| B1[("Barrel 1")]
    D -->|StorePage, para todos| B2[("Barrel 2")]
    GW -->|Search / GetBacklinks / GetStatus| B1
    GW -->|Search / GetBacklinks / GetStatus| B2
    B1 -.->|RegisterBarrel| GW
    B2 -.->|RegisterBarrel| GW
```

- **Cliente:** interface de linha de comandos. Fala apenas com a Gateway.
- **Gateway:** ponto de entrada do sistema. Não guarda dados do índice: para cada pesquisa escolhe um barrel pronto e, se ele falhar, repete o pedido noutro. Mantém o registo dos barrels, que se registam ao arrancar: um barrel novo aparece sem mudar a configuração dos outros. Envia as estatísticas aos clientes.
- **UrlQueue:** processo separado com duas filas, "por processar" e "em processamento" (com timer). Os URLs pedidos pelo cliente entram no início da fila, e os URLs já vistos são ignorados, para a mesma página não ser indexada vezes sem fim. O `TakeUrl` passa o URL de uma fila para a outra sob o mesmo lock, por isso cada URL está com um só downloader, e não bloqueia: com a fila vazia devolve um URL vazio. Um URL que falha (`FailUrl`) ou cujo timer expira volta à fila, os pedidos do cliente ao início e os outros ao fim, até `QUEUE_MAX_RETRIES` vezes; depois a Queue desiste dele. Os timers são verificados em cada `TakeUrl`, sem uma thread própria. Por ser um processo à parte, pode ser reiniciada ou mudada de máquina sem mexer nos outros componentes.
- **Downloaders:** vários em paralelo, um processo por downloader (`python downloader.py` várias vezes), cada um com um URL de cada vez. Antes de pedir trabalho, confirmam na Gateway que há barrels, para não gastar as tentativas dos URLs. Cada um retira um URL da fila (cada URL é entregue a um só downloader), descarrega-o com `stream=True` (uma página que não é HTML é confirmada sem ser descarregada nem indexada) e analisa-o com o BeautifulSoup: título (`<title>`, ou o URL), citação (`meta description`, ou o primeiro parágrafo, cortada em ~200 caracteres), palavras e links absolutos. As palavras ficam em minúsculas, com acentos, sem pontuação, sem palavras de 1 letra e sem stopwords, que vêm das listas do stopwords-iso em português e inglês. Depois envia a página a todos os barrels (secção 3), devolve à fila os links encontrados e confirma o URL. Um erro no download (HTTP 4xx/5xx, timeout, rede) devolve o URL à fila.
- **Barrels:** réplicas idênticas do índice, cada uma com a sua persistência. Guardam as páginas (URL, título, citação, palavras, links) e derivam delas o índice invertido e as ligações recebidas por cada página.

[RASCUNHO] **Organização do código:** cada programa é um módulo em `googol/` (`gateway.py`, `barrel.py`, `queue_server.py`, `downloader.py`, `client.py`). O `parsing.py` é partilhado: normaliza os URLs (Queue e downloaders) e transforma texto em palavras do índice, com as listas de stopwords em `googol/stopwords/`. O contrato gRPC está em `googol/protos/googol.proto`.

**Configuração:** ficheiros `.env` em `googol/config/`, lidos com o `python-dotenv`, o equivalente em Python aos ficheiros `.properties`. Um ficheiro é partilhado (endereços da Gateway e da Queue) e há um por barrel (id, porta, IP, ficheiro de dados). Uma variável de ambiente com o mesmo nome prevalece. Mudar de máquina não obriga a mexer no código.

## 2. Funcionamento do RPC e failover

<!-- No relatório final: ~300 palavras. Interfaces remotas, o stream de estatísticas, e o que acontece quando cada componente falha. -->

O contrato tem três serviços:

| Serviço | Métodos | Chamado por |
|---|---|---|
| `Gateway` | `IndexUrl`, `Search`, `GetBacklinks`, `SubscribeStats` (stream), `RegisterBarrel`, `GetBarrels` | Cliente, barrels, downloaders |
| `Barrel` | `StorePage`, `Search`, `GetBacklinks`, `GetStatus`, `ListPages` (stream), `GetPages` (stream) | Downloaders, Gateway, outros barrels |
| `UrlQueue` | `PutUrls`, `TakeUrl`, `AckUrl`, `FailUrl` | Gateway, downloaders |

**Pesquisa:** a Gateway passa os termos pelo mesmo `tokenize` das páginas, porque um termo que não esteja no índice (uma stopword, "coimbra," com a vírgula) anularia o AND. Devolve as páginas que contêm todos os termos, ordenadas pelo número de ligações recebidas, 10 por página. A página pedida vai em cada pedido (sem estado no servidor), por isso qualquer barrel responde a qualquer página.

**Estatísticas em tempo real:** o cliente chama `SubscribeStats` uma vez e o stream fica aberto. A Gateway só envia uma mensagem quando algo muda: top 10 das pesquisas, barrels ativos com o tamanho do índice e tempo médio de resposta de cada um, em décimas de segundo. É o equivalente gRPC de um callback RMI, e cancelar o stream termina a subscrição.

[RASCUNHO] **Failover:**
- *Barrel falha a meio de uma pesquisa:* a Gateway recebe `grpc.RpcError` e repete o pedido noutro barrel pronto.
- *Downloader falha a meio:* o URL fica em "em processamento" até o timer expirar e volta à fila, sendo processado por outro downloader (T15). Se o downloader detetar o erro (ex.: falha no download), chama `FailUrl` e o URL volta logo. Ao fim de `QUEUE_MAX_RETRIES` regressos, a Queue desiste do URL, para um site em baixo não andar às voltas na fila para sempre.
- *Queue ou Gateway em baixo, vistas pelo downloader:* o downloader espera `DOWNLOADER_IDLE_WAIT` e volta a tentar, sem terminar, e avisa no log só quando o serviço cai e quando volta. Se a Queue cair a meio de um URL, o timer dela devolve-o à fila quando voltar.
- *Queue em baixo, vista pelo cliente:* no `IndexUrl`, a Gateway apanha o `grpc.RpcError` e devolve `UNAVAILABLE`. O cliente repete o pedido e, se continuar a falhar, avisa e volta ao menu. Se a Queue voltar entretanto, o URL entra no início da fila. As pesquisas não dependem da Queue e continuam a funcionar (T28).
- *Barrel falha durante a indexação:* ver a secção 3.
- *Barrel morto e reiniciado, ou retirado da lista sem morrer (ex.: congelado):* recupera as páginas que perdeu antes de voltar a responder a pesquisas (secção 3, T11 e T23).
- *Gateway falha:* o cliente repete o pedido até a Gateway voltar. Cada barrel repete o `RegisterBarrel` de 5 em 5 segundos, por isso uma Gateway que reinicia volta a conhecer os barrels sozinha, sem guardar nada em disco.

## 3. Replicação e multicast fiável

<!-- No relatório final: ~300 palavras. Protocolo de envio para os barrels, garantia de que ficam iguais, recuperação. -->

Os barrels têm de ter exatamente a mesma informação, mesmo com avarias de omissão.

**Envio (multicast fiável sobre gRPC):** antes de cada URL, o downloader pede à Gateway a lista de barrels registados (`GetBarrels`), prontos ou a recuperar. Depois de processar a página, chama `StorePage` em **todos**, com a página inteira numa só mensagem: uma chamada por barrel em vez de uma por palavra, e o barrel fica com a página toda ou com nada. Os barrels a recuperar (`ready=false`) também recebem, para não perderem as páginas novas. Cada envio tem timeout e é repetido até `DOWNLOADER_STORE_RETRIES` vezes; com `wait_for_ready`, cada tentativa espera que o barrel aceite a ligação, o que dá tempo a um barrel a reiniciar. Só quando **todos** confirmam é que o downloader põe os links na fila e confirma o URL (`AckUrl`): o Ack quer sempre dizer "a página está em todos os barrels". Se algum não confirmar, usa `FailUrl` e o URL volta à fila. Entretanto a Gateway tira o barrel morto da lista (deixa de responder ao `GetStatus`, verificado de 2 em 2 s), por isso da próxima vez a página vai só para os vivos e a indexação continua (T20). O barrel que saiu recupera as páginas que perdeu quando voltar.

**Sem duplicados:** o `StorePage` é idempotente. Guardar a mesma página duas vezes deixa o mesmo estado, por isso repetir um envio cuja confirmação se perdeu é seguro.

**Recuperação de um barrel:** o barrel que volta não copia o estado de outro: recupera só o que perdeu. Ao arrancar, carrega o seu próprio ficheiro, com o estado do momento em que falhou, e regista-se na Gateway com `ready=false`. A partir daí recebe as páginas novas dos downloaders, mas ainda não responde a pesquisas. Depois pede a um barrel pronto a lista das suas páginas, só com o URL e um hash do conteúdo (`ListPages`), compara-a com a sua e pede apenas as que lhe faltam ou mudaram (`GetPages`), em stream. No fim regista-se com `ready=true`. Comparar listas não depende dos relógios das máquinas, e registar antes de sincronizar garante que nenhuma página enviada durante a recuperação se perde. Um barrel novo faz o mesmo e recebe todas as páginas (T11).

O hash é um SHA-256 do título, da citação, das palavras e dos links ordenados, por isso é igual em todos os barrels; o `hash()` do Python não serve, porque muda de processo para processo. Uma página que chega da origem só é guardada se o barrel não tiver recebido entretanto uma versão nova pelo multicast. A recuperação nunca apaga páginas. Se não houver nenhum barrel pronto (todos reiniciados ao mesmo tempo), o barrel fica pronto com o seu ficheiro, para não ficarem todos à espera uns dos outros.

**Barrel retirado da lista sem morrer:** se um barrel não responde durante uns segundos (ex.: a máquina congela), a Gateway tira-o da lista e as páginas desse intervalo só vão para os outros. Para ele não voltar pronto e incompleto, antes de cada `RegisterBarrel(ready=true)`, que repete de 5 em 5 s, compara-se com um barrel pronto e copia as páginas em falta; se a comparação falhar, não se regista nesse ciclo. Como só volta à lista por esse registo, volta já completo (T23). Na comparação periódica, as páginas com hash diferente não são copiadas: com os dois barrels a comparar ao mesmo tempo, nenhum sabe qual é a versão mais recente.

## 4. Distribuição de tarefas

<!-- No relatório final: ~80 palavras. -->

Seguimos a primeira divisão proposta no enunciado (secção 5.3):

| Emerson Neto | Gonçalo Bento |
|---|---|
| UrlQueue, Downloaders, multicast fiável para os barrels e recuperação dos barrels | Gateway, componente RPC dos barrels (pesquisa, ligações, estatísticas) e Cliente |

O contrato gRPC, os testes de falhas e este relatório foram feitos em conjunto.

## 5. Testes

<!-- Uma linha por teste. Pass/Fail com a data em que foi corrido. Os testes seguem os itens da checklist. -->

| # | Teste | Como | Resultado esperado | Pass/Fail |
|---|---|---|---|---|
| T1 | Indexar URL do utilizador | Cliente indexa um URL e pesquisa uma palavra dessa página | A página aparece nos resultados | Pass (30/10): site HTTP local, cliente real. A opção 1 indexa `inicio.html` e a pesquisa de uma palavra só dessa página devolve-a, com URL, título e citação |
| T2 | Indexação iterativa | Indexar um URL e esperar | As páginas ligadas a partir dele também aparecem | Pass (30/10): site local em cadeia `inicio` → `segunda` → `terceira`. Só `inicio` foi pedido; as outras 2 aparecem na pesquisa, as ligações de `terceira` mostram `segunda` e os 2 barrels ficam com 4 páginas (com a seed) |
| T3 | Pesquisa com vários termos | Pesquisar dois termos | Só páginas com os dois termos | Pass (29/10) |
| T4 | Ordenação por relevância | Comparar o número de ligações dos resultados | Ordem decrescente de ligações recebidas | Pass (29/10) |
| T5 | Ligações para uma página | Pedir as ligações de um resultado | Lista das páginas que apontam para ele | Pass (29/10) |
| T6 | Paginação | Pesquisa com mais de 10 resultados | 10 por página, e a seguinte continua | Pass (29/10) |
| T7 | Estatísticas em tempo real | Cliente A nas estatísticas, cliente B pesquisa | A atualiza sem refresh | Pass (29/10) |
| T8 | Barrels idênticos | Indexar com 2 barrels e comparar `GetStatus` | Mesmo número de páginas e de palavras | Pass (30/10): Queue, Gateway, 2 barrels e 2 downloaders, seed `uc.pt`. Ao fim de 25 s, os 2 barrels com 16 páginas e 3054 palavras; depois de mais 18 s, os 2 com 29 páginas e 3619 palavras |
| T9 | Serviço com um só barrel | Desligar um barrel e pesquisar | A pesquisa continua a funcionar | Pass (29/10) |
| T10 | Barrel falha a meio de uma pesquisa | Desligar o barrel escolhido durante o pedido | A Gateway responde a partir do outro | Pass (29/10) |
| T11 | Recuperação de um barrel | Desligar um barrel, indexar mais páginas, voltar a ligá-lo | Fica com o mesmo estado que o outro | Pass (30/10): Queue, Gateway, 2 barrels e 1 downloader. O barrel 2 foi morto com 17 páginas e o 1 continuou a indexar; ao voltar, o 2 copiou do 1 a página em falta antes de ficar pronto. Com o downloader parado, os 2 com 28 páginas e 3726 palavras |
| T12 | Balanceamento de carga | Várias pesquisas seguidas | São distribuídas pelos barrels | Pass (29/10) |
| T13 | Downloaders em paralelo | 2 downloaders ao mesmo tempo | Processam URLs diferentes | Pass (30/10): em 25 s, 8 páginas cada um |
| T14 | Cada URL num só downloader | Registos dos 2 downloaders | Nenhum URL processado duas vezes | Pass (30/10): 0 URLs em comum entre os 2 e 0 repetidos dentro de cada um |
| T15 | Downloader falha a meio | Desligar um downloader durante uma página | O URL volta à fila e outro processa-o | Pass (30/10): servidor HTTP local que demora 5 s, `QUEUE_TIMEOUT=8`. O downloader 1 apanha o URL e é morto a meio do download; 8 s depois a Queue regista "timer expirou", entrega o URL ao downloader 2 e este indexa-o |
| T16 | Gateway falha | Reiniciar a Gateway com um cliente ligado | O cliente faz retry e continua | Pass (29/10) |
| T17 | Várias máquinas | 2 máquinas em casas diferentes, ligadas por VPN (Tailscale): Windows (Emerson) com a Queue, a Gateway, o barrel 1, 1 downloader e 1 cliente; macOS (Gonçalo) com o barrel 2, 1 downloader e 1 cliente. Os endereços entram por variáveis de ambiente (`GATEWAY_HOST`, `QUEUE_HOST`, `BARREL_HOST`), sem mudar o código nem os ficheiros `.env` | Tudo funciona entre máquinas | Pass (01/11): verificados entre as 2 máquinas o multicast para os 2 barrels, a pesquisa e as ligações no cliente do macOS, as estatísticas em tempo real (num cliente, com as pesquisas feitas no outro), os barrels iguais, o failover com o barrel 2 desligado, a recuperação do barrel 2 a partir do barrel 1 e a indexação a pedido do utilizador. Últimas estatísticas: os 2 barrels com 40066 palavras no índice; tempo médio de resposta de 1,00 décimas de segundo no barrel 1 e de 0,33 no barrel 2. Na indexação a pedido, `https://www.marvel.com/` responde 403 a crawlers (proteção contra robôs do site): o URL voltou ao início da fila depois de cada falha e a Queue desistiu dele à 4.ª, o comportamento esperado. Repetido com `https://docs.docker.com/`: foi indexado e encontrado na pesquisa |
| T18 | Estado limpo | Apagar os dados e arrancar | Barrels e fila começam vazios | Pass (30/10): sem apagar, um reinício mantém as 4 páginas nos 2 barrels. Depois de apagar `googol/data/`: 0 páginas nos 2, a pesquisa antiga dá 0, a fila só tem a seed e o mesmo URL volta a poder ser indexado |
| T19 | Testes unitários da Queue | `python -m pytest tests/test_queue.py`: 41 testes (prioridade, URLs já vistos, timers, `AckUrl`/`FailUrl`, limite de tentativas, 8 downloaders em paralelo com 300 URLs). A 30/10 os 6 casos do `normalize` passaram para o T21: ficam 35 | Todos passam; nenhum URL entregue duas vezes | Pass (29/10; 30/10) |
| T20 | Barrel falha durante a indexação | Desligar o barrel 2 com um downloader a trabalhar | A Gateway tira-o da lista e a indexação continua no barrel 1, sem crashes | Pass (30/10): depois de o barrel 2 cair, o downloader indexou 4 páginas "em 1 barrel(s)"; o barrel 1 passou de 29 para 33 páginas. O `FailUrl` com um barrel que não confirma é coberto no T22 |
| T21 | Testes unitários do parsing | `python -m pytest tests/test_parsing.py`: 46 testes (normalização de URLs, palavras e stopwords, NFC, título, citação, links, `<base href>`, link malformado, UTF-8 e ISO-8859-1, conteúdo estragado) | Todos passam | Pass (30/10) |
| T22 | Testes unitários dos downloaders | `python -m pytest tests/test_downloader.py`: 36 testes com uma Queue verdadeira e uma Gateway e barrels falsos por gRPC (erros HTTP e de rede, PDF, Queue e Gateway em baixo, sem barrels, multicast para 2 barrels, barrel que falha e recupera, barrel que nunca confirma, barrel em baixo, repetição idempotente) | Todos passam; o Ack só acontece com a página em todos os barrels | Pass (30/10) |
| T23 | Barrel retirado da lista sem morrer | Congelar o processo do barrel 2 durante 15 s com o downloader a trabalhar (`psutil.suspend()`, o `SIGSTOP` do Windows; é preciso congelar também o processo filho que o `python.exe` do `.venv` arranca) | A Gateway tira-o da lista; ao voltar, copia as páginas que perdeu antes de se registar como pronto | Pass (30/10): a Gateway retirou-o; o downloader indexou 5 páginas só no barrel 1; retomado, o barrel 2 copiou 4 páginas e só depois voltou como pronto, e a 5.ª (indexada logo a seguir) no ciclo seguinte. Os 2 com 36 páginas e 5837 palavras |
| T24 | Testes unitários do barrel (recuperação) | `python -m pytest tests/test_barrel.py`: 35 testes (hash, `ListPages`/`GetPages` por gRPC, `sync_from`, `recover`, `heartbeat`, versão nova pelo multicast a meio da recuperação, origem que cai a meio) | Todos passam | Pass (30/10) |
| T25 | Termos da pesquisa limpos como o índice | Pesquisar pela Gateway `universidade de coimbra`, `Coimbra,`, `informática` em NFD, `de the` e `...` | Os 3 primeiros encontram a página; os 2 últimos dão 0 resultados e não entram no top 10 | Pass (30/10) |
| T26 | Gateway presa no registo do barrel | Barrel real contra uma Gateway de teste que responde ao `GetBarrels` e nunca ao `RegisterBarrel`, com o ciclo de 1 s | O ciclo do barrel continua a andar | Pass (30/10): sem timeout, ficou preso ao fim de 2 ciclos; com timeout, continua e regista cada falha |
| T27 | Barrel novo sincroniza-se | Com 2 barrels a correr, arrancar um 3.º sem ficheiro de dados | Copia todas as páginas antes de ficar pronto e responde como os outros | Pass (30/10): o barrel 3 começou vazio e copiou 30 páginas do barrel 1; a pesquisa e as ligações deram os mesmos resultados |
| T28 | Queue falha com um cliente a indexar | Gateway, barrel e cliente reais: Queue desligada, Queue que volta durante as tentativas, e Queue congelada (`SIGSTOP`), com `GATEWAY_RPC_TIMEOUT=2`, `CLIENT_RPC_TIMEOUT=3` e `CLIENT_RETRIES=4` | O cliente repete e avisa, sem crash; a Gateway continua a funcionar; quando a Queue volta, o URL entra no início da fila | Pass (31/10): desligada, 4 tentativas, aviso e volta ao menu, com a pesquisa a responder; ao voltar, entrou à 4.ª tentativa e saiu da fila antes da seed; congelada, a Gateway deu `DEADLINE_EXCEEDED` e o cliente avisou |
| T29 | Recuperação só por gRPC | Barrels com pastas de dados separadas. Matar o barrel 2, enviar 3 páginas novas ao barrel 1, apagar a pasta de dados do barrel 1 e voltar a ligar o barrel 2 | O barrel 2 fica igual ao barrel 1, porque as páginas lhe chegam pela rede e não de um ficheiro | Pass (31/10): o barrel 2 carregou a sua 1 página, recebeu as 3 em falta do barrel 1 e gravou-as no seu próprio ficheiro; os 2 ficaram com as mesmas 4 páginas |

## 6. Limitações conhecidas

<!-- No relatório final: ~80 palavras. Rever no fim: tirar o que tiver sido resolvido. -->

[RASCUNHO]

- O top 10 das pesquisas e os tempos médios de resposta estão só em memória na Gateway e perdem-se se ela reiniciar. O professor indicou que só os barrels guardam dados em disco, e que persistir estes valores através deles seria, no máximo, um extra.
- A UrlQueue não é replicada: enquanto está em baixo, a indexação para, mas as pesquisas continuam. O seu estado é só em memória: se reiniciar, a fila recomeça pelo `QUEUE_SEED` (as páginas já indexadas continuam nos barrels).
- Os URLs já vistos não são revisitados: uma página que muda só é atualizada se o utilizador pedir para a indexar outra vez.
- Na recuperação, a lista de páginas (URL e hash) é enviada inteira, e cada barrel pronto recebe-a de 5 em 5 s na comparação periódica, por isso o custo cresce com o tamanho do índice.
- A comparação periódica só copia as páginas em falta: se dois barrels ficarem com versões diferentes da mesma página, só se acertam quando a página for reindexada ou um deles reiniciar.
- As listas do stopwords-iso são muito abrangentes: palavras com conteúdo como "sistema", "grupo" ou "computer" não entram no índice e não se podem pesquisar.
- Um barrel vivo que falhe sempre o `StorePage` (ex.: disco cheio) continua na lista da Gateway e para a indexação: todos os URLs dão `FailUrl`. Preferimos isto a ter barrels diferentes sem ninguém saber.
- O downloader envia aos barrels um de cada vez: com muitos barrels, ou com um barrel lento, o envio em paralelo seria mais rápido.
- Sites com proteção contra robôs (ex.: `https://www.marvel.com/`, que responde 403 a crawlers) não podem ser indexados: o URL volta à fila e a Queue desiste dele ao fim das tentativas. O cliente só fica a saber que o URL entrou na fila; não é avisado quando a indexação falha, porque esta acontece mais tarde, nos downloaders.

---

# Googol — Relatório da Meta 2 (rascunho)

<!--
NOTAS PARA NÓS (comentários HTML: não aparecem no documento final)

- Rascunho da Meta 2, com as mesmas regras do da Meta 1: aqui não se corta nada; o relatório
  final (~1200 palavras) é redigido a partir daqui no fim.
- Estrutura da secção 6.1 do enunciado e da checklist da Meta 2 (pontos do relatório):
    1. Arquitetura: models, views, controllers, processos, threads, sockets, organização ... 2 pontos
       (inclui a integração do FastAPI com o servidor gRPC da Meta 1)
    2. Integração de WebSockets com o FastAPI e o gRPC ................................. 2 pontos
    3. Integração de REST WebServices (com OAuth 2.0) .................................. 2 pontos
    4. Distribuição de tarefas ........................................................... 1 ponto
    5. Testes (tabela com descrição e pass/fail) ......................................... 2 pontos
- Texto marcado com [RASCUNHO] descreve o desenho decidido; confirmar quando estiver implementado.
-->

## 1. Arquitetura de software

O servidor Web é mais um cliente da Gateway, ao lado do cliente de consola da Meta 1. O browser fala com o servidor Web por HTTP; o servidor Web fala com a Gateway por gRPC, com os mesmos métodos remotos do cliente de consola, por isso os dois veem a mesma informação. Nunca fala com os barrels nem com a Queue.

```mermaid
flowchart LR
    B["Browser"] -->|"HTTP (páginas)<br/>WebSocket (estatísticas)"| W["Servidor Web<br/>(FastAPI)"]
    C["Cliente de consola"] -->|gRPC| G["Gateway"]
    W -->|"gRPC: IndexUrl, Search,<br/>GetBacklinks, SubscribeStats"| G
    W -->|REST| GH["GitHub API"]
    W -->|REST| AI["API de IA"]
    G --> R["Barrels, Queue, Downloaders<br/>(Meta 1)"]
```

**MVC** (pasta `googol/web/`):

| Parte | Onde | O que faz |
|---|---|---|
| Model | `models.py`, `github_auth.py`, `github_api.py`, `ai_analysis.py`, `ai_api.py` | Classe `Gateway` (`models.py`): o único sítio que usa o gRPC. Métodos `index_url`, `search` e `backlinks`, com retry. A dataclass `SearchPage` leva ao template uma página de resultados já com o número de páginas. Classe `GitHubAuth` (`github_auth.py`): a OAuth App e os tokens de quem autorizou o acesso ao GitHub. `github_api.py`: os pedidos REST ao GitHub (secção 3.1). Classe `AIAnalyst` (`ai_analysis.py`): o serviço de IA configurado e as caches dos resultados e das análises. `ai_api.py`: os pedidos REST à IA (secção 3.2) |
| Views | `templates/` | HTML em templates Jinja2, separado do Python. O `base.html` é o esqueleto comum (cabeçalho, rodapé, CSS); cada página estende-o |
| Controllers | `routes.py` | As rotas: recebem o pedido do browser, chamam o model e escolhem a view |

O `main.py` junta as peças: lê a configuração, cria a ligação à Gateway, ativa as sessões e regista as rotas e a pasta `static/` (CSS e JavaScript).

**Páginas e rotas** (controllers em `routes.py`, views em `templates/`):

| Rota | View | O que faz |
|---|---|---|
| `GET /` | `index.html` | Página inicial, com o formulário "Indexar um URL" |
| `POST /index-url` | `index.html` | Valida o URL (só `http://` e `https://`) e chama `IndexUrl`: o URL entra no início da fila. Mostra a confirmação ou o erro (400 se o URL é inválido, 503 se a Gateway ou a fila não respondem), com o URL ainda na caixa |
| `GET /search?q=...&page=N` | `results.html` | Chama `Search`: 10 resultados, ordenados pelas ligações recebidas, com título (link), URL, citação e número de ligações; "página X de Y", anterior e seguinte. A página no URL começa em 1. Na primeira página, guarda os resultados para a análise por IA e mostra a caixa onde ela aparece |
| `GET /backlinks?url=...` | `backlinks.html` | Chama `GetBacklinks`: as páginas que apontam para o URL. É a opção associada a cada resultado (o link "ver páginas") |
| WebSocket `/ws/stats` | painel do `index.html` + `static/stats.js` | Estatísticas em tempo real (secção 2): o browser recebe uma mensagem JSON sempre que algo muda |
| `GET /github/login?q=...` | (redirect) | Começa o login OAuth 2.0 no GitHub: guarda o `state` e a pesquisa na sessão e redireciona para o GitHub (secção 3) |
| `GET /github/callback` | `error.html` se falhar | O GitHub volta aqui com o `code`: confere o `state` e o `iss`, troca o `code` pelo token e volta à pesquisa. 400 para um callback inválido, 502 se o GitHub falhar |
| `POST /github/index` | (redirect para `results.html`) | O botão "Indexar 5 ficheiros do GitHub" dos resultados: pesquisa no GitHub e envia os URLs para a fila pela Gateway. Sem token, vai primeiro ao login |
| `POST /ai/analysis` (JSON) | (JSON para o `static/ai.js`) | A análise por IA dos resultados de uma pesquisa já mostrada: `{"text": ...}`, ou `{"error": ...}` com 400 (pesquisa que não foi mostrada), 502 (a IA falhou) ou 503 (sem chave) (secção 3.2) |
| erros 404, 405, 422, 500 | `error.html` | *Exception handlers* no `routes.py`, registados no `main.py`: uma página do Googol em vez do JSON do FastAPI ou de um traceback |

A caixa de pesquisa está no `base.html`, por isso aparece em todas as páginas. As páginas são montadas no servidor e os parâmetros vão no URL (GET): os links das páginas seguinte e anterior são links normais, que funcionam no telemóvel e podem ser guardados. Os termos e os URLs vão nos links com o filtro `urlencode`, para um `&` não partir o URL.

**Entradas inválidas ou maliciosas:** o Jinja2 escapa tudo o que mostra (um `<script>` num URL aparece como texto). As rotas só aceitam endereços web completos, validados com o `urlparse` (esquema `http` ou `https`, o nome de uma máquina e nenhum espaço), e enviam-nos com o esquema em minúsculas, porque a Queue deita fora um `HTTP://` em maiúsculas: na página das ligações, o URL pedido é mostrado como link, e um `javascript:...` vindo de um link preparado por outra pessoa seria executado ao clicar (XSS), porque o escape não o impede. O `POST /index-url` não tem token anti-CSRF: outro site pode submetê-lo a partir do browser de um visitante, mas isso só acrescenta um URL à fila, o que qualquer pessoa na rede já pode fazer diretamente. O número da página é limitado ao maior `int32`, o tipo do campo no `.proto`; um número maior fazia o protobuf lançar uma exceção.

**Processos, threads e sockets:**

- O servidor Web é um processo (`python -m web.main`), servido pelo uvicorn. Escuta HTTP em `0.0.0.0:WEB_PORT`, por isso aceita browsers de outras máquinas e de telemóveis.
- As rotas são funções normais (`def`): o FastAPI corre cada pedido numa thread de uma pool, e uma chamada gRPC demorada não bloqueia os outros browsers.
- Há uma só ligação gRPC (um canal HTTP/2 sobre TCP) à Gateway, criada no arranque e guardada em `app.state` (âmbito de aplicação, como na ficha 4). Os canais gRPC podem ser usados por várias threads ao mesmo tempo. O canal só liga no primeiro pedido, por isso o servidor Web arranca mesmo com a Gateway em baixo.
- Uma thread (`StatsHub`, em `stats.py`) mantém aberta a única subscrição `SubscribeStats` à Gateway. Os WebSockets dos browsers vivem no ciclo de eventos (*event loop*) do uvicorn; a thread põe cada mensagem numa fila desse ciclo de eventos (`call_soon_threadsafe`), e uma só tarefa (`send_loop`) envia-as por ordem (secção 2). A thread arranca e para com o servidor, no *lifespan* do FastAPI.

**HTTPS (extra):** com `WEB_SSL_CERTFILE` e `WEB_SSL_KEYFILE` preenchidas no `secrets.env` da máquina (o certificado é de cada máquina, por isso fica fora do Git), o uvicorn fala HTTPS: o HTTP vai dentro de uma ligação TLS, cifrada, e o servidor apresenta um certificado. Usamos um certificado autoassinado, gerado com o `openssl` (comando no README), com `localhost`, `127.0.0.1` e o IP da máquina do servidor Web; o browser avisa na primeira vez, porque nenhuma autoridade o assinou, mas a ligação fica cifrada na mesma. Com HTTPS, o WebSocket passa a `wss://` (o `stats.js` escolhe pelo protocolo da página), os links do CSS e do JavaScript não mudam (são caminhos escritos à mão, por isso funcionam em HTTP e HTTPS), e o cookie da sessão leva a marca `Secure` (`https_only`), para nunca ser enviado sem cifra. A chave privada fica em `googol/config/certs/`, fora do Git. Sem as duas chaves, o servidor usa HTTP; só uma, ou um ficheiro que não existe, termina com uma mensagem clara.

**Configuração:** as chaves `WEB_*` no `googol.env` (porta, timeout, tentativas, espera máxima para voltar a ligar à Gateway). O segredo das sessões (`WEB_SESSION_SECRET`) e os caminhos do certificado do HTTPS (`WEB_SSL_*`) ficam no `secrets.env` de cada máquina, fora do Git; sem o segredo, o servidor gera um aleatório ao arrancar.

**Integração com o servidor gRPC da Meta 1:** o model repete cada pedido até `WEB_RETRIES` vezes, como o `call` do cliente de consola, exceto depois de um timeout: aí a Gateway está viva mas lenta, e repetir fazia o utilizador esperar 3 x 12 s + 2 x 1 s = 38 s em vez de 12 s. Se todas as tentativas falharem, lança `GatewayUnavailable`, e a rota mostra o erro na própria página, com o código 503, em vez de um erro 500. A mensagem mostrada passa por uma lista branca: só as mensagens da própria Gateway ("Nenhum barrel disponível", "A fila de URLs não está disponível") aparecem tal como vêm; um timeout dá "a Gateway não respondeu a tempo", e qualquer outra mensagem da biblioteca gRPC (em inglês, muitas vezes com o IP e a porta da Gateway) dá "não foi possível ligar à Gateway". O texto técnico fica no log do servidor Web. A pesquisa e as ligações dão os mesmos resultados na Web e no cliente de consola (W7, W8).

## 2. WebSockets

As estatísticas (top 10 das pesquisas, barrels ativos com o tamanho do índice, tempo médio de resposta de cada barrel em décimas de segundo, medido na Gateway) chegam ao browser por *server push*, só quando algo muda:

```mermaid
flowchart LR
    G["Gateway"] -->|"stream gRPC SubscribeStats<br/>(só quando algo muda)"| H["StatsHub<br/>(thread do servidor Web)"]
    H -->|"call_soon_threadsafe<br/>(fila asyncio.Queue)"| L["tarefa de envio<br/>(ciclo de eventos do uvicorn)"]
    L -->|"WebSocket /ws/stats<br/>(JSON)"| B1["Browser 1"]
    L -->|"WebSocket /ws/stats<br/>(JSON)"| B2["Browser 2"]
```

**Integração com o gRPC:** o servidor Web abre **uma só** subscrição `SubscribeStats` para todos os browsers, numa thread que fica parada no `for stats in stream` até a Gateway enviar uma mensagem; o servidor Web nunca pede as estatísticas. Uma subscrição por browser ocupava uma das 20 threads da Gateway por cada browser aberto. Cada mensagem `Stats` é convertida em JSON pelo model (`stats_to_dict`).

**Duas threads, dois mundos:** os WebSockets vivem no ciclo de eventos do uvicorn, onde tudo é `async`, e o `send_json` só pode correr lá. A thread do hub não pode fazer `await` nem mexer nas coisas do ciclo de eventos: põe cada mensagem numa fila (`asyncio.Queue`) com `loop.call_soon_threadsafe(fila.put_nowait, mensagem)`. Uma só tarefa (`send_loop`) tira as mensagens por ordem e envia cada uma a todos os browsers ao mesmo tempo (`asyncio.gather`), com 2 s de limite por browser (`asyncio.wait_for`); quem não receber a tempo é desligado, e o JavaScript dele volta a ligar. Assim, nenhum browser recebe uma mensagem antiga depois de uma nova, e um browser que deixou de ler (ex.: um telemóvel em segundo plano) não atrasa a mensagem atual para os outros; a seguinte espera por ele no máximo 2 s, até ele ser desligado. A primeira versão criava uma tarefa por mensagem: duas mensagens seguidas podiam chegar fora de ordem, e um browser lento atrasava todos (apontado pelo Emerson na revisão do #62; um teste reproduziu-o antes da correção). O ciclo de eventos é obtido no *lifespan* do FastAPI, que corre dentro dele. O conjunto dos browsers ligados só é mexido no ciclo de eventos, que corre uma coisa de cada vez, por isso não precisa de lock.

**Programação do WebSocket:** o endpoint `@router.websocket("/ws/stats")` (como o `/my-websocket` da ficha 6) aceita a ligação e manda logo a última mensagem (pela mesma fila, para nunca chegar depois de uma mais nova), para o painel não ficar vazio até à próxima mudança. O browser nunca envia nada: o `receive_text()` serve para saber quando a ligação fecha (`WebSocketDisconnect`) e tirar o browser da lista. Um browser que fecha sem avisar, ou que não recebe a tempo, sai da lista. As mensagens são JSON simples, porque há um só tópico; o STOMP da ficha 6 só compensaria com vários.

**No browser:** o `static/stats.js` abre o WebSocket quando a página carrega (`ws://`, ou `wss://` se a página veio por HTTPS) e desenha cada mensagem no painel da página inicial. O texto é posto com `textContent`, nunca com `innerHTML`, porque as pesquisas do top 10 foram escritas por utilizadores. O endpoint não verifica o cabeçalho `Origin`: qualquer site pode ligar-se a ele a partir do browser de um visitante, mas só recebe estatísticas, que já são públicas. O tempo médio aparece com 2 casas decimais, como no cliente de consola.

**Falhas:** se a Gateway cair, a thread envia uma só vez o aviso "Estatísticas indisponíveis: a voltar a ligar à Gateway…" (as mensagens repetidas não são reenviadas) e volta a subscrever de `WEB_RETRY_WAIT` em `WEB_RETRY_WAIT` segundos; quando a Gateway volta, os browsers recebem os dados novos sem fazer nada. Se o WebSocket cair (ex.: o servidor Web reiniciou), o JavaScript volta a ligar ao fim de 2 s, como o `reconnectDelay` da ficha 6: não é polling, porque não pergunta se há novidades, só repõe o canal por onde o servidor as envia. Quando o servidor Web termina, o *lifespan* cancela a subscrição, e a Gateway liberta a thread desse stream.

## 3. Integração REST (GitHub com OAuth 2.0, IA)

O servidor Web consome duas APIs REST externas. Os pedidos são feitos à mão com o `requests` (URL, método, cabeçalhos, corpo, JSON da resposta), sem bibliotecas que escondam a integração (ex.: PyGithub, SDK da OpenAI), como pede o enunciado. Cada integração tem um módulo próprio que não depende do FastAPI nem lê a configuração: recebe tudo por parâmetro, e por isso é testado sozinho, com as respostas HTTP simuladas.

### 3.1 GitHub: indexar 5 ficheiros com os termos da pesquisa

Depois de uma pesquisa, o utilizador pode pedir para indexar os URLs de 5 ficheiros do GitHub que contêm os mesmos termos. O botão está no fim da página de resultados, mesmo quando o Googol ainda não tem resultados para esses termos (é aí que mais jeito dá).

```mermaid
sequenceDiagram
    participant B as Browser
    participant W as Servidor Web
    participant GH as GitHub
    participant G as Gateway
    B->>W: POST /github/index (q)
    W-->>B: 303 para /github/login (ainda sem token)
    B->>W: GET /github/login
    W-->>B: 303 para github.com/login/oauth/authorize (client_id, redirect_uri, state)
    B->>GH: o utilizador autoriza o Googol
    GH-->>B: 302 para /github/callback (code, state, iss)
    B->>W: GET /github/callback
    W->>GH: POST /login/oauth/access_token (code, client_secret)
    GH-->>W: access_token
    W-->>B: 303 de volta à pesquisa
    B->>W: POST /github/index (q)
    W->>GH: GET /search/code?q=termos&per_page=5 (Bearer token)
    GH-->>W: 5 ficheiros (html_url)
    W->>G: IndexUrl x 5 (gRPC)
    W-->>B: 303 para a pesquisa, que mostra os URLs enviados
```

**OAuth 2.0 (fluxo *authorization code*):** a pesquisa de código do GitHub exige autenticação. O OAuth deixa o Googol pesquisar em nome do utilizador sem nunca saber a palavra-passe dele: o login é feito no site do GitHub, e o Googol recebe um token, que o utilizador pode revogar. O Googol está registado no GitHub como OAuth App (`GITHUB_CLIENT_ID` e `GITHUB_CLIENT_SECRET`, no `secrets.env`, fora do Git).

1. `GET /github/login` gera um `state` aleatório (`secrets.token_urlsafe`), guarda-o na sessão do browser e redireciona para `https://github.com/login/oauth/authorize` com o `client_id`, o `redirect_uri` e o `state`. Não pede nenhum scope: só acesso público, que chega para pesquisar código em repositórios públicos (confirmado com um token real).
2. O utilizador autoriza no GitHub, que redireciona o browser para o `redirect_uri` com um `code`, o mesmo `state` e o `iss` (quem emitiu a resposta, RFC 9207).
3. `GET /github/callback` confere o `state` com `secrets.compare_digest` e tira-o da sessão (cada `state` só serve uma vez); confere o `iss`; e troca o `code` pelo token com um `POST` a `https://github.com/login/oauth/access_token`, com o `client_secret` no corpo e `Accept: application/json`. Este pedido é feito pelo servidor: o `client_secret` nunca passa pelo browser, e o `code` sozinho (que passa pelo browser) não serve para nada.

O `state` é a proteção contra CSRF: sem ele, outro site podia mandar o browser de uma vítima para o nosso callback com um `code` da conta do atacante. O `redirect_uri` é o endereço do callback tal como o browser chega ao servidor (`url_for`), por isso apanha sozinho o `http`/`https` e o IP; tem de ser igual ao registado na OAuth App. O GitHub responde a um `code` recusado (expirado, já usado) com HTTP **200** e um campo `error`, por isso a resposta é verificada pelo conteúdo, e não só pelo código HTTP.

**Onde fica o token:** a sessão do Starlette guarda os dados no próprio cookie, assinado (o browser não os pode alterar) mas **não cifrado** (o browser consegue lê-los). Por isso, no cookie fica só o `state` e um identificador aleatório; o token fica no servidor, num dicionário em memória do model `GitHubAuth` (`app.state.github`), protegido por um lock, porque as rotas correm em várias threads. Se o servidor Web reiniciar, os tokens perdem-se e o botão volta a passar pelo GitHub.

**Pesquisa e indexação:** `POST /github/index` chama `GET https://api.github.com/search/code?q=<termos>&per_page=5`, com `Authorization: Bearer <token>`, `Accept: application/vnd.github+json` e `X-GitHub-Api-Version` (a versão do enunciado). Os termos vão separados por espaços, que o GitHub trata como AND, como a pesquisa do Googol. De cada ficheiro usa-se o `html_url` (a página `github.com/.../blob/...`), e não o conteúdo em bruto (`raw.githubusercontent.com`): o `raw` é `text/plain`, e os downloaders só indexam HTML. Testado com a pesquisa real: as páginas `html_url` dão título, citação e os termos no índice; o `raw` era ignorado.

Os URLs entram na fila pelo `IndexUrl` da Gateway (o servidor Web nunca fala com a Queue), com prioridade, como um URL escrito pelo utilizador: vão para o início da fila, entram mesmo que já tenham sido indexados, e um download falhado volta ao início. Como cada `IndexUrl` põe o seu URL à frente de todos, são enviados do último para o primeiro, para a fila ficar pela ordem de relevância do GitHub. Cada URL passa pela mesma validação dos URLs escritos pelo utilizador (só `http`/`https`), porque a página os mostra como links.

**Post/Redirect/Get:** o `POST /github/index` não desenha a página: guarda o resultado na sessão e redireciona para `/search?q=...`, que o mostra uma vez. Recarregar a página não volta a enviar o formulário nem gasta outra pesquisa no GitHub, que limita a pesquisa de código a cerca de 10 pedidos por minuto.

**Falhas:** todas as falhas do GitHub (rede, timeout de `GITHUB_HTTP_TIMEOUT` segundos, resposta inválida, recusa) chegam às rotas como uma só exceção, `GitHubError`, com uma mensagem para o utilizador; nunca chega um traceback ao browser. Casos com tratamento próprio:

- token recusado (401, ex.: o utilizador revogou o acesso): `GitHubAuthError`; o token é esquecido e o browser volta ao login;
- limite de pedidos (429, ou 403 com `x-ratelimit-remaining: 0` ou `retry-after`): a página diz quanto esperar, e o token fica (o problema não é dele);
- a Gateway cai a meio dos 5 envios: os restantes já não são tentados, e a página diz quantos entraram ("Só 2 de 5..."). Repetir não faz mal: um URL que já está na fila só passa outra vez para o início;
- sem OAuth App no `secrets.env`: o botão não aparece, e o servidor Web avisa no arranque.

**Limitações:** as páginas `html_url` incluem o texto e os links da interface do GitHub (menus, "Sign in"), que entram no índice como ruído, e o crawler segue esses links (no teste real, 68 URLs do GitHub ficaram na fila depois dos 5 ficheiros). Evitar isso obrigava a um parser próprio para o GitHub. Os URLs apontam para um commit fixo (`/blob/<sha>/...`): indexa-se a versão do ficheiro no momento da pesquisa, que nunca deixa de existir nesse URL.

### 3.2 Análise por IA

Na primeira página de resultados, uma caixa mostra uma análise curta (3 a 5 frases, em português europeu) do que os resultados dizem sobre os termos pesquisados, gerada por um modelo de IA a partir dos títulos e das citações dos 10 resultados. Usamos o OpenRouter, com modelos gratuitos (`:free`), pela API REST de *chat completions*.

```mermaid
sequenceDiagram
    participant B as Browser
    participant W as Servidor Web
    participant G as Gateway
    participant AI as OpenRouter
    B->>W: GET /search?q=termos
    W->>G: Search (gRPC)
    G-->>W: 10 resultados
    Note over W: guarda o título e a citação dos 10
    W-->>B: página de resultados, com a caixa vazia
    B->>W: POST /ai/analysis {"q": "termos"} (ai.js)
    W->>AI: POST /chat/completions (modelos, mensagens, Bearer chave)
    AI-->>W: choices[0].message.content
    Note over W: guarda a análise
    W-->>B: {"text": "..."}
```

**O pedido à IA** (`ai_api.py`): um `POST` com o JSON `{"model", "messages", "temperature"}` e a chave em `Authorization: Bearer`. As mensagens são duas: `system`, com as instruções (português europeu, 3 a 5 frases, texto simples sem markdown, sem inventar o que não está nos resultados), e `user`, com os termos e a lista "N. título: citação". O texto vem em `choices[0].message.content`. O formato é o mesmo na OpenAI e no endpoint compatível do Ollama: trocar de fornecedor é mudar `AI_API_URL`, `AI_MODEL` e a chave, sem mexer no código. Só se enviam os títulos e as citações, que já são públicos e curtos: o prompt fica pequeno e a resposta rápida (2 a 5 s nos testes).

**Porque é que a análise é pedida depois da página:** o modelo demora alguns segundos, e a página de resultados não deve ficar à espera dele. A rota `/search` responde logo, com a caixa vazia; o `static/ai.js` faz um só `fetch` ao `POST /ai/analysis` quando a página carrega e mostra o texto quando chega ("A gerar a análise..." enquanto espera). Não é *polling*: é um pedido por página. O texto é posto com `textContent`, nunca com `innerHTML`, porque vem de um modelo que pode devolver qualquer coisa, até HTML. Os termos chegam ao JavaScript num atributo `data-q`, escapado pelo Jinja2, e não escritos dentro de um `<script>`. Sem JavaScript, um `<noscript>` explica que a análise precisa dele.

**Duas caches no servidor** (`AIAnalyst`, em `app.state.ai`, com um lock, como os tokens do GitHub):

- **os resultados**: a rota `/search` guarda o título e a citação dos resultados da primeira página. A análise usa-os, em vez de pedir outra vez o `Search` à Gateway, que contava a pesquisa duas vezes no top 10. Também é o que limita o uso da nossa chave: o `POST /ai/analysis` só analisa pesquisas cuja primeira página o servidor mostrou (outra dá 400, sem pedido à IA);
- **as análises**: os modelos gratuitos têm um limite de cerca de 50 pedidos por dia. Recarregar a página, ou repetir a pesquisa noutro browser, devolve a análise guardada. Os erros não ficam guardados, por isso a tentativa seguinte volta a pedir. Quando a primeira página de uma pesquisa muda (ex.: foram indexadas páginas novas), a rota `/search` guarda os resultados novos e a análise antiga é esquecida; e uma análise que chegue depois de os resultados mudarem (pedida com os antigos) é mostrada, mas não fica guardada.

A chave das caches são os termos sem espaços a mais e em minúsculas, como a pesquisa da Gateway. Cada cache guarda no máximo 100 pesquisas e tira a usada há mais tempo. O lock não fica preso durante o pedido à IA, para as análises de outras pesquisas não esperarem por ela; o custo é que dois pedidos da mesma pesquisa ao mesmo tempo podem gerar dois pedidos à IA.

**Porque é que a rota é `POST` com JSON:** o browser não deixa outro site enviar um `POST` com `Content-Type: application/json` sem autorização do nosso servidor (CORS), que nunca a dá. Com um `GET`, um `<img src="/ai/analysis?q=...">` noutro site gastava os nossos pedidos diários a partir dos browsers de quem o visitasse.

**Modelos de reserva:** os modelos gratuitos vão e vêm, e ficam muitas vezes sem pedidos livres. No teste real, o primeiro modelo escolhido estava quase em baixo (16,7% de uptime) e outro respondia 429, com o pool gratuito do fornecedor cheio. Por isso, `AI_MODEL` aceita vários modelos separados por vírgulas: o primeiro vai no campo `model` e os outros no campo `models` do OpenRouter, que os tenta por ordem quando o anterior falha, no mesmo pedido. O campo `model` da resposta diz que modelo respondeu, e fica no log quando foi uma reserva.

**Falhas:** todas as falhas chegam à rota como `AIError`, com uma mensagem para o utilizador, que a página mostra a vermelho na caixa; o resto da página não é afetado. Casos tratados: timeout (`AI_HTTP_TIMEOUT`), falha de rede, resposta que não é JSON, chave recusada (401), sem créditos (402), limite de pedidos (429), erro do fornecedor dentro de uma resposta com HTTP 200 (campo `error`), resposta sem texto. A rota responde 502, porque o servidor Web funcionou mas o serviço de que depende falhou; o detalhe fica no log. Sem `OPENROUTER_API_KEY`, a caixa não aparece, a rota responde 503 e o servidor avisa no arranque.

**Limitações:** a análise só vê os títulos e as citações (as primeiras palavras de cada página), não o texto todo; e um modelo pode, ainda assim, inventar, por isso a caixa avisa "Pode conter erros". Os títulos e as citações vêm de páginas da internet, por isso uma página pode tentar dar instruções ao modelo (*prompt injection*): no pior caso, muda o texto da caixa, porque o modelo não tem acesso a nada e o texto é mostrado com `textContent`. As caches ficam em memória e perdem-se quando o servidor Web reinicia.

## 4. Distribuição de tarefas

| Emerson Neto | Gonçalo Bento |
|---|---|
| GitHub com OAuth 2.0 (indexar 5 ficheiros com `/search/code`) e análise por IA via REST | Servidor Web FastAPI (MVC), páginas Web e estatísticas por WebSocket |

Os testes, o relatório e o README são feitos em conjunto.

## 5. Testes

<!-- Uma linha por teste. Pass/Fail com a data em que foi corrido. W = Web (Meta 2). -->

| # | Teste | Como | Resultado esperado | Pass/Fail |
|---|---|---|---|---|
| W1 | Servidor Web arranca e serve a página inicial | `python -m web.main` a partir de `googol/`; pedir `/` e `/static/style.css` | 200 nos dois, com o HTML do template e o CSS | Pass (29/11) |
| W2 | Servidor Web acessível de fora da máquina | Pedir `/` pelo IP da rede local, e não por `127.0.0.1` | 200: o bind a `0.0.0.0` aceita ligações de outras máquinas | Pass (29/11): pelo IP da rede local da própria máquina. Repetido a 01/12 a partir de outra máquina (W27) |
| W3 | Arranque sem `secrets.env` | Arrancar o servidor Web sem o ficheiro de segredos | Arranca, com um aviso de que as sessões se perdem ao reiniciar | Pass (29/11) |
| W4 | Testes unitários do model | `python -m pytest tests/test_web_models.py`: 10 testes com uma Gateway falsa por gRPC (pesquisa e páginas, indexar, backlinks, retry, desistir ao fim das tentativas, Gateway em baixo, Gateway lenta, `WEB_RETRIES=0`) | Todos passam; nenhuma falha da Gateway chega como exceção por tratar, e as mensagens técnicas do gRPC são traduzidas | Pass (29/11) |
| W5 | Testes unitários da aplicação | `python -m pytest tests/test_web_app.py`: 48 testes com o `TestClient` e a Gateway falsa (página inicial, CSS, indexar, pesquisa e paginação, ligações, entradas inválidas, Gateway em baixo, páginas de erro, painel das estatísticas e `stats.js` sem polling, configuração do HTTPS) | Todos passam | Pass (29/11) |
| W6 | Indexar um URL pela Web | Queue, Gateway e servidor Web verdadeiros; indexar `https://docs.python.org/3/` pelo formulário | Confirmação na página; o URL entra no início da fila | Pass (29/11): o log da Queue mostra "pedido do utilizador, para o início da fila" |
| W7 | Pesquisa pela Web, 10 de cada vez, igual à consola | Site local com 25 páginas com "zebra" e números diferentes de ligações; Queue, Gateway, 1 barrel, 1 downloader e servidor Web; pesquisar "zebra" nas páginas 1, 2 e 3 e no cliente de consola | 10 + 10 + 5 resultados, por ordem decrescente de ligações recebidas, com anterior e seguinte certos; a consola mostra os mesmos | Pass (29/11): "25 resultado(s), página 1 de 3", de 24 ligações até 1; os 10 da página 1 iguais na Web e na consola, pela mesma ordem |
| W8 | Ligações para um resultado pela Web, iguais à consola | No mesmo site, abrir o link "ver páginas" do 1.º resultado; na consola, a opção 1 da mesma pesquisa | A mesma lista nas duas | Pass (29/11): 24 páginas nas duas, iguais |
| W9 | Falhas vistas da Web | Com o servidor Web a correr: indexar com a Queue desligada; depois com a Gateway desligada; abrir a página inicial sem Gateway | Mensagem de erro na página, sem exceção nem traceback; a página inicial abre | Pass (29/11): 503 em cerca de 2 s com "A fila de URLs não está disponível" e "não foi possível ligar à Gateway" (sem endereços internos); a página inicial responde 200 |
| W10 | Páginas de erro | No servidor verdadeiro: `/nao-existe`, `/static/nao-existe.css`, GET `/index-url`, `/search?q=zebra&page=abc`; o 500 com um model que lança uma exceção (teste unitário) | Uma página HTML do Googol com o código certo, nunca o JSON do FastAPI nem um traceback | Pass (29/11): 404, 404, 405 e 422 em HTML; o 500 sem traceback nem a mensagem interna |
| W11 | Entradas inválidas ou maliciosas | Testes unitários: URL sem `http`, sem máquina (`http://`, `https://:80/`), com espaços, IPv6 mal formado (`http://[::1`), campo em falta, `<script>` no URL, `javascript:alert(1)` nas ligações, `a&b` na pesquisa, página 0, negativa e 99999999999, pesquisa vazia; e com a Queue verdadeira, `HTTP://` em maiúsculas | Erro 400 ou mensagem, sem exceção; nada é executado no browser; os links continuam certos; o `HTTP://` entra na fila | Pass (29/11; 30/11 com o `urlparse`): o `HTTP://docs.python.org/3/` chega à fila como `http://docs.python.org/3/` (antes da correção, a Queue deitava-o fora) |
| W12 | Testes unitários das estatísticas | `python -m pytest tests/test_web_stats.py`: 13 testes com uma Gateway falsa cujo stream fica aberto (conversão para JSON, uma só subscrição, Gateway em baixo, Gateway que cai e volta na mesma porta, `stop` cancela a subscrição; WebSocket: a última mensagem ao ligar, cada mudança enviada, 2 browsers com 1 subscrição, mensagem repetida não reenviada, browser que fecha sai da lista, aviso enviado uma só vez) | Todos passam | Pass (29/11). Os 2 testes da deduplicação também foram corridos com ela retirada (mutação): falham, por isso testam-na de facto |
| W13 | Server push por WebSocket, só quando há mudanças | Gateway, 2 barrels e servidor Web verdadeiros; um cliente WebSocket (biblioteca `websockets`) regista cada mensagem e o segundo em que chega, durante 25 s; pesquisas no cliente de consola aos 3 s e aos 6 s; barrel 2 desligado aos 15 s | Uma mensagem ao ligar e uma por cada mudança; nenhuma quando nada muda | Pass (29/11): mensagens aos 0,0 s (a última, ao ligar), 1,5 s (barrel 2 acabou de recuperar), 3,0 s e 6,1 s (as pesquisas da consola no top 10, com os tempos médios) e 15,6 s (barrel 2 fora da lista); nenhuma entre os 6,1 s e os 15,6 s |
| W14 | Painel no browser, sem recarregar a página | Chrome (headless) com a página inicial aberta, lida ao longo do tempo pelo protocolo de depuração do Chrome; pesquisas na consola, barrel 2 desligado, Gateway desligada | O painel muda sozinho em cada caso | Pass (29/11): "zebra (1 vez)" cerca de 1 s depois da pesquisa na consola, depois "zebra (2 vezes)" e "python (1 vez)"; o barrel 2 sai da tabela; com a Gateway em baixo, "Estatísticas indisponíveis: a voltar a ligar à Gateway..." e as tabelas vazias |
| W15 | Gateway reinicia com o servidor Web a correr | Desligar e voltar a ligar a Gateway | O servidor Web volta a subscrever sozinho | Pass (29/11): no log do servidor Web, "ligação à Gateway perdida" uma só vez e "ligação à Gateway reposta"; a Gateway nova regista "Cliente subscreveu as estatísticas" |
| W16 | Servidor Web termina | Parar o servidor Web | A subscrição é cancelada na Gateway | Pass (29/11): a Gateway regista "Cliente cancelou a subscrição das estatísticas" |
| W18 | HTTPS no servidor Web | Certificado autoassinado gerado com o `openssl` (com `localhost`, `127.0.0.1` e o IP da rede); servidor Web com `WEB_SSL_CERTFILE` e `WEB_SSL_KEYFILE`; pedir por `https://` e por `http://` | O servidor arranca em `https`; responde por `https://`; não responde por `http://` | Pass (29/11): "a escutar na porta 8000 (https)"; HTTP 200 por `https://`; sem resposta por `http://`; sem confiar no certificado, o `curl` recusa-o (código 60), como o aviso do browser |
| W19 | Certificado válido para os nomes da máquina | `curl --cacert cert.pem` (confiar no certificado) pelo IP da rede e por `localhost`; e por um nome que não está no certificado (`googol.test`, apontado para a mesma máquina com `--resolve`) | Aceite pelo IP e por `localhost`; recusado pelo outro nome | Pass (29/11): verificação 0 (válido) pelo IP da rede e por `localhost`; código 60 por `googol.test` |
| W20 | Página e estatísticas em HTTPS no browser | Chrome (headless, a aceitar o certificado como o "Avançar" do aviso) em `https://<IP da rede>:8000/`, com Gateway e 2 barrels; pesquisa no cliente de consola | Página e CSS por `https://`; o painel recebe as estatísticas pelo WebSocket seguro (`wss://`) e atualiza-se sem recarregar | Pass (29/11): `location.protocol` é `https:`, o CSS vem de `https://`, o log do servidor regista o WebSocket aceite, e "zebra (1 vez)" aparece depois da pesquisa na consola |
| W21 | HTTPS mal configurado | Só `WEB_SSL_CERTFILE` preenchida; um ficheiro que não existe (testes unitários e servidor real) | O servidor termina com uma mensagem clara, sem traceback | Pass (29/11): "Erro: para HTTPS, preencher WEB_SSL_CERTFILE e WEB_SSL_KEYFILE (ou deixar as duas vazias, para HTTP)" |
| W17 | Página no telemóvel | Capturas de ecrã no Chrome com 390 px de largura (emulação de telemóvel) e 1100 px | Sem deslocamento para os lados; a tabela dos barrels legível | Pass (29/11), em emulação. Num telemóvel verdadeiro: W51 |
| W22 | Falha longa da Gateway | Gateway e servidor Web verdadeiros, com um cliente WebSocket ligado; Gateway desligada 240 s e religada; uma pesquisa pela Web a cada segundo | O servidor Web volta a falar com a Gateway, e o painel volta a ter dados, poucos segundos depois de ela voltar | Pass (30/11), depois da correção: as páginas recuperaram ao fim de 5,1 s e o painel ao fim de ~4,7 s. Sem o limite de espera do canal gRPC (`RECONNECT_BACKOFF`), o mesmo teste dava 63,1 s e ~61 s |
| W23 | Testes independentes da configuração da máquina | Correr o pytest com `WEB_SSL_CERTFILE` e `WEB_SSL_KEYFILE` a apontar para ficheiros que não existem (como se alguém os tivesse posto no `googol.env`) | Os testes correm na mesma | Pass (30/11): 288 passam. Com o código anterior à `create_app`, o pytest terminava em 0,3 s sem correr nenhum teste |
| W24 | Falha longa da Gateway vista pelo cliente de consola | Gateway e `client.py` verdadeiros, com o cliente a pesquisar sem parar (input por um pipe); Gateway desligada 240 s e religada | O cliente volta a falar com a Gateway poucos segundos depois de ela voltar | Pass (01/12), depois da correção (issue #66): 5,0 s. Antes, com o mesmo teste, 89,0 s, a mostrar "O pedido falhou" com a Gateway já a funcionar |
| W25 | Falha longa da Queue vista pela Gateway | Queue e Gateway verdadeiras, com um `IndexUrl` por segundo (cada um com um canal novo, para medir só o canal Gateway → Queue); Queue desligada 240 s e religada | O indexar volta a funcionar poucos segundos depois de a Queue voltar | Pass (01/12), depois da correção (issue #66): 3,1 s |
| W26 | Instalação numa máquina Linux limpa só com o README | Na VM: clonar, criar o `.venv`, `pip install -r requirements.txt`, gerar o código gRPC e correr os testes, seguindo só o README | Tudo instala e os testes passam | Pass (01/12): Python 3.14 no Ubuntu 26.04; 278 testes passam dentro da VM |
| W27 | Pesquisa e ligações em 2 máquinas | Ensaio com a disposição da defesa (01/12): **máquina 1** = o Mac (192.168.1.75), com a Queue, a Gateway, o barrel 1, um downloader e o cliente de consola; **máquina 2** = uma VM Ubuntu 26.04 no OrbStack (192.168.139.92, IP próprio), com o barrel 2 e o servidor Web, instalada num clone próprio do repositório. Configuração por variáveis de ambiente (`GATEWAY_HOST`, `QUEUE_HOST`, `BARREL_HOST`), sem mudar os `.env`. O browser foi o do Mac a abrir o IP da VM. Site de teste local com 25 páginas, servido no Mac. Pesquisar "zebra" na Web (máquina 2) e no cliente de consola (máquina 1); ver as ligações do 1.º resultado nos dois | Os mesmos resultados, pela mesma ordem, nas duas interfaces | Pass (01/12): 25 resultados; os 10 da página 1 iguais e pela mesma ordem; as mesmas 24 ligações. A página inicial da Web responde 200 pedida a partir do Mac |
| W28 | Indexar pela Web em 2 máquinas | Na mesma disposição: indexar pela Web (máquina 2) uma página nova do site (máquina 1) | O downloader (máquina 1) indexa-a nos 2 barrels, um em cada máquina, e a pesquisa encontra-a | Pass (01/12): "indexado em 2 barrel(s)"; a pesquisa na Web encontra a página |
| W29 | Barrel novo noutra máquina recupera por gRPC | Arrancar o barrel 2 vazio na máquina 2, com o barrel 1 (máquina 1) já com 25 páginas | O barrel 2 recebe as páginas do barrel 1 pela rede antes de ficar pronto | Pass (01/12): "Recuperação: 25 página(s) recebida(s) do barrel 1"; a Gateway regista-o "a recuperar" e depois "pronto" |
| W30 | Painel em tempo real, falha e recuperação em 2 máquinas | Cliente WebSocket na máquina 1 ligado ao servidor Web na máquina 2. Pesquisa no cliente de consola; barrel 2 desligado; página nova indexada com ele em baixo; barrel 2 religado | Cada mudança chega ao painel; o barrel 2 sai da lista, recupera a página que perdeu e volta com o mesmo tamanho de índice | Pass (01/12): a pesquisa aparece no top 10; o barrel 2 sai da lista ~1 s depois de ser desligado; a página nova é indexada "em 1 barrel(s)"; o barrel 2 recupera 1 página e os 2 voltam a 50 palavras. Ao voltar, o barrel 2 aparece ~2 s com "0 palavras" até à verificação seguinte da Gateway (corrigido no #71: ver W32) |
| W31 | HTTPS em 2 máquinas | Certificado gerado na máquina 2, com o IP dela; servidor Web em HTTPS (branch do #64); página aberta no Chrome da máquina 1 | Certificado válido para o IP da máquina 2; a página e o painel funcionam por `https://` e `wss://` | Pass (01/12): verificação TLS 0 com o certificado como confiável, código 60 sem ele (o aviso do browser); `http://` sem resposta; no Chrome, `location.protocol` é `https:`, e uma pesquisa na consola aparece no painel sem recarregar. Tempo médio do barrel 2 (na outra máquina): 0,01 décimas |
| W32 | Barrel que volta aparece logo com o tamanho do índice | Testes unitários (`tests/test_gateway.py`, 4 testes, com um barrel falso por gRPC) e teste real: Gateway, 2 barrels, servidor Web e um cliente WebSocket; barrel 2 desligado e religado | Quando volta, o barrel 2 aparece no painel com o tamanho real do índice, e não com 0 | Pass (01/12): com o código anterior, os testes do registo davam 0 palavras (e o painel mostrava 0 durante ~2 s, W30); agora o barrel 2 volta logo com 50 palavras |
| W33 | Testes unitários do GitHub (REST e OAuth) | `python -m pytest tests/test_config.py tests/test_github_api.py`: 35 testes, com o `requests` substituído por respostas simuladas (segredos fora do Git e exemplo sem valores; `state` e `check_state`; URL de autorização sem o secret; troca do `code`, incluindo a recusa com 200 e `error`; pesquisa de código: parâmetros, limite de 5, sem termos, 401, as três formas de limite de pedidos, 403, 422, falhas de rede, respostas inválidas) | Todos passam; todas as falhas chegam como `GitHubError` | Pass (25/11) |
| W34 | Testes unitários das rotas do GitHub | `python -m pytest tests/test_web_github.py`: 28 testes com o `TestClient`, a Gateway falsa e o GitHub simulado (login com `state`; callback que guarda o token e volta à pesquisa; token nunca no cookie; `state` errado, ausente ou repetido; `iss` errado; utilizador recusa; troca falhada; botão e aviso na página; indexar pela ordem do GitHub; resultado mostrado uma só vez; 401 esquece o token; limite de pedidos mantém o token; Gateway que cai depois de 2 envios; URLs `javascript:` filtrados; sem OAuth App) | Todos passam | Pass (01/12) |
| W35 | OAuth e pesquisa de código com o GitHub verdadeiro | OAuth App real; autorizar no browser; trocar o `code` e pesquisar `grpc servicer` com o `github_api.py`; descarregar os 2 primeiros ficheiros (`html_url` e `raw`) com o parser do downloader | Token recebido sem pedir scopes; 5 ficheiros; o `html_url` é indexável e tem os termos | Pass (25/11): 5 ficheiros de 5 repositórios; `html_url` em `text/html` com 346 e 740 palavras e os dois termos no índice; o `raw` em `text/plain`, que o downloader ignora |
| W36 | Login no GitHub pelo servidor Web | Servidor Web verdadeiro com a OAuth App; abrir `/github/login?q=grpc+servicer` no browser | Volta a `/search?q=grpc+servicer` com o token guardado | Pass (01/12): no log, o callback recebe `code`, `state` e `iss=https://github.com/login/oauth` e responde 303 para a pesquisa |
| W37 | Indexar 5 ficheiros do GitHub pela Web, de ponta a ponta | Queue, Gateway, 1 barrel, 1 downloader e servidor Web verdadeiros; pesquisar `grpc servicer` (sem resultados no Googol) e carregar no botão (login no GitHub da primeira vez) | Os 5 URLs entram no início da fila; a mesma pesquisa passa a mostrar os ficheiros | Pass (01/12): "5 ficheiro(s) do GitHub enviados para indexar"; a Queue regista os 5 como "pedido do utilizador, para o início da fila", e o 1.º entregue é o 1.º do GitHub; o GitHub respondeu 503 e 429 a alguns downloads, que voltaram ao início da fila e entraram à tentativa seguinte; a pesquisa passou de "Nenhuma página" para 5 resultados |
| W38 | Arrancar um servidor gRPC duas vezes na mesma porta (issue #70) | Testes unitários (`tests/test_config.py`, 3 testes: porta ocupada, `add_insecure_port` a devolver 0, servidor reiniciado volta a abrir a porta) e teste real em 2 máquinas: Queue, Gateway e barrel 1 no Mac; barrel 2 na VM Linux. Arrancar o barrel 2 outra vez sem parar o primeiro; depois matar o barrel 2 (`kill -9`) e arrancá-lo logo a seguir. No Mac, arrancar a Queue, a Gateway e um barrel duas vezes cada | O segundo arranque termina com uma mensagem clara e o primeiro continua a funcionar; um barrel reiniciado volta a abrir a porta | Pass (01/12): "Erro: não consegui abrir a porta 50062. Já está a ser usada (o barrel 2 já está a correr?) ou não é uma porta válida.", com código de saída 1; o `ss` mostra um só processo na 50062 (antes da correção eram dois); a Gateway continua com os 2 barrels prontos, e o barrel 2 responde ao `GetStatus`. O barrel 2 reiniciado abre a porta logo e volta a "pronto". No Mac, os três dão o mesmo erro. Antes da correção, o problema também existia no macOS, e não só em Linux |
| W39 | Testes unitários do pedido à IA | `python -m pytest tests/test_ai_api.py`: 24 testes, com o `requests` substituído por respostas simuladas (mensagens com as instruções, os termos e no máximo 10 resultados; chave, modelo, timeout e `reasoning` só quando pedido; modelos de reserva no campo `models`; o modelo de reserva fica no log; timeout, falha de rede, resposta inválida, 401, 402, 429, erro com HTTP 200, sem `choices`, texto vazio) | Todos passam; todas as falhas chegam como `AIError` | Pass (01/12) |
| W40 | Testes unitários da análise na Web | `python -m pytest tests/test_web_ai.py`: 41 testes com o `TestClient`, a Gateway falsa e a IA simulada (caches: chave sem maiúsculas nem espaços, segunda análise sem pedido, erros não guardados, limite de tamanho, análise esquecida quando os resultados mudam, mesmo durante o pedido à IA, e mantida quando não mudam; a análise não volta a chamar o `Search`; 400 sem pesquisa mostrada, na página 2 e sem resultados; 502 se a IA falha; 503 sem chave; `GET` dá 405; a página mostra a caixa e o `ai.js` só na primeira página com resultados e não espera pela IA; termos escapados no `data-q`; `AI_MODEL` e `AI_REASONING` inválidos terminam com mensagem) | Todos passam | Pass (01/12) |
| W41 | Pedido ao OpenRouter verdadeiro | `ai_api.analyse` com a chave real e resultados de uma pesquisa; depois um modelo que não existe e uma chave errada | Análise em português europeu, em texto simples; os erros chegam como `AIError` com uma mensagem clara | Pass (01/12): 4 a 5 s, texto em português europeu sem markdown; o modelo inexistente e a chave errada deram as mensagens previstas |
| W42 | Análise por IA no browser, de ponta a ponta | Queue, Gateway, 1 barrel, 1 downloader e servidor Web verdadeiros, com a chave real; pesquisar `python`, recarregar, ir à página 2 | A página aparece logo; a análise chega uns segundos depois; ao recarregar vem da cache; na página 2 não há caixa | Pass (01/12), à segunda: na primeira tentativa, o modelo configurado estava quase em baixo (16,7% de uptime no OpenRouter) e o pedido esgotou os 30 s; a caixa mostrou "O serviço de IA não respondeu em 30 s" e o resto da página ficou normal. Com outro modelo, a análise apareceu (cita os resultados do GitHub e o site da linguagem Python); `readme` respondeu em 1,8 s pela rota |
| W43 | Modelos de reserva com o OpenRouter verdadeiro | Pedido com um modelo com 429 em `model` e outro em `models`; depois dois modelos com 429 | O OpenRouter tenta a reserva; se todas falharem, devolve o erro | Pass (01/12): com reserva, HTTP 200 em 1,2 s e `model` da resposta igual ao modelo de reserva; com as duas a falhar, 429, com o erro de cada modelo (o da reserva em `previous_errors`) |
| W44 | Instalar e arrancar numa pasta limpa só com o README (depois do GitHub e da IA) | Clone novo do `dev` numa pasta vazia da VM Linux (Ubuntu 26.04, Python 3.14), sem `secrets.env`. Seguir o README à letra: `venv`, `pip install`, gerar o código gRPC, testes; depois arrancar a Queue, a Gateway, os 2 barrels, um downloader, o servidor Web e o cliente de consola pela ordem da secção *Arranque*; indexar um URL pela consola e pesquisar na Web e na consola. Conferir também as chaves do `secrets.env` indicadas no README com o `secrets.env.example` e com o código | Tudo instala e arranca só com o README; a Web e a consola dão os mesmos resultados; sem chaves, o servidor Web avisa e esconde o botão do GitHub e a caixa da IA | Pass (02/12), depois de duas correções. 392 testes passam; os 3 avisos do servidor Web aparecem; indexar `https://docs.python.org/3/` pela consola deu 133 páginas nos 2 barrels, e "python" dá 129 resultados na Web e na consola. Encontrado: (1) o `QUEUE_SEED=https://www.uc.pt/` passou a responder HTTP 403 a pedidos que não venham de um browser (também no Mac, com 3 User-Agents), e o Googol arrancava com o índice vazio: passou a `https://docs.python.org/3/` (#80), e com ele o downloader indexou 105 páginas em 15 s sem nenhum URL escrito à mão; (2) o README não dizia como gerar o `WEB_SESSION_SECRET`: acrescentado. As chaves do GitHub, da IA e do HTTPS batem certo nos três sítios |
| W45 | Falha longa da Gateway vista pelo barrel e pelo downloader | Queue, Gateway, barrel e downloader verdadeiros, com portas e dados próprios e um site local; Gateway desligada 240 s e religada. 3 repetições, em Windows. O tempo conta desde que a Gateway volta a escutar até o barrel estar pronto na lista dela e até o downloader a dar como disponível | O barrel e o downloader voltam a falar com a Gateway poucos segundos depois de ela voltar | Pass (02/12), depois da correção (issue #66): barrel 2,0 a 6,9 s; downloader 2,9 a 3,1 s. Antes, com o mesmo teste: barrel 37 a 87 s; downloader 43 a 59 s |
| W46 | Falha longa da Queue vista pelo downloader | Como o W45, com a Queue desligada 240 s e religada | O downloader volta a pedir URLs poucos segundos depois de a Queue voltar | Pass (02/12), depois da correção (issue #66): 0,3 a 0,4 s. Antes: 44 a 71 s |
| W47 | Barrel que volta depois de uma falha longa, visto pelo downloader | Como o W45, com 2 barrels; o barrel 2 desligado 240 s e religado, com o downloader a indexar sempre no barrel 1. O tempo conta até à primeira página confirmada pelos 2 barrels | O downloader volta a guardar páginas nos 2 barrels poucos segundos depois de o barrel 2 voltar, sem URLs devolvidos à fila | Pass (02/12), depois da correção (issue #66): 0,6 a 0,9 s, sem nenhum `StorePage` por confirmar. Antes: 56 a 74 s, com o barrel 2 pronto na Gateway ao fim de 0,2 s; nesse intervalo nenhuma página era dada como indexada, e o mesmo URL voltou à fila 2 ou 3 vezes em cada repetição (a Queue desiste dele depois de 3) |
| W48 | Ensaio final em 2 máquinas verdadeiras: montagem e funcionalidades | Guião da issue #53, com o `dev` em `2ca6d26` e o estado limpo nas duas máquinas. Máquina 1 (Mac): Queue, Gateway, barrel 1, downloader e cliente de consola. Máquina 2 (Windows): barrel 2, servidor Web e browser. Ligadas pelo Tailscale, que passou os pacotes por um relay (cerca de 50 ms). Os pontos da checklist pela ordem: indexar pela Web e pela consola, indexação recursiva, pesquisa com vários termos, ordem por ligações recebidas, ligações para um resultado, páginas de 10, top 10, barrels ativos e tempos de resposta | O downloader indexa nos 2 barrels; a Web e a consola mostram os mesmos resultados; o painel atualiza-se sem recarregar | Pass (12/12, entre as 00:10 e cerca da 01:05): tudo como esperado, sem erros. Os 2 barrels com o mesmo índice (28 368 palavras). A duração da montagem não foi medida |
| W49 | GitHub e IA em 2 máquinas, em HTTPS | Servidor Web na máquina 2 com um certificado autoassinado com o IP do Tailscale; OAuth App com o *callback URL* nesse IP. No browser da máquina 2: indexar 5 ficheiros do GitHub (autorização na primeira vez) e ver a análise por IA de uma pesquisa, depois recarregar | O login volta à pesquisa e os 5 URLs entram no início da fila; a análise aparece depois dos resultados e, ao recarregar, vem da cache | Pass (12/12): como esperado, sem erros. Com o `openssl s_client`: TLS 1.3 (`TLS_AES_256_GCM_SHA384`), certificado com o IP do Tailscale no `subjectAltName`; o Chrome avisa por ser autoassinado |
| W50 | Falhas em 2 máquinas, vistas a partir da Web | Fechar o terminal de cada processo e voltar a ligá-lo: barrel 2, barrel 1, os 2 barrels, Gateway 4 minutos, Gateway a reiniciar com o cliente de consola a pesquisar, Queue, downloader a meio de um URL, servidor Web com a página aberta, separador do browser | Nenhum traceback nem página de erro do browser; mensagens claras enquanto o serviço está em baixo; tudo recupera sozinho | Pass (12/12): tudo como esperado, sem erros. A falha de internet (GitHub e IA em baixo) não foi testada em 2 máquinas: sem internet, o Tailscale também cai |
| W51 | Página num telemóvel verdadeiro | Telemóvel com a app do Tailscale, em `https://<IP do Tailscale da máquina 2>:8000`, depois de aceitar o aviso do certificado: ler as páginas, indexar e pesquisar, análise por IA, painel com uma pesquisa feita na consola, login do GitHub | Legível sem zoom nem deslocamento para os lados; todas as funcionalidades como no computador | Pass (12/12) em dois iPhones (iPhone 18 Pro e iPhone 13 Pro): tudo como esperado, incluindo o painel pelo `wss://` com o certificado autoassinado. Captura de ecrã guardada |
| W52 | Instalar e arrancar o ZIP de entrega em Python 3.10, o mínimo do README | ZIP feito com `git archive` (código, relatórios, README, `requirements.txt`, `.gitignore` e testes), numa pasta limpa: num contentor Docker `python:3.10-slim` e na VM Linux (Python 3.14). Seguir o README: `venv`, `pip install`, gerar o código gRPC, testes; depois a Queue, a Gateway, os 2 barrels, o downloader e o servidor Web; pesquisar `python` na Web e na consola | Instala e corre nas duas versões do Python | Pass (13/12), depois da correção. Antes, em 3.10, o `pip install` falhava: o `requirements.txt` pedia `fastapi>=0.165` e `uvicorn>=0.55`, que exigem Python 3.11. Com `fastapi>=0.162` e `uvicorn>=0.54`, o `pip` escolhe em 3.10 o FastAPI 0.162.5 e o uvicorn 0.54.0, e em 3.14 as versões mais recentes. Nas duas: 393 testes passam, os 2 barrels ficam prontos e o downloader indexa a partir do `QUEUE_SEED` (187 e 201 páginas em 40 s); "python" dá 180 resultados na Web e na consola em 3.10 (em 3.14, 195 e 196, com o downloader ainda a indexar entre os dois pedidos). Encontrado também: sem o `.gitignore` no ZIP, o teste `test_certificados_fora_do_git` falha, porque o lê |
