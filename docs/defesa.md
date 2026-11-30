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
- ~~Quem normaliza os termos da pesquisa?~~ Resolvido a 30/10: a Gateway, com o `parsing.tokenize` (ver a tabela da Gateway).
- ~~Limite de tentativas no `FailUrl`~~: resolvido na Queue com `QUEUE_MAX_RETRIES` (ver abaixo).
- ~~O top 10 das pesquisas perde-se se a Gateway reiniciar. Persistir?~~ Resolvido a 31/10: não. O professor indicou que só os barrels guardam dados em disco ou base de dados. Guardar estes valores através dos barrels seria, no máximo, um extra, e ele não vê necessidade disso. O PR #33, que os gravava num ficheiro da Gateway, foi fechado sem merge. Fica como limitação.
- ~~**Se a Gateway reiniciar, perde o registo dos barrels.**~~ Resolvido: cada barrel repete o `RegisterBarrel` de 5 em 5 s, e a Gateway tira da lista os barrels que deixam de responder ao `GetStatus`.
- ~~Em que ponta da fila volta um URL~~ cujo timer expirou ou que recebeu `FailUrl`: resolvido a 29/10, os pedidos do utilizador voltam ao início e os outros ao fim (ver abaixo).
- ~~**O que faz o downloader quando um barrel não responde.**~~ Resolvido a 30/10: repete o `StorePage` até `DOWNLOADER_STORE_RETRIES` vezes e, se o barrel continuar sem confirmar, faz `FailUrl`. O URL volta à fila e, da próxima vez, a lista da Gateway já não tem o barrel morto (a Gateway tira-o em ~2 s), por isso a indexação continua com os outros. O barrel que saiu recupera as páginas quando voltar (`ListPages` / `GetPages`). A proposta antiga ("entregar aos que respondem e fazer Ack") foi rejeitada: o Ack dizia que a página estava em todos os barrels sem estar (ver "Downloaders" abaixo).
- ~~**Um barrel retirado da lista volta pronto sem as páginas que perdeu.**~~ Resolvido a 30/10 (opção A, combinada entre os dois): se um barrel não responde durante uns segundos sem o processo morrer, a Gateway tira-o da lista e as páginas desse intervalo só vão para os outros. Como o ciclo de registo continuava a enviar `ready=true`, ele voltava pronto e incompleto (o Gonçalo reproduziu-o com `SIGSTOP`). Agora, antes de cada `RegisterBarrel(ready=true)`, o barrel compara-se com um barrel pronto e copia as páginas em falta (ver "Recuperação dos barrels" abaixo).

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
| URLs normalizados: sem `#fragmento` e só http(s). A função (`normalize_url`) está no `parsing.py`, partilhada com os downloaders | `pagina#a` e `pagina#b` são a mesma página; `mailto:` não se descarrega. A Queue e os downloaders normalizam da mesma forma | Comparar os URLs tal como vêm |
| Estado só em memória | Mais simples, e a checklist não pede persistência da Queue | Gravar a fila em ficheiro (a considerar se houver tempo) |

**Testes da Queue** ([tests/test_queue.py](../tests/test_queue.py), 29/10, 41 testes, todos *pass*):

- *Servidor:* responde aos 4 RPCs pela rede.
- *`PutUrls`:* URL inicial; ordem de chegada; URLs já vistos e duplicados no mesmo pedido ignorados; normalização (`#fragmento`, espaços, `mailto:`, `javascript:`); prioridade no início pela ordem pedida, aceita um URL já visto e passa para o início um que já estava na fila; 8 threads com os mesmos 200 URLs sem duplicados.
- *`TakeUrl` e timers:* entrega pela ordem; fila vazia devolve URL vazio; o URL passa para "em processamento"; timer expirado volta e é entregue outra vez; timer por expirar não volta; URL em processamento não entra outra vez, nem com prioridade; 8 downloaders em paralelo com 300 URLs, cada um entregue uma só vez.
- *`AckUrl`, `FailUrl` e limite:* Ack tira o URL de vez (e da fila, se o timer tinha expirado); `FailUrl` devolve ao fim e conta a falha; Ack/Fail de um URL que não está em processamento são ignorados; desistência à 4.ª falha, pelo `FailUrl` e pelo timer; prioridade recomeça a contagem.
- *Pedidos do utilizador:* voltam ao início quando falham ou expiram, pela ordem em que estavam; deixam de o ser depois do Ack ou da desistência.
- Os grupos `PutUrls`, `TakeUrl` e Ack/Fail têm também um teste com um servidor gRPC verdadeiro.
- A 30/10 os 6 casos do `normalize` passaram para o `test_parsing.py`, com a função: ficam 35 testes da Queue.

**Parsing** (`googol/parsing.py`, partilhado; 30/10):

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| Stopwords do **stopwords-iso**, português e inglês, em ficheiros no repositório (`googol/stopwords/`, com a fonte e a licença MIT) | É o repositório indicado pelo professor. Ficheiros no repositório não precisam de internet nem de pacotes extra para arrancar | NLTK (pacote grande e um download à parte das listas); listas do Snowball (mais pequenas e só com palavras funcionais, mas não são as indicadas) |
| Uma palavra é `[^\W_]+`: letras (com acentos) ou algarismos; minúsculas; sem palavras de 1 letra; cada palavra uma só vez, pela ordem em que aparece | Tira a pontuação sem uma lista de sinais à mão. Os hífenes e os apóstrofos separam ("d'água" dá "água"). Ao barrel só interessa se a palavra está na página, e a ordem fixa dá sempre o mesmo resultado | `text.split()` (deixava "coimbra," com a vírgula); `\w+` (o `_` contava como letra) |
| Unicode na forma **NFC** antes de tudo | Algumas páginas escrevem "é" como "e" + acento à parte. Sem NFC, o "café" dessas páginas não batia certo com o "café" pesquisado | Ignorar (falhas invisíveis na pesquisa) |
| As stopwords são lidas por uma função (`load_stopwords`) chamada no arranque, não no `import` | O downloader avisa e sai de forma limpa se faltar um ficheiro; os testes passam um conjunto pequeno | Ler no `import` (um ficheiro em falta rebentava com um traceback) |
| O BeautifulSoup recebe os **bytes** (`response.content`) | O BeautifulSoup descobre a codificação pelo `<meta charset>` da página. O `response.text` usa só o cabeçalho HTTP e, sem `charset`, assume ISO-8859-1, o que estraga os acentos de uma página em UTF-8 | `response.text` |
| Tira `script`, `style` e `noscript` antes de ler o texto | O conteúdo deles não é texto da página (código, CSS) | Indexar tudo |
| Título: o `<title>`, ou o URL se não houver | Um resultado da pesquisa precisa sempre de um título | Título vazio |
| Citação: a `meta description`; senão o primeiro `<p>` com texto; senão o início do texto. Cortada em ~200 caracteres no fim de uma palavra, com "…" | A description é o resumo escrito pelo autor. O último recurso evita resultados sem citação. As palavras da description também entram no índice, porque aparecem na citação | Sempre o primeiro parágrafo (muitas vezes é um menu ou um aviso de cookies) |
| Links: `urljoin` a partir do URL final (depois dos redirecionamentos) ou do `<base href>`, normalizados, sem repetidos e **sem a própria página** | Links relativos ficam absolutos e iguais aos da Queue. Um link para si mesma (ex.: `#topo`) contava como backlink e fazia a página subir na ordenação | Contar os links para si mesma |
| Um `href` malformado (ex.: `http://[abc`) é ignorado | O `urljoin` lança `ValueError`; uma página com um link estragado não pode parar o downloader | Deixar a exceção subir |
| As regras do parsing (regex, listas, tags, tamanho da citação) são **constantes no código**, não chaves do `.env` | O `.env` é para o que muda com a instalação (endereços, portas, timeouts). As regras do parsing têm de ser iguais em todos os processos: um downloader com outra regex ou outras stopwords punha no índice palavras que a pesquisa nunca encontra, sem dar erro | Pôr no `.env` (cada máquina podia ter um valor diferente) |

