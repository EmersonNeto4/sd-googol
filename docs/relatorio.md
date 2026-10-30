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
- *Barrel falha durante a indexação:* ver a secção 3.
- *Gateway falha:* o cliente repete o pedido até a Gateway voltar. Cada barrel repete o `RegisterBarrel` de 5 em 5 segundos, por isso uma Gateway que reinicia volta a conhecer os barrels sozinha, sem guardar nada em disco.

## 3. Replicação e multicast fiável

<!-- No relatório final: ~300 palavras. Protocolo de envio para os barrels, garantia de que ficam iguais, recuperação. -->

Os barrels têm de ter exatamente a mesma informação, mesmo com avarias de omissão.

**Envio (multicast fiável sobre gRPC):** antes de cada URL, o downloader pede à Gateway a lista de barrels registados (`GetBarrels`), prontos ou a recuperar. Depois de processar a página, chama `StorePage` em **todos**, com a página inteira numa só mensagem: uma chamada por barrel em vez de uma por palavra, e o barrel fica com a página toda ou com nada. Os barrels a recuperar (`ready=false`) também recebem, para não perderem as páginas novas. Cada envio tem timeout e é repetido até `DOWNLOADER_STORE_RETRIES` vezes; com `wait_for_ready`, cada tentativa espera que o barrel aceite a ligação, o que dá tempo a um barrel a reiniciar. Só quando **todos** confirmam é que o downloader põe os links na fila e confirma o URL (`AckUrl`): o Ack quer sempre dizer "a página está em todos os barrels". Se algum não confirmar, usa `FailUrl` e o URL volta à fila. Entretanto a Gateway tira o barrel morto da lista (deixa de responder ao `GetStatus`, verificado de 2 em 2 s), por isso da próxima vez a página vai só para os vivos e a indexação continua (T20). O barrel que saiu recupera as páginas que perdeu quando voltar.

**Sem duplicados:** o `StorePage` é idempotente. Guardar a mesma página duas vezes deixa o mesmo estado, por isso repetir um envio cuja confirmação se perdeu é seguro.

