# Decisões técnicas e preparação da defesa

Registo das decisões à medida que o projeto avança. Para cada decisão: **o quê**, **porquê** e **que alternativa foi rejeitada**.
No fim serve de base ao relatório (≤1200 palavras) e às docstrings. Antes da defesa, cada um lê **tudo**, não só a sua parte.

**Regra:** quem toma uma decisão ou corrige um problema não óbvio acrescenta aqui uma linha no mesmo PR.

---

## Ficha 3 (base do projeto)

### Decisões

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| Fila de URLs em `queue.Queue` | É dinâmica e thread-safe por dentro, com `put` e `get` em FIFO | Array de tamanho fixo (pergunta 4) |
| Índice em `dict[str, set[str]]` | Não guarda URLs repetidos para a mesma palavra, e o `in` é O(1) | `dict[str, list]`: o `in` é O(n) e é preciso verificar duplicados à mão |
| Um `threading.Lock` à volta do índice e das estatísticas | O servidor gRPC atende cada pedido numa thread (`ThreadPoolExecutor(max_workers=10)`). "Ver se a palavra existe e depois criá-la" não é atómico | Sem lock: dois robots podem criar a mesma entrada ao mesmo tempo e uma das atualizações perde-se |
| `searchWord` copia o resultado com o lock | Um robot pode estar a acrescentar ao mesmo `set` enquanto ele é lido (`RuntimeError: Set changed size during iteration`) | Ler sem lock |
| `takeNext` com `get(timeout=1)` e URL vazio quando a fila está vazia | Com `get()` bloqueante, 10 robots à espera ocupam as 10 threads do servidor e nem o `putNew` do cliente é atendido (deadlock) | `get()` sem timeout |
| O robot envia cada palavra **distinta** uma vez por página (`set`) | Menos chamadas RPC por página. O ganho medido foi pequeno (1 robot, 25 s: 16 páginas contra 14), porque o tempo vai quase todo no download das páginas | Enviar todas as ocorrências |
| `urljoin(url, href)` nos links | Converte links relativos (`/governo`) em absolutos, tal como o `abs:href` do jsoup | `startswith('http')` sozinho, que deitava fora os links relativos |
| `requests.get(..., timeout=10)` | Uma página que não responde prenderia o robot para sempre | Sem timeout |
| Cliente separado do servidor (`client.py`) | Separação de responsabilidades: o `input()` no servidor bloqueava e misturava UI com lógica (passo 9) | Ciclo de `input()` dentro do servidor (passo 8) |

### Limitações conhecidas (o projeto resolve-as)

- **Não há registo de URLs visitados.** O mesmo URL volta à fila sempre que outra página aponta para ele, e é indexado outra vez. No projeto: conjunto de visitados ou filtro de Bloom.
- **Uma chamada RPC por palavra.** No projeto, o downloader envia a página inteira numa só mensagem (palavras, título, citação, links).
- **Se um robot falha a meio, o URL perde-se.** No projeto, a Queue tem a fila "em processamento" com timer, e o URL volta à fila se o timer expirar.
- **Tudo em memória e num único servidor.** Se o servidor cair, perde-se tudo. No projeto: Barrels replicados e com persistência.
- **`localhost:8183` fixo no código.** No projeto: ficheiros `.env` lidos com o `python-dotenv` (penalização de -10 se não correr em várias máquinas).

### Respostas às perguntas da ficha

