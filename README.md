# Googol — Motor de pesquisa distribuído

Projeto de Sistemas Distribuídos 2026/27 (LIACD, Universidade de Coimbra), Metas 1 e 2.
Implementação em **Python + gRPC**, com um frontend Web em **FastAPI**.

**Grupo:** Emerson Neto · Gonçalo Bento

## Estrutura

```text
.
├── googol/            # Código do projeto (Gateway, Barrels, Downloaders, Queue, Cliente, Servidor Web), ver googol/README.md
├── tests/             # Testes unitários (pytest)
├── requirements.txt
├── RELATORIO.md         # Relatório da Meta 1 (o motor distribuído)
├── RELATORIO.html       # O mesmo, em HTML, com o diagrama desenhado
├── RELATORIO_META2.md   # Relatório da Meta 2 (o servidor Web)
└── RELATORIO_META2.html # O mesmo, em HTML, com os diagramas desenhados
```

## Instalação

Requer Python 3.10+.

```bash
# Windows
python -m venv .venv
.venv\Scripts\activate
# Linux / macOS (o comando é python3; depois de ativar o .venv, python também funciona)
python3 -m venv .venv
source .venv/bin/activate

pip install -r requirements.txt
```

### Gerar o código gRPC

Os ficheiros `*_pb2.py` e `*_pb2_grpc.py` não vêm com o código. Têm de ser gerados antes do primeiro arranque e sempre que o `.proto` muda. A partir da raiz do projeto (gera `googol/googol_pb2.py` e `googol/googol_pb2_grpc.py`):

```bash
cd googol/protos
python -m grpc_tools.protoc -I. --python_out=.. --grpc_python_out=.. googol.proto
```

## Executar o Googol

### Configuração