[RASCUNHO] **Recuperação de um barrel:** o barrel que volta não copia o estado de outro: recupera só o que perdeu. Ao arrancar, carrega o seu próprio ficheiro, com o estado do momento em que falhou, e regista-se na Gateway com `ready=false`. A partir daí recebe as páginas novas dos downloaders, mas ainda não responde a pesquisas. Depois pede a um barrel pronto a lista das suas páginas, só com o URL e um hash do conteúdo (`ListPages`), compara-a com a sua e pede apenas as que lhe faltam ou mudaram (`GetPages`). No fim regista-se com `ready=true`. Comparar listas não depende dos relógios das máquinas, e registar antes de sincronizar garante que nenhuma página enviada durante a recuperação se perde. Um barrel novo faz o mesmo e recebe todas as páginas.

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
| T11 | Recuperação de um barrel | Desligar um barrel, indexar mais páginas, voltar a ligá-lo | Fica com o mesmo estado que o outro | — |
| T12 | Balanceamento de carga | Várias pesquisas seguidas | São distribuídas pelos barrels | Pass (29/10) |
| T13 | Downloaders em paralelo | 2 downloaders ao mesmo tempo | Processam URLs diferentes | Pass (30/10): em 25 s, 8 páginas cada um |
| T14 | Cada URL num só downloader | Registos dos 2 downloaders | Nenhum URL processado duas vezes | Pass (30/10): 0 URLs em comum entre os 2 e 0 repetidos dentro de cada um |
| T15 | Downloader falha a meio | Desligar um downloader durante uma página | O URL volta à fila e outro processa-o | Pass (30/10): servidor HTTP local que demora 5 s, `QUEUE_TIMEOUT=8`. O downloader 1 apanha o URL e é morto a meio do download; 8 s depois a Queue regista "timer expirou", entrega o URL ao downloader 2 e este indexa-o |
| T16 | Gateway falha | Reiniciar a Gateway com um cliente ligado | O cliente faz retry e continua | Pass (29/10) |
| T17 | Várias máquinas | Configuração da defesa em 2 máquinas | Tudo funciona entre máquinas | — |
| T18 | Estado limpo | Apagar os dados e arrancar | Barrels e fila começam vazios | Pass (30/10): sem apagar, um reinício mantém as 4 páginas nos 2 barrels. Depois de apagar `googol/data/`: 0 páginas nos 2, a pesquisa antiga dá 0, a fila só tem a seed e o mesmo URL volta a poder ser indexado |
| T19 | Testes unitários da Queue | `python -m pytest tests/test_queue.py`: 41 testes (prioridade, URLs já vistos, timers, `AckUrl`/`FailUrl`, limite de tentativas, 8 downloaders em paralelo com 300 URLs). A 30/10 os 6 casos do `normalize` passaram para o T21: ficam 35 | Todos passam; nenhum URL entregue duas vezes | Pass (29/10; 30/10) |
| T20 | Barrel falha durante a indexação | Desligar o barrel 2 com um downloader a trabalhar | A Gateway tira-o da lista e a indexação continua no barrel 1, sem crashes | Pass (30/10): depois de o barrel 2 cair, o downloader indexou 4 páginas "em 1 barrel(s)"; o barrel 1 passou de 29 para 33 páginas. O `FailUrl` com um barrel que não confirma é coberto no T22 |
| T21 | Testes unitários do parsing | `python -m pytest tests/test_parsing.py`: 46 testes (normalização de URLs, palavras e stopwords, NFC, título, citação, links, `<base href>`, link malformado, UTF-8 e ISO-8859-1, conteúdo estragado) | Todos passam | Pass (30/10) |
| T22 | Testes unitários dos downloaders | `python -m pytest tests/test_downloader.py`: 36 testes com uma Queue verdadeira e uma Gateway e barrels falsos por gRPC (erros HTTP e de rede, PDF, Queue e Gateway em baixo, sem barrels, multicast para 2 barrels, barrel que falha e recupera, barrel que nunca confirma, barrel em baixo, repetição idempotente) | Todos passam; o Ack só acontece com a página em todos os barrels | Pass (30/10) |
| T23 | Termos da pesquisa limpos como o índice | Pesquisar pela Gateway `universidade de coimbra`, `Coimbra,`, `informática` em NFD, `de the` e `...` | Os 3 primeiros encontram a página; os 2 últimos dão 0 resultados e não entram no top 10 | Pass (30/10) |

## 6. Limitações conhecidas

<!-- No relatório final: ~80 palavras. Rever no fim: tirar o que tiver sido resolvido. -->

[RASCUNHO]

- O top 10 das pesquisas está só em memória na Gateway e perde-se se ela reiniciar.
- A UrlQueue não é replicada: enquanto está em baixo, a indexação para, mas as pesquisas continuam. O seu estado é só em memória: se reiniciar, a fila recomeça pelo `QUEUE_SEED` (as páginas já indexadas continuam nos barrels).
- Os URLs já vistos não são revisitados: uma página que muda só é atualizada se o utilizador pedir para a indexar outra vez.
- Na recuperação, a lista de páginas (URL e hash) é enviada inteira, por isso o custo cresce com o tamanho do índice.
- As listas do stopwords-iso são muito abrangentes: palavras com conteúdo como "sistema", "grupo" ou "computer" não entram no índice e não se podem pesquisar.
- Um barrel vivo que falhe sempre o `StorePage` (ex.: disco cheio) continua na lista da Gateway e para a indexação: todos os URLs dão `FailUrl`. Preferimos isto a ter barrels diferentes sem ninguém saber.
- O downloader envia aos barrels um de cada vez: com muitos barrels, ou com um barrel lento, o envio em paralelo seria mais rápido.