- **P4. E se a fila de URLs tiver tamanho fixo?** Quando enche, ou se perdem URLs ou é preciso rejeitá-los. Também obriga a gerir índices à mão para ter o comportamento de FIFO. Uma estrutura dinâmica com `add` e `removeFirst` evita as duas coisas.
- **P7. O índice e a fila são thread-safe?** A `queue.Queue` é. O `dict` não, para operações compostas: cada operação isolada é atómica em CPython por causa do GIL, mas "verificar e depois inserir" são duas operações, e pode haver outra thread pelo meio. Daí o `Lock`.
- **Extra 1. Partições de rede?** O robot recebe `grpc.RpcError` e para. O URL que tinha retirado da fila perde-se, porque não há confirmação de que foi processado.
- **Extra 2. E se o Indexer falhar?** É um ponto único de falha, e o índice e a fila estão só em memória. Para ser tolerante a falhas: persistência, réplicas e failover. É exatamente a arquitetura do Googol (Barrels replicados e uma Gateway que repete o pedido noutro Barrel).
- **Extra 3. Como escalar para milhões de URLs?**
  - Mais downloaders em paralelo.
  - Enviar por página e não por palavra.
  - Usar *document ids* em vez de URLs completos.
  - Filtro de Bloom para os URLs visitados.
  - Partir o índice por palavra entre vários servidores (*sharding*).

---

## Googol (Meta 1)

*Preencher à medida que cada componente fica pronto.*

### `googol.proto` (contrato)

Decidido em conjunto a 27/10.

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| Os barrels **registam-se na Gateway** (`RegisterBarrel`), e os downloaders pedem a lista à Gateway (`GetBarrels`) | Um barrel novo ou que volta aparece sozinho, sem mudar a configuração dos outros | Lista fixa de barrels na configuração |
| A **Queue é um processo separado** (`UrlQueue`) | Fica isolada: a Gateway e os downloaders só a conhecem pelo contrato. É o que está no quadro da aula | Fila dentro da Gateway ou dos barrels (o enunciado permite) |
| **Uma chamada por página** (`StorePage` com URL, título, citação, palavras e links) | Mais barato (2 chamadas por página com 2 barrels, em vez de 1 por palavra) e atómico: o barrel tem a página toda ou não tem nada | `addToIndex(palavra, url)` como na ficha 3 |
| `StorePage` é **idempotente** | Se uma confirmação se perder, o downloader reenvia e não fica nada duplicado. É a base do multicast fiável (enviar a todos e repetir até cada um confirmar) | Detetar duplicados com números de sequência |
| **Recuperação só do que faltou** (alterado a 28/10, por indicação do professor): o barrel carrega o **seu** ficheiro (estado em t1), regista-se com `ready=false`, pede a um barrel pronto a lista de páginas (`ListPages`: URL e hash), pede só as que não tem ou que mudaram (`GetPages`) e regista-se com `ready=true` | O professor pediu que os barrels comuniquem para voltar ao mesmo estado, sem copiar o estado de outro barrel: só se transfere o intervalo t1 → t2. Comparar listas de URLs não depende dos relógios das máquinas. Registar antes de sincronizar garante que as páginas enviadas durante a recuperação também chegam. Um barrel novo faz o mesmo e recebe tudo, o que conta para o extra "novo barrel sincroniza-se com os existentes" | Cópia integral do estado de outro barrel (`GetSnapshot`, a primeira versão do contrato); pedir "tudo depois de t1" (exige relógios sincronizados entre máquinas) |
| O índice invertido e os backlinks são **reconstruídos a partir das páginas** | Basta persistir e sincronizar páginas; o resto deriva delas | Sincronizar as três estruturas em separado |
| **Estatísticas por stream gRPC** (`SubscribeStats`) | O enunciado proíbe o refresh, e é o equivalente gRPC do callback RMI (ficha 3, passo 11). O cliente não precisa de abrir uma porta | Polling (proibido); callback com o cliente como servidor gRPC |
| **Paginação sem estado** (`page` no `SearchRequest`) | Qualquer barrel responde a qualquer página, por isso o failover a meio da paginação funciona | `nextPage()` com estado guardado na Gateway ou no barrel |
| `PutUrls` aceita **vários URLs de uma vez** e uma flag `priority` | Todos os links de uma página numa só chamada; o pedido do cliente vai para o início da fila | Uma chamada por link |
| A Queue **ignora URLs já vistos** (exceto com `priority`) | Evita indexar a mesma página vezes sem fim (limitação da ficha 3) | Reindexar sempre |
| **Configuração em ficheiros `.env` com o `python-dotenv`**: `googol.env` partilhado e um `barrelN.env` por barrel, lidos pelo `config.py`; as variáveis de ambiente prevalecem | O professor indicou o `python-dotenv` como o equivalente em Python aos `.properties` que a checklist pede (-5). O que muda por instância fica num ficheiro próprio, e uma variável de ambiente muda um valor só numa execução | Leitor de `.properties` feito à mão; valores no código |