**Downloaders** (`googol/downloader.py`; 30/10):

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| Um URL de cada vez por processo; vários downloaders = vários processos (`python downloader.py` várias vezes) | Simples de explicar e de testar. A Queue já garante que cada URL vai para um só downloader, e os processos podem estar em máquinas diferentes | Threads dentro de um downloader |
| **Antes do `TakeUrl`, pede a lista de barrels à Gateway** (`GetBarrels`); sem barrels, ou com a Gateway em baixo, não tira nenhum URL e espera | Sem barrels, a página não pode ser guardada: tirar o URL só gastava as tentativas dele. A lista é pedida para cada URL, por isso está sempre atualizada | Pedir a lista uma vez no arranque (não via barrels novos nem a saída dos mortos) |
| Download com `stream=True` e `raise_for_status()`; só `text/html` e `application/xhtml+xml` são indexados | Com `stream=True` lê primeiro os cabeçalhos: um PDF de 200 MB nunca é descarregado. O `raise_for_status` faz de um 4xx/5xx uma exceção, e todos os erros de download ficam num só `except requests.RequestException` | Descarregar tudo e ver o tipo depois |
| Erro HTTP, timeout ou falha de rede → `FailUrl`; página que não é HTML → `AckUrl` sem indexar | Um erro pode ser temporário (um 503 visto no teste a sério), por isso o URL volta à fila; o limite da Queue trata dos permanentes. Um PDF nunca vai passar a ser HTML, por isso não vale a pena repetir | `AckUrl` em todos os erros (perdia páginas com falhas temporárias) |
| A página é guardada e confirmada com o URL que veio da Queue, mas os links partem do URL final | O `AckUrl` tem de usar o URL que a Queue tem em processamento. Os links relativos de uma página redirecionada são relativos ao URL novo | Guardar com o URL final (o Ack não batia certo) |
| **Multicast fiável:** `StorePage` em **todos** os barrels do `GetBarrels`, incluindo os `ready=false`; cada envio com timeout e até `DOWNLOADER_STORE_RETRIES` repetições (4 tentativas com o valor 3); se algum não confirmar → `FailUrl` e **sem** `PutUrls`; o `AckUrl` só depois de todos confirmarem | O Ack passa a querer dizer "a página está em todos os barrels". Os que confirmaram recebem-na outra vez quando o URL voltar, sem mudar nada (o `StorePage` é idempotente). Um barrel a recuperar não pode perder as páginas novas. Os links só entram quando a página está guardada | Ack com os barrels que responderam (o Ack mentia, e o barrel ficava sem a página até à recuperação) |
| `wait_for_ready=True` no `StorePage` | Sem isto, o gRPC falha logo com um barrel em baixo, e as 4 tentativas aconteciam no mesmo milissegundo. Assim cada tentativa espera até ao timeout que o barrel aceite a ligação, o que dá tempo a um barrel a reiniciar | Repetir logo, sem esperar |
| Envio aos barrels um de cada vez | Com 2 ou 3 barrels a diferença é pequena e o código é mais simples de explicar | Envio em paralelo com threads (mais rápido com muitos barrels ou com um barrel lento) |
| Um stub gRPC por endereço de barrel, guardado num `dict` | O canal é reaproveitado entre URLs, em vez de abrir uma ligação nova por página | Criar o stub para cada página |
| Queue ou Gateway em baixo: espera `DOWNLOADER_IDLE_WAIT` e tenta outra vez; só avisa no log quando o serviço cai e quando volta | Nunca termina por causa de outro componente (checklist: sem crashes). Avisar a cada tentativa enchia o log com uma linha por segundo | Terminar; avisar sempre |
| Se a Queue cair a meio de um URL, ou houver uma exceção inesperada, regista no log e passa ao seguinte, sem `AckUrl` | O URL fica "em processamento" e o timer da Queue devolve-o; o limite de tentativas impede que ande às voltas | Deixar a exceção parar o downloader |
| Logs com o PID (`[downloader 32060]`) | Distingue os vários downloaders na mesma máquina, o que foi preciso para o T14 | Sem identificação |

**Testes do parsing e dos downloaders** (30/10, todos *pass*):

- [tests/test_parsing.py](../tests/test_parsing.py), 46 testes: `normalize_url` (8 casos); `tokenize` (minúsculas e acentos, pontuação, hífenes e apóstrofos, 1 letra, stopwords, repetidas, números, `_`, NFC, texto vazio); listas verdadeiras (PT e EN, minúsculas, frase verdadeira, ficheiro em falta); `shorten`; `parse_page` (título, sem título, `script`/`style`/`noscript`, palavras entre elementos, citação pela description, pelo parágrafo e pelo texto, citação comprida, links relativos/repetidos/`mailto:`, link para si mesma, `<base href>`, link malformado, UTF-8 e ISO-8859-1, conteúdo vazio ou estragado).
- [tests/test_downloader.py](../tests/test_downloader.py), 36 testes, com uma Queue verdadeira e uma Gateway e barrels falsos por gRPC; a internet é falsa (`requests.get` substituído). Ciclo normal (links para a fila e Ack, parâmetros do pedido, links já vistos, tipos HTML, redirecionamento); falhas do download (404/500/503, timeout, rede, redirecionamentos, URL inválido, desistência ao fim de 4 tentativas, PDF sem descarregar o corpo); Queue em baixo e a cair a meio; erro inesperado no parsing; sem barrels e Gateway em baixo (o URL não sai da fila); multicast (2 barrels, `ready=false`, barrel que falha 3 vezes e confirma, barrel que nunca confirma, barrel em baixo, repetição idempotente, lista pedida para cada URL, canal reaproveitado, páginas não indexadas não vão para os barrels).
- Testes a sério com todos os componentes: T8, T13, T14, T15 e T20 na tabela do relatório.

