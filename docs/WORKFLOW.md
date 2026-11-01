# Plano de trabalho — Meta 1

**Entrega:** domingo, 01/11/2026, até às 23:59, no InforEstudante (ZIP com código, relatório e README)
**Grupo:** Emerson Neto · Gonçalo Bento (grupo de 2: stopwords a partir de lista da net, sem aprendizagem distribuída)

---

## 1. Divisão de tarefas

Segue a 1.ª opção do enunciado (secção 5.3). A defesa é **individual**: cada um tem de perceber a ficha 3, o `.proto` e o fluxo completo, não só a sua parte.

| | Emerson | Gonçalo |
|---|---|---|
| **Componentes** | Queue · Downloaders · multicast fiável para os Barrels | Gateway · componente RPC dos Barrels · Cliente |
| **Funcionalidades** | Indexar URL (com prioridade) · indexação iterativa · título, citação e links · stopwords · fila de 2 filas com timer e reenvio · Barrels sempre iguais e recuperação depois de uma falha | Pesquisa AND · ordenação por backlinks · paginação 10 em 10 · consultar backlinks · estatísticas por subscrição (top 10, barrels ativos, tempos) · failover entre Barrels · retry no cliente |
| **Em conjunto** | `googol.proto`, testes de falhas, relatório, README | |

> A proposta pode ser trocada. O importante é decidir no domingo e não mudar depois.

---

## 2. Plano dia a dia

| Dia | Emerson | Gonçalo | Resultado no fim do dia |
|---|---|---|---|
| **Sáb 24** | Resolver a ficha 3 em `ficha3/` e fazer push | Aceitar o convite, clonar, instalar e correr o código base | Ficha 3 em `main` |
| **Dom 25** | **Juntos (~1h30):** percorrer a ficha 3 linha a linha · escrever `googol/protos/googol.proto` com todos os serviços e mensagens · confirmar a divisão | | `.proto` em `dev` (é o contrato: depois disto cada um trabalha sozinho) |
| **Seg 26** | Queue (2 filas, timer, prioridade) | Barrel: índice invertido, páginas, backlinks, persistência num ficheiro próprio | Cada componente arranca sozinho |
| **Ter 27** | Downloader: parsing, stopwords, envio para N barrels | Gateway (escolha de barrel, paginação) + Cliente CLI | Branches com PR aberto |
| **Qua 28** | **Integração:** juntar tudo em `dev`, testar ponta a ponta com 2 barrels e 2 downloaders | | Pesquisa funciona de ponta a ponta |
| **Qui 29** | Multicast fiável (ACK + retry) e recuperação de um barrel que volta | Estatísticas por subscrição (stream gRPC), tempos por barrel, failover na pesquisa | Todas as funcionalidades feitas |
| **Sex 30** | **Juntos:** testes de falhas (tabela pass/fail) · relatório (≤1200 palavras) · README de execução | | Versão candidata em `dev` |
| **Sáb 31** | **Juntos:** correções · relatório final | | Relatório escrito |
| **Dom 1** | **Juntos:** teste em 2 máquinas (T17) · merge de `dev` para `main` · criar o ZIP a partir de `main` · testar o ZIP numa pasta limpa seguindo só o README · **entregar até às 23:59** | | Entregue |

**Ponto de controlo:** no fim de cada dia, mensagem curta no chat com o que ficou feito, o que falta e se há algum bloqueio.

**Maior risco:** o multicast fiável e a recuperação dos Barrels. Se na quarta à noite a integração não estiver a funcionar, o Gonçalo ajuda nessa parte e as estatísticas ficam para depois.

---

## 3. Regras de git

- **Dois branches fixos:**
  - **`main`:** só versões estáveis, que correm de ponta a ponta. Só recebe merges vindos de `dev` (fim da integração, versão candidata, entrega). O ZIP de entrega sai daqui.
  - **`dev`:** branch de integração. Todo o trabalho entra aqui primeiro.
- **Ninguém faz push direto para `main` nem para `dev`.** Tudo entra por Pull Request, incluindo documentação.
- **Um branch por tarefa, criado a partir de `dev`:** `ficha3`, `feat/queue`, `feat/downloader`, `feat/barrel`, `feat/gateway`, `feat/client`, `fix/...`, `docs/...`.
- **Pull Request para juntar a `dev`.** O outro elemento revê (nem que seja 5 minutos) e faz *Squash and merge*. Rever o código do outro também ajuda a preparar a defesa.
- **Mudanças ao `googol.proto` vão num PR próprio**, com os dois de acordo. Depois do merge, cada um volta a gerar o código gRPC.
- **Antes de começar a trabalhar:** `git switch dev && git pull`, depois `git switch -c feat/...` ou `git rebase dev` no branch que já existe.
- **Commits pequenos**, com mensagens no formato `componente: o que mudou` (ex.: `barrel: ordenar resultados por backlinks`).
- **Nunca fazer commit de** `.venv/`, `__pycache__/`, ficheiros `*_pb2*.py` gerados, nem dos dados dos barrels. O `.gitignore` já trata disso.

### Ciclo típico

```bash
git switch dev && git pull
git switch -c feat/barrel
# ... programar, testar ...
git add -A && git commit -m "barrel: índice invertido e searchWord"
git push -u origin feat/barrel
gh pr create --base dev --fill   # ou pelo site do GitHub (base: dev)
```

---

## 4. "Pronto" quer dizer

- Corre a partir do README, sem passos que só um de nós saiba.
- Lida com a exceção esperada (`grpc.RpcError`, timeout, página que não abre) sem crashar.
- O outro elemento já leu o código no PR.