**Em aberto:**
- Quem normaliza os termos da pesquisa (minúsculas, sem stopwords): a Gateway ou o barrel?
- ~~Limite de tentativas no `FailUrl`~~: resolvido na Queue com `QUEUE_MAX_RETRIES` (ver abaixo).
- O top 10 das pesquisas perde-se se a Gateway reiniciar. Persistir?
- ~~**Se a Gateway reiniciar, perde o registo dos barrels.**~~ Resolvido: cada barrel repete o `RegisterBarrel` de 5 em 5 s, e a Gateway tira da lista os barrels que deixam de responder ao `GetStatus`.
- ~~Em que ponta da fila volta um URL~~ cujo timer expirou ou que recebeu `FailUrl`: resolvido a 29/10, os pedidos do utilizador voltam ao início e os outros ao fim (ver abaixo).
- **O que faz o downloader quando um barrel não responde.** Se usar `FailUrl`, um barrel em baixo bloqueia a indexação toda, porque nenhuma página chega a todos. Proposta: entregar a todos os barrels que a Gateway tem como ativos e deixar o barrel em baixo recuperar a página quando voltar (`ListPages` / `GetPages`).

### Queue · Downloaders · multicast fiável (Emerson)

**Queue** (`googol/queue_server.py`):

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| "Por processar" num `deque` e "em processamento" num `dict` URL → instante em que o timer expira | O `deque` tira e põe nas duas pontas em O(1): `popleft` para entregar, `appendleft` para a prioridade do utilizador. O `dict` encontra e remove um URL em O(1) no `AckUrl` | `queue.Queue` da ficha 3: não deixa pôr no início nem tirar do meio |
| Um só `threading.Lock` para todo o estado | O gRPC atende cada pedido numa thread, e as operações são compostas (ver se existe e depois acrescentar; tirar de uma fila e pôr na outra) | Um lock por estrutura: mais fácil de errar e criar um deadlock |
| Os timers são verificados no início de cada `TakeUrl` | Só interessa reaproveitar um URL quando há um downloader a pedir trabalho, por isso dispensa uma thread só para os timers | Thread que verifica os timers de X em X segundos |
| Os timers usam `time.monotonic()` | Não salta se o relógio do sistema for acertado (ex.: pela rede); com `time.time()`, um salto para a frente fazia expirar timers antes do tempo | `time.time()` |
| `TakeUrl` não bloqueia: com a fila vazia devolve logo um URL vazio | Na ficha 3, um `get()` bloqueante podia ocupar todas as threads do servidor | Esperar até haver um URL |
| Um URL que falha (`FailUrl`) ou expira volta à fila: **os pedidos do utilizador ao início, os outros ao fim** | O pedido do utilizador não perde a prioridade; um link do crawler que falha sempre não fica à frente dos outros. Os pedidos do utilizador ficam num conjunto (`requested`) até ao Ack ou à desistência. Se vários expiram ao mesmo tempo, voltam ao início pela ordem em que estavam | Todos ao fim (o pedido do utilizador ficava atrás de todo o crawl); todos ao início (um link problemático prendia logo outro downloader) |
| Limite de tentativas `QUEUE_MAX_RETRIES` (3): o URL volta à fila 3 vezes e à **4.ª falha** a Queue desiste dele. O `FailUrl` e o timer expirado contam da mesma forma (função `_fail`) | Sem limite, um URL que dá sempre erro (ex.: site em baixo) andava às voltas na fila para sempre. Continua em `seen`, por isso só volta se o utilizador o pedir | Sem limite |
| Um pedido do utilizador recomeça a contagem de falhas | O utilizador pediu-o explicitamente, por isso tem direito a todas as tentativas outra vez, mesmo que a Queue já tenha desistido dele | Manter a contagem antiga |
| Um URL em processamento nunca entra outra vez, nem com prioridade | Garante que cada URL está com um só downloader de cada vez (item da checklist) | Aceitar e arriscar dois downloaders na mesma página |
| O `AckUrl` também tira o URL da fila por processar | Se o timer expirou mas o downloader acabou a seguir, a página já está nos barrels e não é preciso processá-la outra vez | Processar outra vez |
| URLs normalizados: sem `#fragmento` e só http(s) | `pagina#a` e `pagina#b` são a mesma página; `mailto:` não se descarrega | Comparar os URLs tal como vêm |
| Estado só em memória | Mais simples, e a checklist não pede persistência da Queue | Gravar a fila em ficheiro (a considerar se houver tempo) |

