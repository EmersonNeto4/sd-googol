# Googol — Mini Guia do Projeto (SD, Meta 1)

Notas da aula de 2026-10-20 sobre a arquitetura do projeto.

## Índice

1. [Quadros da aula](#quadros-da-aula)
2. [Arquitetura geral](#arquitetura-geral)
3. [Componentes](#componentes)
   - [Cliente](#cliente)
   - [Gateway](#gateway)
   - [Queue (fila de URLs)](#queue-fila-de-urls)
   - [Downloaders](#downloaders)
   - [Storage Barrels (SB)](#storage-barrels-sb)
4. [Estrutura do índice](#estrutura-do-índice)
5. [Pesquisa](#pesquisa)
6. [Estatísticas](#estatísticas)
7. [Métodos RPC da Gateway](#métodos-rpc-da-gateway)
8. [Checklist](#checklist)

---

## Quadros da aula

**Figura 1:** arquitetura inicial (Queue, Downloader, Gateway, Barrels, Clientes) e estrutura do índice

![Figura 1](img/quadro1.jpeg)

**Figura 2:** estatísticas (Top 10, barrels ativos), falha de um barrel e interseção dos termos de pesquisa

![Figura 2](img/quadro2.jpeg)

**Figura 3:** versão final, com a Queue de 2 filas e os métodos RPC da Gateway

![Figura 3](img/quadro3.jpeg)

---

## Arquitetura geral

```mermaid
%%{init: {"theme": "dark"}}%%
flowchart TD
    C1["Cliente"] -->|RPC| GW["Gateway"]
    C2["Cliente"] -->|RPC| GW
    GW -->|RPC| Q["Queue (Fila + EmProc)"]
    D["Downloaders"] -->|pedir URL| Q
    D -->|novos URLs| Q
    D --> SB1[("SB1")]
    D --> SB2[("SB2")]
    D --> SB3[("SB3")]
    SB1 -->|RPC| GW
    SB2 -->|RPC| GW
    SB3 -->|RPC| GW
```

> Para confirmar que a estrutura do projeto está correta, podemos gerar este diagrama em **Mermaid** (por exemplo, pedindo-o ao Claude) e comparar com o quadro.

---

## Componentes

### Cliente

- Comunica **apenas com a Gateway**, por RPC.
- Pode pedir para indexar um URL: esse URL é inserido **no início da fila**, como se tivesse prioridade.
- Pode pesquisar termos e ver as estatísticas.

### Gateway

- É o ponto de entrada de todos os clientes.
- Mantém a lista dos barrels ativos (`[SB1, SB2, SB3]`).
- Reencaminha pedidos para a Queue (indexar) e para os Barrels (pesquisar).

### Queue (fila de URLs)

A Queue tem **2 filas**:

| Fila | Conteúdo |
|------|----------|
| **Fila** | URLs por processar |
| **EmProc** | URLs que estão a ser processados, cada um com um *timer* |

- Se um URL não acabar de ser processado (erro no downloader ou fim do *timer*), **volta a ser adicionado à fila de URLs por processar**.

### Downloaders

- Há vários a correr em paralelo.
- Pedem um URL à Queue, fazem o download e o *parsing* da página e enviam:
  - os **novos URLs** encontrados (links `<a href="...">`) para a Queue;
  - a **informação indexada** para **todos** os Storage Barrels.

### Storage Barrels (SB)

- Têm de estar **balanceados** quanto à informação que guardam, ou seja, estão **sempre no mesmo ponto**.
- **Não podem partilhar o mesmo ficheiro de texto**: cada barrel tem a sua própria persistência.
- Quando um barrel vai abaixo, perde informação. Quando volta, tem de **recuperar até ficar no mesmo ponto que os outros** (sincronizar o intervalo `t1 → t2` em que esteve em baixo).
- **Grupos de 2:** têm de aplicar a **exclusão de stopwords**, mas podem usar listas já existentes na net.

---

## Estrutura do índice

**Índice invertido** (palavra → páginas onde aparece):

```json
{
  "noticias": [0, 1, "URL3"],
  "escola":   ["URL3"]
}
```

**Informação de cada página:**

```json
{
  "0": {
    "url": "...",
    "title": "...",
    "citação": "..."
  }
}
```

**Ligações para cada página** (que páginas apontam para um URL):

```json
{
  "URL1": ["URL2", "URL3", "URL4"]
}
```

O número de ligações (`len(...)`) serve para **ordenar os resultados por relevância**: aparece primeiro a página com mais ligações a apontar para ela.

---

## Pesquisa

- Uma pesquisa com vários termos (ex.: `noticias universidade`) devolve a **interseção** das páginas que contêm cada termo.
- Os resultados são ordenados pelo número de ligações para a página.
- São mostrados **10 resultados de cada vez**, com paginação (`nextPage`).
- Cada resultado mostra: **URL**, **título** e **citação**.

---

## Estatísticas

- **Top 10** das pesquisas mais comuns.
- Lista dos **barrels ativos**, com o tamanho do índice e o tempo médio de resposta de cada um:

| Barrel | Tamanho do índice | Tempo médio |
|--------|-------------------|-------------|
| SB1 | 10000 | 15 |
| SB2 | 10000 | 23 |
| SB3 | 9040 | 25 |

- Atualizadas **sempre que há uma alteração**.
- Só é notificado o cliente que as está a ver, **por subscrição (*callback*) e não por *refresh***.
- Quando o cliente acaba de ver, **cancela a subscrição** das estatísticas.

---

## Métodos RPC da Gateway

| Método | Descrição |
|--------|-----------|
| `gw.indexa(URL)` | Indexar um URL (entra no início da fila) |
| `gw.pesquisa(string)` | Pesquisar um ou mais termos |
| `gw.nextPage()` | Próxima página de resultados (10 de cada vez) |
| `gw.subscribePesquisa(funçãoCallback)` | Subscrever atualizações (ex.: estatísticas) |
| `gw.resultados(r)` | Devolver os resultados ao cliente |

---

## Checklist

- [ ] Queue com 2 filas (por processar / em processamento com *timer*)
- [ ] URLs indexados pelo cliente vão para o início da fila
- [ ] URL com erro ou *timeout* volta à fila
- [ ] Downloaders enviam a informação para todos os barrels
- [ ] Barrels sincronizados, cada um com o seu ficheiro
- [ ] Recuperação de um barrel depois de uma falha
- [ ] Exclusão de stopwords (grupos de 2)
- [ ] Pesquisa com interseção de termos e ordenação por número de ligações
- [ ] Paginação de 10 em 10
- [ ] Estatísticas por subscrição (subscrever / cancelar)
- [ ] Diagrama Mermaid para validar a arquitetura