**Recuperação dos barrels** (`googol/barrel.py`; 30/10, opção A combinada com o Gonçalo, que autorizou mexer no ciclo de registo):

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| Hash de cada página: **SHA-256** de um JSON com título, citação, palavras e links **ordenados** (`sort_keys`, sem espaços) | Tem de dar o mesmo valor em todos os barrels e máquinas. O `hash()` do Python muda de processo para processo (`PYTHONHASHSEED`). No barrel as palavras e os links são conjuntos, por isso a ordem não pode mudar o hash. Um teste fixa o valor de uma página de exemplo | `hash()` do Python; hash do JSON sem ordenar |
| Os hashes ficam num `dict` (`self.hashes`), atualizado no `add_page` e no `remove_page` e reconstruído ao carregar o ficheiro | Com a comparação de 5 em 5 s, recalcular todos os hashes em cada `ListPages` seria desperdício | Calcular no `ListPages` |
| `ListPages` e `GetPages` copiam o que precisam com o lock e enviam o stream sem ele | O envio pela rede pode demorar, e o barrel tem de continuar a aceitar páginas e pesquisas. Sem a cópia, um `StorePage` a meio dava `dictionary changed size during iteration` (confirmado com uma versão errada: 69 erros) | Enviar com o lock (bloqueava o barrel durante a transferência); iterar sem copiar |
| **Arranque:** regista-se com `ready=false`, copia de um barrel pronto as páginas **em falta e as de hash diferente**, e só depois `ready=true`. Se falhar, repete o registo e a recuperação de 5 em 5 s | Registar primeiro garante que recebe as páginas novas enquanto recupera. No arranque, a versão do barrel pronto é a de referência. Repetir o registo serve uma Gateway que reinicie a meio | Recuperar antes de se registar (perdia as páginas enviadas entretanto) |
| Sem nenhum outro barrel pronto, fica pronto com o seu ficheiro | Se todos os barrels reiniciarem ao mesmo tempo e cada um esperasse por outro pronto, ficavam todos à espera para sempre. A comparação periódica junta depois as páginas em falta | Esperar até haver um barrel pronto |
| Origens: os barrels prontos da Gateway, tirando ele próprio, por ordem de id; se um falhar, tenta o seguinte | Um barrel a recuperar (`ready=false`) pode estar incompleto. Ordem fixa: o comportamento é previsível | Escolher ao acaso; aceitar barrels a recuperar |
| Nunca apaga páginas: as que só ele tem ficam | Pode ser a origem que as perdeu; ela vai buscá-las no seu próprio ciclo | Ficar exatamente igual à origem (apagava páginas boas) |
| Uma página recebida só é guardada se o hash local ainda for o do momento da comparação (`_apply`) | Enquanto recupera, o barrel recebe páginas novas pelo multicast. Se uma versão nova chegou depois da comparação, a da origem pode ser mais antiga e não a deve substituir | Guardar sempre o que vem da origem |
| O ficheiro é gravado uma vez no fim; se a origem cair a meio, grava o que já chegou | Gravar o JSON inteiro por cada página recuperada seria lento. O que chegou não se perde | Gravar por página; deitar fora o que chegou |
| **Ciclo de 5 s (opção A):** antes de cada `RegisterBarrel(ready=true)`, compara-se com um barrel pronto e copia **só as páginas em falta**; se a comparação falhar, **salta o registo nesse ciclo**; sem outro barrel pronto, regista-se na mesma | Um barrel retirado da lista só volta por este registo, por isso volta já completo. Saltar o registo mantém fora da lista um barrel que não conseguiu comparar, sem tirar das pesquisas um barrel que está na lista por causa de uma falha de outro | **B:** a Gateway avisar o barrel de que foi retirado (mudava o `.proto`; depois de um reinício da Gateway todos os barrels ficavam `ready=false` ao mesmo tempo; não apanha um downloader com a lista desatualizada). Registar com `ready=false` quando a comparação falha (tirava das pesquisas um barrel completo) |
| Na comparação periódica, as páginas de **hash diferente não são copiadas** | Com os barrels todos a comparar ao mesmo tempo, nenhum sabe qual das duas versões é a mais recente: copiar podia trocar a nova pela antiga | Copiar também as diferentes |
| Timeouts no `googol.env`: `BARREL_RPC_TIMEOUT` (5 s, `GetBarrels` e `RegisterBarrel`) e `BARREL_RECOVERY_TIMEOUT` (60 s, cada stream) | São timeouts, e os timeouts dependem da rede e do tamanho do índice: mudam com a instalação, como os dos downloaders. Os streams da recuperação demoram mais do que um pedido normal | Constantes no código |

**Limitação:** se dois barrels ficarem com versões diferentes da mesma página (ex.: uma página reindexada enquanto um deles estava fora da lista), a comparação periódica não as acerta, porque só copia as páginas em falta. Ficam diferentes até a página ser reindexada ou até um deles reiniciar (no arranque, as páginas diferentes também são copiadas). As pesquisas continuam a funcionar nos dois; só o título, a citação ou as palavras dessa página podem diferir.

**Testes da recuperação** (30/10, todos *pass*):

- [tests/test_barrel.py](../tests/test_barrel.py), 35 testes: hash (valor fixo, ordem, cada campo); `self.hashes` no `StorePage`, na reindexação e ao carregar; `ListPages` e `GetPages` por gRPC (vazio, URL e hash, página inteira, URLs desconhecidos e repetidos, cópia com o mesmo hash, `ListPages` enquanto chegam 100 páginas); `sync_from` com uma origem falsa (páginas em falta pesquisáveis e gravadas, nada a pedir, diferentes só no arranque, nunca apaga, versão nova pelo multicast a meio não é substituída, origem que cai a meio); `recover` (sem origem pronta, cópia, primeira origem em baixo, todas em baixo, Gateway em baixo); `heartbeat` (o cenário do Gonçalo: regista-se como pronto já com as páginas, diferentes não copiadas, sozinho, origem em baixo salta o registo, Gateway em baixo, tudo igual não grava).
- Testes a sério: T11 e T23 na tabela do relatório.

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
| O barrel repete o `RegisterBarrel` de 5 em 5 s (também espera pela Gateway se ela ainda não arrancou) | Sinal de vida, e uma Gateway que reiniciou volta a conhecer os barrels sozinha | Registo só no arranque: a Gateway perdia os barrels ao reiniciar |