**Testes da Queue** ([tests/test_queue.py](../tests/test_queue.py), 29/10, 41 testes, todos *pass*):

- *Servidor:* responde aos 4 RPCs pela rede.
- *`PutUrls`:* URL inicial; ordem de chegada; URLs já vistos e duplicados no mesmo pedido ignorados; normalização (`#fragmento`, espaços, `mailto:`, `javascript:`); prioridade no início pela ordem pedida, aceita um URL já visto e passa para o início um que já estava na fila; 8 threads com os mesmos 200 URLs sem duplicados.
- *`TakeUrl` e timers:* entrega pela ordem; fila vazia devolve URL vazio; o URL passa para "em processamento"; timer expirado volta e é entregue outra vez; timer por expirar não volta; URL em processamento não entra outra vez, nem com prioridade; 8 downloaders em paralelo com 300 URLs, cada um entregue uma só vez.
- *`AckUrl`, `FailUrl` e limite:* Ack tira o URL de vez (e da fila, se o timer tinha expirado); `FailUrl` devolve ao fim e conta a falha; Ack/Fail de um URL que não está em processamento são ignorados; desistência à 4.ª falha, pelo `FailUrl` e pelo timer; prioridade recomeça a contagem.
- *Pedidos do utilizador:* voltam ao início quando falham ou expiram, pela ordem em que estavam; deixam de o ser depois do Ack ou da desistência.
- Os grupos `PutUrls`, `TakeUrl` e Ack/Fail têm também um teste com um servidor gRPC verdadeiro.

### Barrels · Gateway · Cliente (Gonçalo)

**Estruturas do barrel** (indicadas pelo professor a 27/10):

| Estrutura | Chave → valor | Para quê |
|---|---|---|
| Índice invertido | palavra → conjunto de URLs | Pesquisa (interseção dos termos) |
| Páginas | URL → título e citação | Mostrar cada resultado |
| Ligações recebidas | URL → conjunto de URLs que apontam para ele | Ordenar por relevância e consultar as ligações de uma página |

O **tamanho do índice** nas estatísticas é o **número de palavras** do barrel (`index_size`), também por indicação do professor.

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| Só as páginas vão para o ficheiro (JSON); o índice e os backlinks são reconstruídos no arranque | Um só sítio com a verdade: o índice e os backlinks derivam das páginas | Gravar as três estruturas e mantê-las coerentes no disco |
| Gravar num ficheiro `.tmp` e depois `os.replace` | Se o barrel morrer a meio da escrita, o ficheiro antigo continua inteiro e o barrel recupera dele | Escrever por cima do ficheiro (um crash a meio deixa-o corrompido) |
| O `StorePage` de uma página que já existe tira primeiro a versão antiga do índice | Uma página indexada outra vez pode ter mudado; sem isto ficavam no índice palavras que já não estão nela | Só acrescentar |
| Empate no número de backlinks desempatado pelo URL (ordem alfabética) | Todos os barrels devolvem a mesma ordem, por isso a página 2 pedida a outro barrel (failover) continua a página 1 | Ordem do `set`, que pode mudar de barrel para barrel |
| O barrel passa os termos da pesquisa para minúsculas | As palavras chegam ao índice em minúsculas | — |
| O barrel repete o `RegisterBarrel` de 5 em 5 s (também espera pela Gateway se ela ainda não arrancou) | Sinal de vida, e uma Gateway que reiniciou volta a conhecer os barrels sozinha (checklist: "a gateway recupera de avarias internas") | Registo só no arranque: a Gateway perdia os barrels ao reiniciar |