Toda a configuração está em `googol/config/`, em ficheiros `.env` (uma `CHAVE=valor` por linha) lidos com o [`python-dotenv`](https://pypi.org/project/python-dotenv/), o equivalente em Python aos `.properties`. Mudar endereços ou portas não obriga a mexer no código.

| Ficheiro | Para quê |
|---|---|
| `googol.env` | Partilhado, igual em todas as máquinas: endereço e porta da Gateway e da Queue, timeouts, URL inicial |
| `barrel1.env`, `barrel2.env` | Um por barrel: id, porta, IP da máquina e ficheiro de dados próprio |
| `secrets.env` | Opcional e fora do Git: chaves das APIs externas e o segredo das sessões do servidor Web. Cria-se a partir do `secrets.env.example`; sem ele, só ficam desativadas as funcionalidades que precisam dessas chaves |

O `secrets.env` cria-se copiando o `secrets.env.example` (na mesma pasta) e preenchendo só as chaves que se querem usar. Para o segredo das sessões do servidor Web, `WEB_SESSION_SECRET`, gera-se um valor com `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Sem ele, o servidor arranca na mesma, com um segredo aleatório, mas as sessões dos browsers perdem-se quando ele reinicia (ex.: um login no GitHub a meio).

Para correr em **várias máquinas**, mudar `GATEWAY_HOST` e `QUEUE_HOST` em `googol.env` para o IP da máquina onde cada um corre. Em cada `barrelN.env`, `BARREL_HOST` é o IP da máquina desse barrel. Os servidores fazem sempre bind a `0.0.0.0`. Na máquina do servidor Web, `GATEWAY_HOST` é o IP da máquina da Gateway.

Depois de um serviço estar em baixo, os componentes voltam a ligar-se a ele sozinhos. A chave `RECONNECT_BACKOFF` do `googol.env` é a espera máxima, em segundos, entre tentativas: sem ela, o gRPC chega a esperar 120 s, e um componente podia ficar cerca de 1 minuto sem dar pelo regresso do serviço.

**Em Windows, uma porta pode estar reservada pelo sistema.** O Windows reserva blocos de portas, quase sempre acima da 49152, que podem mudar quando a máquina reinicia. Se um servidor disser que não conseguiu abrir a porta e nenhum outro processo a estiver a usar, o erro do gRPC antes dessa mensagem tem o código `10013` (uma porta ocupada dá `10048`). Os blocos veem-se com `netsh interface ipv4 show excludedportrange protocol=tcp`. Se a porta estiver num deles, escolher outra: `BARREL_PORT` no `barrelN.env`, ou `GATEWAY_PORT` e `QUEUE_PORT` no `googol.env` (estas duas iguais em todas as máquinas).

Qualquer valor pode ser substituído só para uma execução, com uma variável de ambiente com o mesmo nome:

```bash
# Linux / macOS
GATEWAY_HOST=192.168.1.10 python barrel.py config/barrel1.env
# Windows (PowerShell)
$env:GATEWAY_HOST="192.168.1.10"; python barrel.py config/barrel1.env
```

### Arranque

Todos os comandos correm a partir de `googol/`, cada um num terminal (ou noutra máquina).

1. **Queue:** `python queue_server.py`. Começa com o URL de `QUEUE_SEED`. O estado é só em memória: reiniciar a Queue perde a fila e recomeça só com o `QUEUE_SEED`.
2. **Gateway:** `python gateway.py`.
3. **Barrels:** um por terminal ou máquina, cada um com o seu ficheiro de configuração:

   ```bash
   python barrel.py config/barrel1.env
   python barrel.py config/barrel2.env
   ```

   Um barrel que arranca carrega o seu ficheiro e, antes de responder a pesquisas, pede a um barrel pronto, por gRPC, as páginas que lhe faltam. Isto também acontece com um barrel novo ou que volta depois de uma falha, por isso a ordem entre barrels não importa. Depois, de 5 em 5 s, compara-se outra vez com outro barrel e pede o que lhe faltar. As chaves `BARREL_*_TIMEOUT` do `googol.env` definem quanto tempo espera por cada pedido da recuperação.

4. **Downloaders:** um ou mais, cada um num terminal ou máquina. Para ter vários, corre-se o mesmo comando várias vezes:

   ```bash
   python downloader.py
   ```

   Cada downloader trata um URL de cada vez e envia cada página para todos os barrels registados na Gateway. Se a Queue ou a Gateway ainda não estiverem a correr, ou se não houver barrels, o downloader espera e volta a tentar sozinho, por isso a ordem de arranque não o afeta. Termina com Ctrl+C. As chaves `DOWNLOADER_*` do `googol.env` definem os timeouts, as repetições do envio aos barrels e a espera com a fila vazia.
5. **Cliente:** `python client.py`. Pode haver vários, em qualquer máquina: só precisam de `GATEWAY_HOST` e `GATEWAY_PORT` no `googol.env`. O menu tem 4 opções: indexar um URL, pesquisar (10 resultados por página: `s` seguinte, `a` anterior, o número de um resultado mostra as páginas que apontam para ele), estatísticas em tempo real (Enter para voltar) e sair. Se a Gateway não responder, o cliente tenta outra vez durante cerca de 20 s. As chaves `CLIENT_*` do `googol.env` definem o timeout, as tentativas e a espera entre elas.
6. **Servidor Web:** `python -m web.main` (com o `-m`, também a partir de `googol/`). Abrir no browser `http://<IP da máquina do servidor Web>:8000` (ou `http://127.0.0.1:8000` na mesma máquina). Tal como o cliente, só fala com a Gateway, por isso só precisa de `GATEWAY_HOST` e `GATEWAY_PORT`, e pode correr ao mesmo tempo que o cliente de consola, com a mesma informação. A porta é `WEB_PORT` no `googol.env`; as chaves `WEB_RPC_TIMEOUT`, `WEB_RETRIES` e `WEB_RETRY_WAIT` definem o timeout e as tentativas antes de mostrar um erro. O servidor arranca mesmo com a Gateway em baixo.

   No browser: a página inicial tem o formulário para indexar um URL, e a caixa de pesquisa está no topo de todas as páginas. Os resultados aparecem 10 de cada vez, com os links anterior e seguinte. Em cada resultado, o link "ver páginas" mostra as páginas que apontam para ele. A página inicial mostra também as estatísticas em tempo real (top 10 das pesquisas e barrels ativos com o tamanho do índice e o tempo médio de resposta), atualizadas por WebSocket sempre que algo muda; precisa de JavaScript ativo no browser. Na página de resultados, o botão "Indexar 5 ficheiros do GitHub com estes termos" precisa de uma OAuth App do GitHub (secção *Indexar ficheiros do GitHub*), e a caixa "Análise por IA" precisa de uma chave do OpenRouter (secção *Análise por IA*).

Para começar com o estado limpo, apagar a pasta `googol/data/`.

### HTTPS no servidor Web (opcional)

Por omissão, o servidor Web usa HTTP. Para usar HTTPS, gera-se um certificado autoassinado (não é preciso instalar nada: o `openssl` vem com o macOS e o Linux, e no Windows está no Git Bash) e preenchem-se duas chaves do `secrets.env`.

1. A partir de `googol/`, na máquina do servidor Web, trocar `<IP desta máquina>` pelo IP pelo qual os browsers chegam a ela (macOS: `ipconfig getifaddr en0`; Linux: `hostname -I`; Windows: `ipconfig`):

   ```bash
   mkdir -p config/certs
   openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
     -keyout config/certs/key.pem -out config/certs/cert.pem \
     -subj "/CN=googol" \
     -addext "subjectAltName=DNS:localhost,IP:127.0.0.1,IP:<IP desta máquina>"
   ```

   | Opção | Para quê |
   |---|---|
   | `req -x509` | Cria logo um certificado (em vez de um pedido para uma autoridade assinar): é autoassinado |
   | `-newkey rsa:2048 -nodes` | Gera uma chave privada RSA de 2048 bits, sem palavra-passe (o servidor arranca sem pedir nada) |
   | `-days 365` | O certificado é válido durante um ano |
   | `-keyout`, `-out` | Onde ficam a chave privada e o certificado. A pasta `config/certs/` está no `.gitignore`: a chave nunca vai para o Git |
   | `-subj "/CN=googol"` | O nome do certificado, sem as perguntas interativas do `openssl` |
   | `-addext "subjectAltName=..."` | Os nomes e IPs pelos quais o servidor é aberto. O browser compara-os com o endereço escrito; sem o IP da máquina, outra máquina ou um telemóvel não o aceitavam |

   **No Windows (Git Bash):** o Git Bash transforma os argumentos que começam por `/` em caminhos do Windows, e o `-subj "/CN=googol"` chegava ao `openssl` estragado. Escrever `-subj "//CN=googol"` (com duas barras) nessa linha.

   **O IP faz parte do certificado:** noutra rede (por exemplo, na sala da defesa) a máquina tem outro IP, e os browsers de outras máquinas passam a recusar o certificado. Nesse caso, gerar o certificado outra vez, já ligado à rede onde se vai usar.

2. No `secrets.env` desta máquina (criado a partir do `secrets.env.example`; ou em variáveis de ambiente com o mesmo nome). Ficam aí, e não no `googol.env`, porque o certificado é de cada máquina e o `secrets.env` não vai para o Git. Os caminhos contam a partir de `googol/`:

   ```
   WEB_SSL_CERTFILE=config/certs/cert.pem
   WEB_SSL_KEYFILE=config/certs/key.pem
   ```

3. Arrancar o servidor Web como antes (`python -m web.main`): a mensagem diz `(https)`. Abrir `https://<IP desta máquina>:8000`. Como o certificado não foi assinado por uma autoridade reconhecida, o browser avisa na primeira vez ("A ligação não é privada"): escolher "Avançado" e "Avançar". A ligação fica cifrada na mesma. Com HTTPS, as estatísticas passam a usar `wss://` sozinhas. **Abrir sempre `https://`:** com HTTPS ligado, o servidor não responde a `http://`, e o browser fica sem resposta.

### Indexar ficheiros do GitHub (OAuth 2.0)

Na página de resultados, o botão **"Indexar 5 ficheiros do GitHub com estes termos"** pesquisa no GitHub (API `/search/code`) os ficheiros que contêm os termos pesquisados e envia os URLs de 5 deles para o início da fila. A API de pesquisa de código do GitHub exige autenticação, que é feita com OAuth 2.0: cada utilizador autoriza o Googol na sua conta do GitHub, sem nunca dar a palavra-passe ao Googol. Para isso, o servidor Web precisa de uma **OAuth App** do GitHub. Sem ela, o botão não aparece e o resto do Googol funciona igual.

1. **Registar a OAuth App** (uma vez), com uma conta do GitHub: <https://github.com/settings/developers> → **OAuth Apps** → **New OAuth App**.
   - *Application name:* por exemplo `Googol`.
   - *Homepage URL:* `http://<IP do servidor Web>:8000`.
   - *Authorization callback URL:* `http://<IP do servidor Web>:8000/github/callback` (com HTTPS ligado, `https://...`). Tem de ser **exatamente** o endereço pelo qual o browser abre o servidor Web: para o GitHub, `127.0.0.1` e `localhost` são endereços diferentes. Este endereço pode ser mudado mais tarde na página da app, sem gerar um secret novo.
   - *Enable Device Flow:* desligado.

   Depois de carregar em **Register application**, a página mostra o **Client ID**. Carregar em **Generate a new client secret** e copiar logo o secret: o GitHub só o mostra uma vez.
2. **No `secrets.env` da máquina do servidor Web** (fora do Git):

   ```
   GITHUB_CLIENT_ID=<Client ID>
   GITHUB_CLIENT_SECRET=<client secret>
   ```

   Sem estas chaves, o servidor Web arranca com o aviso "a indexação de ficheiros do GitHub fica desligada". A chave `GITHUB_HTTP_TIMEOUT` do `googol.env` define quanto tempo espera por cada pedido ao GitHub.
3. **Usar:** pesquisar e carregar no botão. Da primeira vez, o browser vai ao GitHub, que pede para autorizar o Googol, e volta à mesma pesquisa; carregar outra vez no botão. A página mostra os URLs enviados, e os ficheiros aparecem nas pesquisas depois de os downloaders os processarem (normalmente poucos segundos). A autorização fica guardada no servidor Web até ele reiniciar; depois, o botão volta a passar pelo GitHub (sem perguntar nada, se a app já estiver autorizada). O GitHub limita a pesquisa de código a cerca de 10 pedidos por minuto: acima disso, a página mostra quanto esperar.

### Análise por IA (OpenRouter)

Na primeira página de resultados, a caixa **"Análise por IA"** mostra um pequeno texto, gerado por um modelo de IA a partir dos títulos e das citações dos 10 resultados. A página aparece logo; a análise chega uns segundos depois, pedida pelo JavaScript da página (precisa de JavaScript ativo). Usamos o [OpenRouter](https://openrouter.ai), com modelos gratuitos. Sem chave, a caixa não aparece e o resto do Googol funciona igual.

1. **Criar a chave** (uma vez): criar uma conta em <https://openrouter.ai> e, em <https://openrouter.ai/settings/keys>, carregar em **Create API Key**. Não é preciso pôr créditos: os modelos `:free` são gratuitos, com um limite de cerca de 50 pedidos por dia e 20 por minuto.
2. **No `secrets.env` da máquina do servidor Web** (fora do Git):

   ```
   OPENROUTER_API_KEY=<chave>
   ```

   Sem ela, o servidor Web arranca com o aviso "a análise por IA fica desligada".
3. **Configuração** (no `googol.env`, já preenchida):
   - `AI_MODEL`: os modelos, separados por vírgulas, o preferido primeiro. Se um falhar (em baixo ou sem pedidos livres), o OpenRouter tenta o seguinte. Os modelos gratuitos vão e vêm: se a análise falhar sempre, escolher outros em <https://openrouter.ai/models?max_price=0>;
   - `AI_API_URL`: o endpoint de chat completions. O formato é o mesmo na OpenAI e no Ollama, por isso trocar de fornecedor é mudar o URL, o modelo e a chave;
   - `AI_HTTP_TIMEOUT`: segundos até desistir de um pedido;
   - `AI_REASONING`: `true` ou `false` liga ou desliga o raciocínio dos modelos que o têm; vazio não envia o parâmetro (para outros fornecedores).

A análise de cada pesquisa fica guardada no servidor Web até ele reiniciar: recarregar a página, ou repetir a pesquisa noutro browser, não gasta outro pedido.

### No dia da defesa (2 máquinas)

A checklist pede 2 máquinas: a **máquina 1** corre a Queue, a Gateway, o barrel 1, um downloader e o cliente de consola; a **máquina 2** corre o barrel 2, o servidor Web e o browser. A checklist também aceita um portátil com uma VM: uma VM Linux com o seu próprio IP (ex.: no OrbStack ou no UTM) serve de máquina 2, instalada como qualquer outra máquina, seguindo este README (foi assim que fizemos o primeiro ensaio, testes W26 a W31; o ensaio final foi com duas máquinas ligadas pelo Tailscale, testes W48 a W51). Ao chegar à sala:

1. Ligar as duas máquinas à mesma rede (ou à mesma VPN, ex.: Tailscale) e ver o IP de cada uma.
2. **Nas duas máquinas**, no `googol.env`: `GATEWAY_HOST` e `QUEUE_HOST` com o IP da máquina 1 (ou as variáveis de ambiente com o mesmo nome).
3. Em cada barrel: `BARREL_HOST` com o IP da máquina onde ele corre (`barrel1.env` com o IP da máquina 1, `barrel2.env` com o da máquina 2). Numa máquina Windows, confirmar que as portas não estão reservadas (secção *Configuração*).
4. **Na máquina 2**, para o HTTPS: gerar o certificado com o IP dela nessa rede (secção anterior, passo 1) e preencher o `secrets.env` (passo 2).
5. Na OAuth App do GitHub, o *Authorization callback URL* tem de ser o do servidor Web nessa rede: `https://<IP da máquina 2>:8000/github/callback` (secção *Indexar ficheiros do GitHub*). E o `secrets.env` da máquina 2 tem de ter o `GITHUB_CLIENT_ID`, o `GITHUB_CLIENT_SECRET` e a `OPENROUTER_API_KEY`.
6. Arrancar, pela ordem da secção *Arranque*: na máquina 1, a Queue, a Gateway, o barrel 1 e o downloader; na máquina 2, o barrel 2 e o servidor Web. Abrir o browser da máquina 2 em `https://<IP da máquina 2>:8000` e o cliente de consola na máquina 1.
7. Confirmar: o downloader diz `indexado em 2 barrel(s)`, o painel da página inicial mostra os 2 barrels, e uma pesquisa feita no cliente de consola aparece no top 10 da Web.

Se o downloader continuar em `indexado em 1 barrel(s)`, ou o browser não abrir a página, a firewall da máquina 2 está a bloquear as ligações. Em Windows, a firewall trata de forma diferente as redes públicas e as privadas, e o Tailscale conta como privada. Para abrir as portas do barrel 2 e do servidor Web, num PowerShell de administrador:

```powershell
New-NetFirewallRule -DisplayName "Googol" -Direction Inbound -Protocol TCP -LocalPort 8000,50062 -Action Allow
```

No fim, a regra apaga-se com `Remove-NetFirewallRule -DisplayName "Googol"`.

### Testes

A partir da raiz do projeto, com o ambiente ativo e o código gRPC gerado:

```bash
python -m pytest tests
```

Os testes não precisam de nenhum componente a correr. Mais detalhes em [tests/README.md](tests/README.md).

## Documentação

O relatório da Meta 2 é o [RELATORIO_META2.md](RELATORIO_META2.md); o da Meta 1, que explica o motor distribuído usado pela Web, é o [RELATORIO.md](RELATORIO.md). Cada um tem também uma versão em HTML (`RELATORIO_META2.html` e `RELATORIO.html`), que abre em qualquer browser, sem internet, com os diagramas desenhados. No repositório Git há também a pasta `docs/` (rascunho do relatório, decisões, plano de trabalho) e a `aulas/` (fichas das aulas práticas: a Ficha 3 resolvida, base da Meta 1, e as fichas 4, 5 e 6, base da Meta 2), que não fazem parte da entrega.