**Gateway:**

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| Barrel escolhido à vez (round-robin), por ordem de id; se falhar, tenta o seguinte | Simples, espalha a carga por todos os barrels (checklist: balanceamento) e o mesmo ciclo faz o failover | Aleatório; escolher pelo tempo médio de resposta |
| Uma thread pede o `GetStatus` a cada barrel de 2 em 2 s (`GATEWAY_STATUS_INTERVAL`); quem não responde sai da lista | Atualiza o tamanho do índice nas estatísticas e tira os barrels mortos da lista que os downloaders recebem. Como os barrels repetem o registo, um barrel que volte entra de novo sozinho | Esperar que uma pesquisa falhe para descobrir que o barrel morreu |
| Timeouts e intervalos da Gateway, dos barrels e do cliente no `googol.env`; `RESULTS_PER_PAGE` e `max_workers` ficam no código | Os timeouts e os intervalos dependem da rede e da instalação, como os da Queue e dos downloaders: todos os componentes seguem o mesmo critério. Os 10 resultados por página são fixados pelo enunciado, e o `max_workers` é um detalhe interno de cada servidor | Constantes no código, com um critério diferente de componente para componente |
| `SubscribeStats` compara as estatísticas com as últimas enviadas e só envia se forem diferentes; um `threading.Condition` acorda os streams quando há uma pesquisa, um registo ou uma mudança no tamanho do índice | O cliente só recebe mensagens quando algo muda (o enunciado proíbe o refresh). O `wait(timeout=1)` serve só para ver se o cliente cancelou | Enviar de X em X segundos (seria refresh) |
| Só a página 0 de uma pesquisa conta para o top 10 | Ver a página 2 não é uma pesquisa nova | Contar todos os pedidos |
| A Gateway passa os termos da pesquisa pelo `parsing.tokenize`, o mesmo das páginas, antes de escolher o barrel. Se não sobrar nenhum termo (só stopwords ou pontuação), devolve 0 resultados sem perguntar a um barrel e não conta para o top 10 | Um termo que nunca entra no índice anulava o AND: "universidade de coimbra" dava 0 resultados por causa do "de", tal como "coimbra," e os acentos em NFD. Serve qualquer cliente (também o servidor Web da Meta 2), e o top 10 conta `coimbra` e `Coimbra,` como a mesma pesquisa | No cliente (o enunciado quer-no simples, e cada cliente teria de o repetir); no barrel (cada réplica teria de ler as stopwords, e a Gateway não tinha os termos limpos para o top 10); reescrever as regras (uma diferença entre as duas versões voltava a dar 0 resultados, sem nenhum erro) |
| `max_workers=20` no servidor | Cada cliente subscrito ocupa uma thread enquanto o stream está aberto. É o mesmo problema do `takeNext` bloqueante da ficha 3 | Ficar com 10 |
| Se a fila ou nenhum barrel responderem, a Gateway devolve `UNAVAILABLE` e o cliente repete | O pedido não se perde e a Gateway não fica presa | A Gateway repetir sozinha (o cliente ficava à espera sem saber de nada) |

**Cliente:**

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| Menu numerado (indexar, pesquisar, estatísticas, sair) | Há mais operações do que na ficha 3, onde bastava "começa por http" | Adivinhar a operação pelo texto escrito |
| Uma só função `call(rpc, pedido)` com retry: 10 tentativas, 2 s entre elas, `timeout=12` em cada pedido (maior do que os 5 s da Gateway vezes 2 barrels, para a Gateway ter tempo de saltar um barrel congelado) (`CLIENT_RETRIES`, `CLIENT_RETRY_WAIT` e `CLIENT_RPC_TIMEOUT` no `googol.env`) | Todos os pedidos têm o mesmo tratamento de falhas sem repetir código. Cerca de 20 s chegam para a Gateway reiniciar. Se mesmo assim falhar, avisa e volta ao menu, sem crash | Um `try/except` em cada pedido; repetir para sempre (o utilizador ficava preso) |
| Retry em qualquer `grpc.RpcError` | Cobre também o `UNAVAILABLE` da Gateway quando a fila ou os barrels estão em baixo. Repetir é seguro: o `StorePage` é idempotente e a Queue ignora URLs repetidos | Distinguir os códigos de erro |
| Os backlinks pedem-se pelo número do resultado (1 a 10) na lista da pesquisa | O enunciado sugere "uma opção associada a cada resultado"; não é preciso escrever o URL | Uma opção no menu que pede o URL |
| Uma opção inválida na paginação volta a perguntar sem novo pedido | Não pede a mesma página outra vez, e a pesquisa não conta duas vezes no top 10 | Voltar a pedir a página |
| Estatísticas: uma thread lê o stream e a principal espera pelo Enter (`input()`); o Enter faz `stream.cancel()` | O `input()` bloqueia, por isso o stream tem de ser lido noutra thread (como o `getUserInput` da ficha 3). O `cancel()` termina a subscrição na Gateway | Mostrar só uma vez (não seria em tempo real); refresh |
| Se o stream cair, a thread volta a subscrever de 2 em 2 s até o utilizador sair | A Gateway pode reiniciar enquanto o utilizador vê as estatísticas | Voltar ao menu com um erro |

---

## Servidor Web (Meta 2)

### Estrutura, páginas e WebSocket (Gonçalo)