**Gateway:**

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| Barrel escolhido à vez (round-robin), por ordem de id; se falhar, tenta o seguinte | Simples, espalha a carga por todos os barrels (checklist: balanceamento) e o mesmo ciclo faz o failover | Aleatório; escolher pelo tempo médio de resposta |
| Uma thread pede o `GetStatus` a cada barrel de 2 em 2 s; quem não responde sai da lista | Atualiza o tamanho do índice nas estatísticas e tira os barrels mortos da lista que os downloaders recebem. Como os barrels repetem o registo, um barrel que volte entra de novo sozinho | Esperar que uma pesquisa falhe para descobrir que o barrel morreu |
| `SubscribeStats` compara as estatísticas com as últimas enviadas e só envia se forem diferentes; um `threading.Condition` acorda os streams quando há uma pesquisa, um registo ou uma mudança no tamanho do índice | O cliente só recebe mensagens quando algo muda (o enunciado proíbe o refresh). O `wait(timeout=1)` serve só para ver se o cliente cancelou | Enviar de X em X segundos (seria refresh) |
| Só a página 0 de uma pesquisa conta para o top 10 | Ver a página 2 não é uma pesquisa nova | Contar todos os pedidos |
| `max_workers=20` no servidor | Cada cliente subscrito ocupa uma thread enquanto o stream está aberto. É o mesmo problema do `takeNext` bloqueante da ficha 3 | Ficar com 10 |
| Se a fila ou nenhum barrel responderem, a Gateway devolve `UNAVAILABLE` e o cliente repete | O pedido não se perde e a Gateway não fica presa | A Gateway repetir sozinha (o cliente ficava à espera sem saber de nada) |

**Cliente:**

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| Menu numerado (indexar, pesquisar, estatísticas, sair) | Há mais operações do que na ficha 3, onde bastava "começa por http" | Adivinhar a operação pelo texto escrito |
| Uma só função `call(rpc, pedido)` com retry: 10 tentativas, 2 s entre elas, `timeout=5` em cada pedido | Todos os pedidos têm o mesmo tratamento de falhas sem repetir código. Cerca de 20 s chegam para a Gateway reiniciar. Se mesmo assim falhar, avisa e volta ao menu, sem crash | Um `try/except` em cada pedido; repetir para sempre (o utilizador ficava preso) |
| Retry em qualquer `grpc.RpcError` | Cobre também o `UNAVAILABLE` da Gateway quando a fila ou os barrels estão em baixo. Repetir é seguro: o `StorePage` é idempotente e a Queue ignora URLs repetidos | Distinguir os códigos de erro |
| Os backlinks pedem-se pelo número do resultado (1 a 10) na lista da pesquisa | O enunciado sugere "uma opção associada a cada resultado"; não é preciso escrever o URL | Uma opção no menu que pede o URL |
| Uma opção inválida na paginação volta a perguntar sem novo pedido | Não pede a mesma página outra vez, e a pesquisa não conta duas vezes no top 10 | Voltar a pedir a página |
| Estatísticas: uma thread lê o stream e a principal espera pelo Enter (`input()`); o Enter faz `stream.cancel()` | O `input()` bloqueia, por isso o stream tem de ser lido noutra thread (como o `getUserInput` da ficha 3). O `cancel()` termina a subscrição na Gateway | Mostrar só uma vez (não seria em tempo real); refresh |
| Se o stream cair, a thread volta a subscrever de 2 em 2 s até o utilizador sair | A Gateway pode reiniciar enquanto o utilizador vê as estatísticas | Voltar ao menu com um erro |

---