| Decisão | Porquê | Alternativa rejeitada |
|---|---|---|
| MVC em `googol/web/`: `models.py` (acesso à Gateway), `templates/` (views Jinja2), `routes.py` (controllers); o `main.py` só junta as peças | É a separação pedida pelo enunciado e pela checklist (HTML separado do Python, -5), com os nomes da ficha 4 | Rotas a montar o HTML em strings; tudo num só ficheiro |
| Uma só instância do model `Gateway` (um canal gRPC) em `app.state`, partilhada por todos os pedidos | Os canais gRPC podem ser usados por várias threads ao mesmo tempo; é o âmbito de aplicação da ficha 4 | Abrir um canal por pedido (ligação nova a cada página, sem ganho) |
| Rotas com `def` e o stub gRPC normal (bloqueante) | O FastAPI corre as rotas `def` numa pool de threads, por isso um pedido lento à Gateway não bloqueia os outros browsers. É o mesmo gRPC da Meta 1 | `async def` com `grpc.aio`: outra API do gRPC para aprender e defender, sem ganho com poucos utilizadores. `async def` com o stub bloqueante seria pior: bloqueava o servidor inteiro durante cada pedido |
| Lista branca das mensagens mostradas ao utilizador (`GATEWAY_MESSAGES` e `reason_for_user` no model): só passam as mensagens da própria Gateway ("Nenhum barrel disponível", "A fila de URLs não está disponível"); um timeout dá "a Gateway não respondeu a tempo"; tudo o resto dá "não foi possível ligar à Gateway". O texto técnico fica no log. Um teste confirma que o `gateway.py` usa as mesmas frases | As mensagens da biblioteca gRPC vêm em inglês e com o IP e a porta da Gateway ("failed to connect ... ipv4:IP:porta", "DNS resolution failed for host:porta"), e podem mudar entre versões do `grpcio`. As da Gateway são nossas e úteis. Apontado pelo Emerson na revisão do #60 e do #61 | Mostrar o `details()` tal como vem (mostrava endereços internos); procurar no texto as mensagens técnicas conhecidas (lista negra: falhava as que não testámos) |
| O model lança `GatewayUnavailable` quando a Gateway falha em todas as tentativas | A rota precisa de saber que falhou para escolher a página de erro: nunca chega um erro 500 ao browser (checklist: sem exceções, -5) | Devolver `None` como o `call` do `client.py`: cada rota teria de testar o `None`, e esquecer um dava um erro 500 |
| Retry no model: `WEB_RETRIES=3` com `WEB_RETRY_WAIT=1` s; `WEB_RPC_TIMEOUT=12` s em cada tentativa; depois de um timeout (`DEADLINE_EXCEEDED`) não repete | Com a Gateway em baixo, o gRPC falha logo, por isso a página de erro aparece em cerca de 3 s. Com a Gateway viva mas lenta, cada tentativa esperava o timeout inteiro (3 x 12 s + 2 x 1 s = 38 s): depois de um timeout desiste logo, ao fim de 12 s (apontado pelo Emerson na revisão do #60). O timeout de 12 s é o do cliente, pelo mesmo motivo: tem de ser maior do que `GATEWAY_RPC_TIMEOUT` vezes o número de barrels | Os 10 x 2 s do cliente de consola: no browser, 20 s à espera de uma página é demasiado |
| A pesquisa envia os termos separados por espaços; a limpeza (minúsculas, stopwords, pontuação) é feita pela Gateway | O `tokenize` já está na Gateway para qualquer cliente (decisão da Meta 1); a Web não repete regras | Limpar os termos também no servidor Web |
| O número de páginas (`math.ceil(total / 10)`) e o "há anterior/seguinte" ficam no model (`SearchPage`) | O template só mostra; não tem contas | Calcular no template |
| Caminhos dos templates e do `static/` calculados a partir de `__file__` | O servidor funciona seja qual for a pasta de onde é arrancado | O caminho relativo da ficha 4 (`"app/templates"`), que só funciona a partir de uma pasta |
| `SessionMiddleware` com o segredo `WEB_SESSION_SECRET` do `secrets.env`; sem ele, gera um aleatório ao arrancar | O Emerson guarda na sessão o `state` e o token do OAuth. Sem `secrets.env`, a pesquisa continua a funcionar; só se perdem as sessões ao reiniciar | Terminar com um erro se faltar; um segredo fixo no código (como o `"!secret"` da ficha 4), que ia para o Git |
| `TemplateResponse(request, "x.html", {...})` | É a assinatura do Starlette 1.x instalado; a da ficha 4 (`TemplateResponse("x.html", {"request": request})`) já não existe | — |
| Nos templates, comentários do Jinja2 e não comentários HTML | O Jinja2 executa o que está dentro de um comentário HTML: um `extends` de exemplo no `base.html` fez o template estender-se a si próprio (recursão infinita) | Comentários HTML |
| Os testes usam o `httpx`, apesar do aviso do Starlette a recomendar o `httpx2` | Funciona, e o aviso não afeta nada; evita uma dependência nova só por causa de um aviso | Trocar já para o `httpx2` |
| Páginas montadas no servidor com Jinja2 e links GET (`/search?q=...&page=2`, `/backlinks?url=...`); JavaScript só para o WebSocket | MVC mais simples; os links podem ser guardados e funcionam no telemóvel. O AJAX é opcional no enunciado | AJAX com uma API em JSON ao lado das páginas |
| Caixa de pesquisa no `base.html`, com `method="get"` | Está em todas as páginas; na página de resultados vem preenchida com os termos | Só na página inicial |
| A página no URL começa em 1; a rota subtrai 1 para o `SearchRequest`. Uma página menor do que 1 conta como a primeira | É o número que o utilizador vê; o 0 do `.proto` é um detalhe interno | Mostrar `page=0` no URL |
| O número da página é limitado ao maior `int32` | O campo `page` do `SearchRequest` é `int32`: um `page=99999999999` escrito no URL fazia o protobuf lançar `ValueError` (erro 500). Assim aparece "esta página não existe" | Deixar o erro chegar ao handler do 500 |
| Termos e URLs nos links com o filtro `urlencode` do Jinja2 | Uma pesquisa `a&b`, ou um URL com `?` e `&`, partia o link em vários parâmetros | Concatenar o texto tal como está |
| Pesquisa ou URL vazios redirecionam para `/` (303) | Não há nada para pedir à Gateway | Mostrar uma página de resultados vazia |
| As rotas de indexar e de ligações só aceitam endereços web completos (`clean_web_url` no `routes.py`, com o `urlparse`): esquema `http` ou `https` (também em maiúsculas), o nome de uma máquina (`hostname`) e nenhum espaço; mesmo com o `input type="url"` no formulário. O URL segue com o esquema em minúsculas | O servidor nunca confia só no browser: um pedido pode ser feito à mão. Nas ligações, o URL é mostrado como link, e um `javascript:...` seria executado ao clicar (XSS); o escape do Jinja2 não impede isso. O `startswith("http://")` que tínhamos aceitava `http://` sem máquina e `http://exa mple.com`, e recusava `HTTP://` (apontado pelo Emerson na revisão do #61). O esquema vai em minúsculas porque o `normalize_url` da Queue só aceita `http://` em minúsculas, e deitava fora um `HTTP://` sem avisar (encontrado ao testar com a Queue verdadeira) | Validar só no browser; o `startswith`; normalizar o URL todo na rota (a Queue já o faz) |
| Códigos HTTP com significado: 400 (o pedido está errado), 503 (o pedido está certo, mas o Googol não o consegue tratar agora); o URL fica na caixa depois de um erro | O utilizador percebe se tem de corrigir ou de tentar mais tarde, e não tem de voltar a escrever o URL | Responder sempre 200 com a mensagem |
| O erro da Gateway aparece na própria página (index, resultados, ligações), e não numa página de erro à parte | O utilizador fica onde estava e pode repetir; a caixa de pesquisa e o formulário continuam lá | Redirecionar para uma página de erro |
| *Exception handlers* para 404/405 (`HTTPException`), 422 (`RequestValidationError`) e 500 (`Exception`), definidos no `routes.py` e registados no `main.py` | Sem eles, o FastAPI responde com JSON, e um erro inesperado podia mostrar um traceback (-5). São controllers (escolhem a view), mas o FastAPI só aceita handlers de exceções na app, não num router | Deixar o JSON do FastAPI |
| O handler do 500 mostra só uma frase ao utilizador; o traceback fica no log, escrito pelo uvicorn | Depois do handler, o Starlette volta a lançar a exceção ("We always continue to raise the exception", no `ServerErrorMiddleware`) e o uvicorn regista-a; um `traceback.print_exception` no handler repetia o traceback no log (apontado pelo Emerson na revisão do #61). Quem corre o servidor consegue corrigir o erro; o utilizador não vê detalhes internos | Escrever o traceback também no handler; esconder o erro também do log |
| Nos testes, a ligação em `app.state.gateway` é trocada e reposta à mão | O `monkeypatch` do pytest não a conseguia repor no `app.state` do Starlette, e os testes seguintes falhavam | `monkeypatch.setattr` |
| (Fase 3) Uma só subscrição `SubscribeStats` por servidor Web, numa thread, reenviada a todos os browsers; quem se liga recebe logo a última | Cada stream aberto ocupa uma thread da Gateway (20 no total): uma subscrição por browser esgotava-as com cerca de 20 browsers. É o padrão do `receive_stats` do cliente | Uma subscrição por browser |
| (Fase 3) Mensagens do WebSocket em JSON simples | Há um só tópico (as estatísticas); o JSON é fácil de explicar e de ler no JavaScript | STOMP montado à mão como na ficha 6: só compensa com vários tópicos |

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
- **Porque é que os termos da pesquisa passam pelo `tokenize`?** O índice só tem palavras limpas: em minúsculas, em NFC, sem pontuação e sem stopwords. Como a pesquisa é um AND, basta um termo que não esteja no índice para não haver resultados. Por isso a Gateway limpa os termos com a mesma função que os downloaders usam nas páginas. Uma pesquisa só com stopwords (ex.: "são") dá 0 resultados: é uma limitação das listas, que são abrangentes.
- **Porque é que a paginação não tem estado?** A página pedida vai em cada `SearchRequest`. Assim qualquer barrel responde a qualquer página, e o failover funciona a meio da paginação: se o barrel que deu a página 1 morrer, outro dá a página 2.
- **Porque é que as estatísticas são por stream e não por refresh?** O enunciado proíbe o refresh periódico. O `SubscribeStats` é um *server streaming RPC*: o cliente chama-o uma vez, a ligação fica aberta, e a Gateway só envia uma mensagem quando algo muda. É o equivalente gRPC de um callback RMI, com a vantagem de o cliente não ter de ser servidor nem abrir uma porta. Cancelar o stream termina a subscrição.
- **Porque é que o top 10 é calculado na Gateway?** É o único sítio por onde passam todas as pesquisas. Limitação: está só em memória e perde-se se a Gateway reiniciar, tal como os tempos médios.
- **Porque é que a Gateway não grava as estatísticas num ficheiro?** O professor indicou que só os barrels guardam dados em disco ou base de dados. Chegámos a fazer essa versão (PR #33) e fechámo-la sem merge. Guardá-las através dos barrels seria, no máximo, um extra: obrigava a mudar o `.proto` e a mantê-las iguais nas réplicas, para evitar uma perda que só afeta as estatísticas, nunca o índice.
- **O que quer dizer "a Gateway recupera de avarias"?** Segundo o professor, que aguenta os erros dos **outros** serviços, sem efeito nos clientes, e não que recupera de uma falha dela própria. Barrel: repete a pesquisa noutro e tira da lista quem não responde (T10, T20). Queue: devolve `UNAVAILABLE` em vez de falhar, e o cliente repete o pedido (T28). Downloader: não passa pela Gateway, é o timer da Queue que devolve o URL à fila (T15).
- **O que acontece se a Queue falhar quando o cliente pede para indexar?** A Gateway apanha o `grpc.RpcError` e devolve `UNAVAILABLE`. O cliente repete o pedido e, se continuar a falhar, avisa e volta ao menu. O URL só fica perdido se o utilizador não o voltar a pedir, mas ele é avisado disso. As pesquisas continuam a funcionar, porque não passam pela Queue (T28).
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
- **Como é o ciclo de um downloader?** `GetBarrels` → `TakeUrl` → download → parsing → `StorePage` em todos os barrels → `PutUrls` dos links → `AckUrl`. Com a fila vazia espera `DOWNLOADER_IDLE_WAIT` e volta a pedir. Um erro no download dá `FailUrl`; uma página que não é HTML dá `AckUrl` sem indexar.
- **Como se põem vários downloaders a trabalhar?** Corre-se `python downloader.py` várias vezes, na mesma máquina ou em máquinas diferentes. Cada processo trata um URL de cada vez, e a Queue entrega cada URL a um só deles. No teste a sério (T13/T14), 2 downloaders indexaram 8 páginas cada um, sem nenhuma em comum.
- **Porque é que o downloader pede a lista de barrels antes do `TakeUrl`?** Se não houver barrels, a página não tem onde ser guardada. Se tirasse o URL da fila, ia falhar e gastar uma das tentativas dele. Assim o URL fica na fila até haver barrels. A lista é pedida para cada URL, por isso inclui logo um barrel novo e deixa de ter um morto.
- **O que faz o downloader se a Queue ou a Gateway estiverem em baixo?** Espera `DOWNLOADER_IDLE_WAIT` e volta a tentar, sem terminar. Só escreve no log quando o serviço cai e quando volta. Se a Queue cair a meio de um URL, o downloader não consegue fazer o Ack, mas o timer da Queue devolve o URL à fila quando ela voltar.
- **Porque é que o BeautifulSoup recebe `response.content` e não `response.text`?** Com os bytes, o BeautifulSoup descobre a codificação pelo `<meta charset>` da própria página. O `response.text` usa só o cabeçalho HTTP e, se este não indicar a codificação, o `requests` assume ISO-8859-1, o que transforma "ção" em "Ã§Ã£o" numa página em UTF-8.
- **Porque é que usam `stream=True` no download?** O `requests` lê primeiro só os cabeçalhos. Se o `Content-Type` não for HTML (um PDF, uma imagem), o downloader faz Ack sem descarregar o corpo.
- **De onde vêm as stopwords e que limitação têm?** Do stopwords-iso, o repositório indicado pelo professor, em português (560 palavras) e inglês (1298), guardadas no repositório com a fonte e a licença. São listas muito abrangentes: incluem palavras com conteúdo, como "sistema", "grupo" ou "computer", que por isso não se podem pesquisar.
- **Como é que uma página dá palavras?** Tira-se `script`, `style` e `noscript`, junta-se o texto (que inclui o título) com a `meta description`, passa-se para NFC e minúsculas, separa-se nas sequências de letras e algarismos (o que tira a pontuação) e deixa-se de fora as palavras de 1 letra e as stopwords. Cada palavra fica uma só vez.
- **Porque é que as regras do parsing não estão no `.env`?** O `.env` é para o que muda com a instalação: endereços, portas, timeouts. As regras do parsing têm de ser iguais em todos os processos, senão o índice e a pesquisa deixam de bater certo: um downloader com outras stopwords punha no índice palavras que a pesquisa nunca encontra, sem dar nenhum erro.
- **O `QUEUE_TIMEOUT` chega para um URL?** Com os valores por omissão, o pior caso é o download (`DOWNLOADER_HTTP_TIMEOUT` = 10 s) mais 4 tentativas × 5 s a um barrel que não responde, ou seja 30 s, igual ao `QUEUE_TIMEOUT`. Se o timer expirar antes, outro downloader pode apanhar o URL ao mesmo tempo, mas não faz mal: o `StorePage` é idempotente, e o primeiro Ack que chegar fecha o URL na Queue (tira-o de "em processamento" e da fila).

### Multicast fiável e barrels

- **Como funciona o multicast fiável?** O downloader pede à Gateway a lista de barrels (`GetBarrels`) e chama `StorePage` em **todos**, incluindo os que estão a recuperar (`ready=false`). Repete o envio a cada barrel até ter confirmação, e só depois confirma o URL à Queue (`AckUrl`). Garantia: ou a página chegou a todos, ou o URL volta à fila e é processado outra vez.
- **E se um barrel falhar a meio de um multicast?** A página chegou ao barrel 1 mas não ao 2. O downloader repete o envio ao 2 até `DOWNLOADER_STORE_RETRIES` vezes, cada uma com timeout. Se o 2 continuar sem confirmar, o downloader faz `FailUrl`: o URL volta à fila e não há Ack. Entretanto a Gateway deixa de ter resposta do 2 ao `GetStatus` e tira-o da lista (~2 s), por isso da próxima vez o URL vai só para os barrels vivos. O 1 recebe a página outra vez, sem mudar nada, porque o `StorePage` é idempotente. O 2 recupera o que perdeu quando voltar, pelo `ListPages` / `GetPages`. O downloader nunca fica à espera de um barrel morto: no pior caso, demora 4 tentativas × `DOWNLOADER_RPC_TIMEOUT` nesse URL.
- **Porque é que não fazem Ack com os barrels que responderam e deixam o outro recuperar?** Porque o Ack passava a mentir: a Queue julgava a página guardada em todos, e o barrel que falhou ficava sem ela até à recuperação. Com `FailUrl`, o Ack quer sempre dizer "está em todos os barrels da lista". O custo é o URL voltar à fila uma vez, enquanto a Gateway ainda não tirou o barrel morto da lista.
- **E se um barrel estiver vivo mas falhar sempre o `StorePage` (ex.: disco cheio)?** Continua a responder ao `GetStatus`, por isso a Gateway não o tira da lista, e todos os URLs dão `FailUrl` até a Queue desistir deles. A indexação para enquanto esse barrel não for corrigido ou desligado. Foi uma escolha consciente: preferimos parar a indexação a ter barrels diferentes sem ninguém saber.
- **Porque é que o `StorePage` usa `wait_for_ready=True`?** Sem isso, o gRPC falha logo quando não consegue ligar ao barrel, e as repetições aconteciam todas no mesmo milissegundo, o que não ajuda nada. Com `wait_for_ready`, cada tentativa espera até ao timeout que o barrel aceite a ligação: um barrel que esteja a reiniciar tem tempo de voltar.
- **Os envios aos barrels são em paralelo?** Não, um de cada vez. Com 2 ou 3 barrels a diferença é pequena e o código é mais simples. Com muitos barrels, ou com um barrel lento, o envio em paralelo com threads seria mais rápido.
- **Porque é que o `StorePage` é idempotente e porque é que isso importa?** O barrel guarda a página pelo URL, e as palavras e os links em conjuntos: guardar a mesma página duas vezes deixa o mesmo estado. Por isso, se uma confirmação se perder, o downloader reenvia sem criar duplicados. É o que permite repetir até ter confirmação, a base do multicast fiável.
- **Porque é que se envia a página inteira e não palavra a palavra?** Fica mais barato: 2 chamadas por página com 2 barrels, em vez de uma por palavra, como na ficha 3. E é atómico: o barrel fica com a página toda ou com nada.
- **Como é que os barrels ficam iguais se não partilham ficheiros?** Recebem todos as mesmas páginas (multicast para todos), derivam delas o índice invertido e os backlinks da mesma forma, e um barrel que perdeu páginas recupera-as dos outros.

### Recuperação de um barrel

- **Como é que um barrel que volta recupera o estado?** Carrega o **seu** ficheiro, com o estado do momento em que morreu (t1), e regista-se com `ready=false`. Pede a um barrel pronto a lista das páginas, só com o URL e o hash de cada uma (`ListPages`), compara-a com a sua e pede só as que não tem ou que mudaram (`GetPages`). No fim regista-se com `ready=true`. Só se transfere o que perdeu entre t1 e t2. Se a Gateway ou a origem falharem, tenta outro barrel pronto e, se nenhum responder, repete tudo 5 s depois, sempre com `ready=false`.
- **O barrel copia o ficheiro de outro barrel?** Não. O professor pediu que os barrels comuniquem para voltar ao mesmo estado, e é isso que fazem: tudo passa pelo `ListPages` e pelo `GetPages`, em gRPC. O ficheiro de cada barrel é só a persistência dele: só ele o lê e escreve, para não perder o que tinha quando reinicia. No T29 apagámos a pasta de dados do barrel 1 antes de o barrel 2 voltar, e o barrel 2 ficou igual na mesma, porque as páginas lhe chegaram pela rede. Um barrel novo recebe todas as páginas, mas pelo mesmo caminho.
- **E um barrel que a Gateway tirou da lista mas que não morreu?** Ex.: a máquina ficou congelada uns segundos. A Gateway não teve resposta ao `GetStatus` e tirou-o da lista; as páginas desse intervalo só foram para os outros. Quando ele volta, o ciclo de 5 s continua: antes de cada `RegisterBarrel(ready=true)`, compara-se com um barrel pronto e copia as páginas em falta. Como só volta à lista por esse registo, volta já completo. No T23 congelámos o barrel 2 com o `psutil` (o `SIGSTOP` do Windows) e foi isto que aconteceu.
- **Porque é que a comparação periódica só copia as páginas em falta e não as diferentes?** Com os dois barrels a comparar ao mesmo tempo, os dois veem a mesma diferença, e nenhum sabe qual das versões é a mais recente: o barrel 1 copiava a do 2 e o 2 a do 1. Por isso as diferentes só se copiam no arranque, onde a versão do barrel pronto é a de referência. Limitação: duas versões diferentes da mesma página podem ficar até a página ser reindexada ou um dos barrels reiniciar.
- **Porque é que não é a Gateway a avisar o barrel de que foi retirado?** Mudava o `.proto`; depois de um reinício da Gateway, todos os barrels passavam a `ready=false` ao mesmo tempo e ficava sem barrels para pesquisar; e não apanha o caso de um downloader com a lista desatualizada. A comparação periódica apanha tudo isso sem mudar o contrato.
- **E se a comparação falhar no ciclo de 5 s?** O barrel salta o registo nesse ciclo. Se estava fora da lista, continua fora até conseguir comparar. Se estava na lista, continua lá: a falha pode ser da origem, e não faz sentido tirar das pesquisas um barrel completo por isso.
- **E se não houver nenhum barrel pronto?** O barrel fica pronto com o seu ficheiro. Se esperasse, e todos os barrels reiniciassem ao mesmo tempo, ficavam todos à espera uns dos outros para sempre. Se ficarem diferentes, a comparação de 5 em 5 s junta as páginas em falta.
- **E se chegar uma página nova pelo multicast durante a recuperação?** O barrel guarda-a normalmente (está registado com `ready=false`, por isso recebe). Quando a mesma página chega da origem, só é guardada se o hash local ainda for o do momento da comparação; como mudou, a versão da origem, que pode ser mais antiga, é ignorada.
- **A recuperação pode apagar páginas?** Não. As páginas que só este barrel tem ficam: pode ter sido a origem a perdê-las, e ela vai buscá-las no seu próprio ciclo.
- **Quanto custa comparar de 5 em 5 s?** Cada barrel pronto recebe a lista (URL e hash, cerca de 150 bytes por página) de outro barrel. Com tudo igual não viaja nenhuma página e o ficheiro não é gravado. Com um índice muito grande, a lista inteira passa a pesar: é uma limitação conhecida.
- **Porque é que se regista antes de sincronizar?** Se sincronizasse primeiro, as páginas indexadas entre o fim da sincronização e o registo não lhe chegavam, porque os downloaders ainda não sabiam que ele existia. Registando primeiro, recebe as páginas novas enquanto recupera as antigas. Pode receber alguma em duplicado, mas o `StorePage` é idempotente.
- **Porque é que compara listas em vez de pedir "tudo o que mudou depois de t1"?** Pedir por tempo obriga a relógios sincronizados entre máquinas diferentes, o que não está garantido. Comparar listas de URLs e hashes não depende dos relógios.
- **Para que serve o hash no `PageDigest`?** Para saber se uma página que os dois barrels têm é igual nos dois. Se foi reindexada e mudou, o hash é diferente e o barrel pede-a outra vez. Todos os barrels calculam o hash da mesma forma: SHA-256 de um JSON com o título, a citação, as palavras e os links ordenados. Não se usa o `hash()` do Python porque muda de processo para processo (`PYTHONHASHSEED`), e dois barrels dariam hashes diferentes à mesma página.
- **E um barrel novo, sem ficheiro?** Faz o mesmo: como não tem nenhuma página, pede todas. É o extra "um barrel novo sincroniza-se com os existentes".

### Servidor Web (Meta 2)

- **O que é o MVC no nosso servidor Web?** O *model* é o `models.py`: a classe `Gateway`, o único sítio que usa o gRPC, e os dados das páginas (`SearchPage`). As *views* são os templates Jinja2 em `templates/`, só HTML. Os *controllers* são as rotas do `routes.py`: recebem o pedido, chamam o model e escolhem a view.
- **Com quem fala o servidor Web?** Só com a Gateway, por gRPC, como o cliente de consola. Usa os mesmos métodos remotos (`IndexUrl`, `Search`, `GetBacklinks`, `SubscribeStats`), por isso a Web e a consola veem a mesma informação, e as pesquisas feitas nas duas contam para o mesmo top 10. Nunca fala com os barrels nem com a Queue: isso continua a ser trabalho da Gateway (balanceamento, failover).
- **Porque é que há uma só ligação à Gateway para todos os browsers?** Os canais gRPC podem ser usados por várias threads ao mesmo tempo. Abrir uma ligação por pedido só gastava tempo. Fica em `app.state`, o âmbito de aplicação da ficha 4.
- **O que acontece se a Gateway estiver em baixo?** O servidor Web arranca na mesma, porque o canal gRPC só liga no primeiro pedido. Num pedido, o model tenta 3 vezes (`WEB_RETRIES`), com 1 s entre tentativas, e com a Gateway desligada o erro aparece em cerca de 3 s. Se a Gateway estiver viva mas lenta, desiste ao primeiro timeout (12 s), porque repetir fazia esperar 38 s. Se todas as tentativas falharem, lança `GatewayUnavailable`, e a rota mostra o erro na própria página, com o código 503 e o motivo ("A fila de URLs não está disponível", "Nenhum barrel disponível", "não foi possível ligar à Gateway" ou "a Gateway não respondeu a tempo"). Nunca aparece um erro 500 nem uma exceção por tratar.
- **Porque é que as rotas são `def` e não `async def`?** O FastAPI corre as rotas `def` numa pool de threads, por isso um pedido que espera pela Gateway só ocupa uma thread, e os outros browsers continuam a ser atendidos. Uma rota `async def` corre no ciclo de eventos: com o stub gRPC normal, bloqueava o servidor inteiro enquanto esperava.
- **Como chega à página o browser da outra máquina (ou um telemóvel)?** O uvicorn faz bind a `0.0.0.0`, por isso aceita ligações em todas as interfaces da máquina. O browser abre `http://<IP da máquina do servidor Web>:WEB_PORT`. Do lado do servidor Web, o endereço da Gateway vem do `GATEWAY_HOST` no `googol.env`: nada está no código.
- **Para que serve o `SessionMiddleware`?** Guarda dados de cada browser num cookie assinado com `WEB_SESSION_SECRET`: o browser não o pode alterar sem a assinatura deixar de bater certo. Mas o cookie **não é cifrado**: o conteúdo é JSON em base64, e quem tiver acesso ao browser (ou à rede, sem HTTPS) consegue lê-lo. Por isso o `state` do OAuth pode lá ficar, mas o token do GitHub deve ficar guardado no servidor, com só um id aleatório na sessão (ponto da #51, levantado pelo Emerson na revisão do #60). O `state` serve contra CSRF: tem de voltar igual no callback do GitHub. O segredo está no `secrets.env`, fora do Git.
- **Para que serve o `base.html`?** É o esqueleto comum (cabeçalho, rodapé, CSS, viewport). Cada página faz `extends` e só preenche o bloco `content`, por isso o HTML não se repete de página para página.
- **Como funciona a paginação na Web?** A página vai no URL: `/search?q=zebra&page=2`. Cada página é um pedido novo à Gateway (`Search` com `page=1`, porque o `.proto` começa em 0), e a Gateway não guarda em que página o utilizador está. Os links anterior e seguinte só aparecem quando existem; o model calcula o número de páginas com `math.ceil(total / 10)`. Só a primeira página conta para o top 10.
- **Como sabem que a Web mostra o mesmo que a consola?** Testámos com o sistema todo e um site local de 25 páginas: a pesquisa dá os mesmos 10 resultados pela mesma ordem nas duas, e a lista de ligações do 1.º resultado tem as mesmas 24 páginas (W7, W8). É o que se espera, porque as duas chamam os mesmos métodos da mesma Gateway.
- **Onde está a "opção associada a cada resultado" para ver as ligações?** O número de ligações de cada resultado é um link ("ver páginas") para `/backlinks?url=<URL do resultado>`, com o URL codificado. É o equivalente a escrever o número do resultado no cliente de consola.
- **O que é XSS e como o evitam?** *Cross-site scripting*: fazer o browser de outra pessoa executar código nosso, por exemplo com um link preparado. O Jinja2 escapa tudo o que mostra com `{{ }}`, por isso um `<script>` num URL aparece como texto. Mas um `href="javascript:..."` não tem nada para escapar: por isso as rotas só aceitam URLs `http://` e `https://`, e o resto leva um 400, com o URL mostrado como texto.
- **O que acontece com `/search?q=x&page=abc`, ou `page=99999999999`?** O `abc` não se converte para `int`: o FastAPI lança `RequestValidationError` antes de a rota correr, e o handler mostra a página de erro 422. O número gigante é limitado ao maior `int32`, o tipo do campo no `.proto` (senão o protobuf lançava uma exceção), e a página diz que essa página não existe.
- **Porque é que há códigos 400 e 503?** O 400 diz que o pedido está errado (ex.: um URL sem `http://`): o utilizador tem de o corrigir. O 503 diz que o pedido está certo, mas o Googol não o consegue tratar agora (Gateway, fila ou barrels em baixo): o utilizador pode tentar mais tarde.
- **Porque é que os handlers de erro estão no `routes.py` mas são registados no `main.py`?** São controllers: recebem o erro e escolhem a view (`error.html`). Mas o FastAPI só aceita handlers de exceções na aplicação, não num router, por isso o registo (`app.add_exception_handler`) fica no `main.py`, onde a app é criada.
- **Como é que a página funciona no telemóvel?** A linha `<meta name="viewport">` diz ao telemóvel para usar a largura real do ecrã, em vez de mostrar uma página de computador em miniatura. O CSS usa uma só coluna com largura máxima, e os URLs longos partem a linha.

---

## Testes da ficha 3

*Os testes do Googol estão na tabela do [relatório](relatorio.md#5-testes).*

| # | Teste | Como | Resultado esperado | Pass/Fail |
|---|---|---|---|---|
| F1 | Ficha 3: indexar e pesquisar | 1 servidor + 1 robot durante 25 s, pesquisar "universidade" | Devolve URLs da UC | Pass (26/10): 14 páginas, 13 URLs |
| F2 | Ficha 3: vários robots em simultâneo | 1 servidor + 2 robots durante 25 s | As páginas são divididas entre os robots, sem erros de concorrência, e as estatísticas aparecem a cada 10 pedidos | Pass (26/10): 14 + 12 páginas, 0,9 s/página |
| F3 | Ficha 3: página que falha | Robot recebe um URL com 403/503 | Regista o erro e passa ao URL seguinte | Pass (26/10) |