## Perguntas e respostas para a defesa

A defesa é individual: cada um tem de saber responder a **todas**, não só às da sua parte. As respostas descrevem o desenho decidido. Quando a implementação mudar alguma coisa, a resposta é atualizada no mesmo PR. *(Em aberto)* marca o que ainda não decidimos.

### Arquitetura

- **Porque é que o cliente só fala com a Gateway?** Um único ponto de entrada esconde do cliente quantos barrels existem e onde estão. Assim a Gateway pode escolher o barrel, repetir o pedido noutro e medir os tempos de resposta sem o cliente saber.
- **Porque é que a Gateway não guarda o índice?** Para não ser um ponto único de falha dos dados. O índice vive nos barrels, que são réplicas com persistência própria. Se a Gateway reiniciar, não se perde nenhuma página.
- **Porque é que a Queue é um processo separado?** Fica isolada atrás do serviço `UrlQueue`: a Gateway e os downloaders não sabem como está implementada. Pode ser reiniciada ou mudada de máquina sem mexer nos outros. É o desenho do quadro da aula.
- **Como é que o sistema corre em várias máquinas?** Não há endereços no código. Os servidores fazem bind a `0.0.0.0`, e os endereços estão nos ficheiros `.env` (`googol.env` e um `barrelN.env` por barrel), lidos pelo `config.py`. Os barrels anunciam o seu `host:port` no `RegisterBarrel`, por isso ninguém precisa de os ter na configuração.

### Gateway e RPC

- **O que é o `.proto` e o que se gera a partir dele?** É o contrato entre os componentes: os serviços, os métodos e as mensagens. O `grpc_tools.protoc` gera o `googol_pb2.py` (as classes das mensagens) e o `googol_pb2_grpc.py` (a classe base `...Servicer`, que o servidor implementa, e o `...Stub`, que o cliente usa para chamar os métodos remotos como se fossem locais). O código gerado não vai para o repositório: cada um gera-o.
- **Como é que a Gateway escolhe o barrel?** Entre os que estão registados com `ready=true`, à vez (*round-robin*) por ordem de id, para distribuir a carga. Cada pesquisa começa no barrel seguinte, e se esse falhar tenta o próximo. Um barrel com `ready=false` ainda está a recuperar e daria resultados incompletos.
- **E se o barrel falhar a meio de uma pesquisa?** A chamada termina com `grpc.RpcError` (`UNAVAILABLE`, ou `DEADLINE_EXCEEDED`, porque cada chamada tem timeout). A Gateway repete o pedido noutro barrel pronto, e o cliente não chega a ver o erro. Só recebe um erro se todos falharem.
- **Como é que a Gateway sabe que um barrel morreu?** Uma thread da Gateway pede o `GetStatus` a cada barrel de 2 em 2 s (o mesmo pedido dá o tamanho do índice para as estatísticas), e quem não responde sai da lista. Como os barrels repetem o `RegisterBarrel` de 5 em 5 s, um barrel que volte entra de novo sozinho.
- **Porque é que a paginação não tem estado?** A página pedida vai em cada `SearchRequest`. Assim qualquer barrel responde a qualquer página, e o failover funciona a meio da paginação: se o barrel que deu a página 1 morrer, outro dá a página 2.
- **Porque é que as estatísticas são por stream e não por refresh?** O enunciado proíbe o refresh periódico. O `SubscribeStats` é um *server streaming RPC*: o cliente chama-o uma vez, a ligação fica aberta, e a Gateway só envia uma mensagem quando algo muda. É o equivalente gRPC de um callback RMI, com a vantagem de o cliente não ter de ser servidor nem abrir uma porta. Cancelar o stream termina a subscrição.
- **Porque é que o top 10 é calculado na Gateway?** É o único sítio por onde passam todas as pesquisas. Limitação: está só em memória e perde-se se a Gateway reiniciar *(em aberto)*.
- **O que acontece se a Gateway falhar?** O cliente repete o pedido até ela voltar. O índice não se perde, porque está nos barrels. Os barrels repetem o `RegisterBarrel` de 5 em 5 s, por isso uma Gateway reiniciada volta a conhecê-los sozinha.
- **Como é que o cliente faz retry?** Todos os pedidos passam pela função `call(rpc, pedido)`, que recebe o método do stub como argumento (ex.: `gateway.Search`). Se der `grpc.RpcError`, espera 2 s e repete, até 10 vezes; depois avisa e volta ao menu. Nas estatísticas, a thread que lê o stream volta a subscrever se a ligação cair.
- **Porque é que o cliente usa uma thread nas estatísticas?** O `input()` que espera pelo Enter bloqueia o programa. As mensagens do stream são lidas noutra thread, ao mesmo tempo. O Enter levanta um `threading.Event` (para a thread saber que é para parar) e faz `stream.cancel()`, o que termina a subscrição na Gateway.

### Queue e Downloaders

- **Como garantem que cada URL é processado por um só downloader?** O `TakeUrl` tira o URL de "por processar" e põe-no em "em processamento" numa só operação, protegida por lock. Dois downloaders nunca recebem o mesmo URL.
- **O que acontece se um downloader morrer a meio de uma página?** O URL fica em "em processamento" até o timer expirar e depois volta à fila, onde outro downloader o apanha. Se o downloader detetar o erro (por exemplo, um 404 ou um timeout no download), chama `FailUrl` e o URL volta logo, sem esperar pelo timer.
- **O URL volta para o início ou para o fim da fila?** Depende de quem o pediu. Os pedidos do utilizador voltam ao início, para não perderem a prioridade; a Queue sabe quais são porque os guarda num conjunto (`requested`) desde o `PutUrls` com `priority=true` até ao Ack. Os links encontrados pelos downloaders voltam ao fim, para um URL problemático não voltar logo a prender outro downloader.
- **Quantas vezes tenta um URL?** Volta à fila até `QUEUE_MAX_RETRIES` vezes (3 por omissão); à 4.ª falha, a Queue desiste e regista-o no log. O `FailUrl` e o timer expirado contam da mesma forma. O URL continua nos já vistos, por isso só volta se o utilizador o pedir, e aí a contagem recomeça.
- **E se o timer expirar mas o downloader só estava lento?** O URL volta à fila. Se o downloader lento acabar e fizer `AckUrl` antes de outro o apanhar, a Queue tira-o da fila e não é processado outra vez. Se outro downloader já o apanhou, a página é processada duas vezes, mas o resultado é o mesmo, porque o `StorePage` é idempotente. Para isto ser raro, o timer (`QUEUE_TIMEOUT`) tem de ser maior do que o tempo máximo de processamento de uma página (o timeout do download mais o envio aos barrels).
- **Porque é que usaram `deque` e não `queue.Queue`, como na ficha 3?** A `queue.Queue` só tira de uma ponta e põe na outra. A Queue precisa de pôr no início (pedidos do utilizador), tirar do meio (um URL pedido que já estava na fila) e fazer operações compostas entre as duas filas, que precisam do nosso próprio lock de qualquer forma. O `deque` faz `popleft`, `append` e `appendleft` em O(1).
- **Como é que os timers expiram sem uma thread própria?** No início de cada `TakeUrl`, a Queue percorre "em processamento" e devolve à fila os URLs cujo instante de expiração já passou. Só interessa reaproveitar um URL quando um downloader pede trabalho, por isso não é preciso verificar antes. O instante vem do `time.monotonic()`, que não salta se o relógio do sistema for acertado.
- **Porque é que a Queue ignora URLs já vistos?** Sem isso, o mesmo URL volta à fila sempre que outra página aponta para ele, e é indexado vezes sem fim (o problema da ficha 3). A exceção são os pedidos do cliente (`priority=true`), que reindexam a página. Limitação: uma página que muda só é atualizada se o cliente voltar a pedi-la.

### Multicast fiável e barrels

- **Como funciona o multicast fiável?** O downloader pede à Gateway a lista de barrels (`GetBarrels`) e chama `StorePage` em **todos**, incluindo os que estão a recuperar (`ready=false`). Repete o envio a cada barrel até ter confirmação, e só depois confirma o URL à Queue (`AckUrl`). Garantia: ou a página chegou a todos, ou o URL volta à fila e é processado outra vez.
- **E se um barrel falhar a meio de um multicast?** A página chegou ao barrel 1 mas não ao 2. O downloader repete o envio ao 2. Se o 1 a receber outra vez não faz mal, porque o `StorePage` é idempotente. Se o 2 estiver mesmo em baixo, recupera a página quando voltar, pelo `ListPages` / `GetPages`. *(Em aberto: o downloader não pode ficar à espera de um barrel morto para sempre.)*
- **Porque é que o `StorePage` é idempotente e porque é que isso importa?** O barrel guarda a página pelo URL, e as palavras e os links em conjuntos: guardar a mesma página duas vezes deixa o mesmo estado. Por isso, se uma confirmação se perder, o downloader reenvia sem criar duplicados. É o que permite repetir até ter confirmação, a base do multicast fiável.
- **Porque é que se envia a página inteira e não palavra a palavra?** Fica mais barato: 2 chamadas por página com 2 barrels, em vez de uma por palavra, como na ficha 3. E é atómico: o barrel fica com a página toda ou com nada.
- **Como é que os barrels ficam iguais se não partilham ficheiros?** Recebem todos as mesmas páginas (multicast para todos), derivam delas o índice invertido e os backlinks da mesma forma, e um barrel que perdeu páginas recupera-as dos outros.

### Recuperação de um barrel

- **Como é que um barrel que volta recupera o estado?** Carrega o **seu** ficheiro, com o estado do momento em que morreu (t1), e regista-se com `ready=false`. Pede a um barrel pronto a lista das páginas, só com o URL e o hash de cada uma (`ListPages`), compara-a com a sua e pede só as que não tem ou que mudaram (`GetPages`). No fim regista-se com `ready=true`. Só se transfere o que perdeu entre t1 e t2.
- **Porque é que se regista antes de sincronizar?** Se sincronizasse primeiro, as páginas indexadas entre o fim da sincronização e o registo não lhe chegavam, porque os downloaders ainda não sabiam que ele existia. Registando primeiro, recebe as páginas novas enquanto recupera as antigas. Pode receber alguma em duplicado, mas o `StorePage` é idempotente.
- **Porque é que compara listas em vez de pedir "tudo o que mudou depois de t1"?** Pedir por tempo obriga a relógios sincronizados entre máquinas diferentes, o que não está garantido. Comparar listas de URLs e hashes não depende dos relógios.
- **Para que serve o hash no `PageDigest`?** Para saber se uma página que os dois barrels têm é igual nos dois. Se foi reindexada e mudou, o hash é diferente e o barrel pede-a outra vez. Todos os barrels calculam o hash da mesma forma (título, citação, palavras e links ordenados).
- **E um barrel novo, sem ficheiro?** Faz o mesmo: como não tem nenhuma página, pede todas. É o extra "um barrel novo sincroniza-se com os existentes".

---

## Testes da ficha 3

*Os testes do Googol estão na tabela do [relatório](relatorio.md#5-testes).*

| # | Teste | Como | Resultado esperado | Pass/Fail |
|---|---|---|---|---|
| F1 | Ficha 3: indexar e pesquisar | 1 servidor + 1 robot durante 25 s, pesquisar "universidade" | Devolve URLs da UC | Pass (26/10): 14 páginas, 13 URLs |
| F2 | Ficha 3: vários robots em simultâneo | 1 servidor + 2 robots durante 25 s | As páginas são divididas entre os robots, sem erros de concorrência, e as estatísticas aparecem a cada 10 pedidos | Pass (26/10): 14 + 12 páginas, 0,9 s/página |
| F3 | Ficha 3: página que falha | Robot recebe um URL com 403/503 | Regista o erro e passa ao URL seguinte | Pass (26/10) |
