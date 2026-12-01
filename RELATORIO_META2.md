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

## 2. WebSockets

<!-- ~250 palavras (Gonçalo). Do stream gRPC SubscribeStats ao browser: uma subscrição,
     a fila e a tarefa de envio, o endpoint /ws/stats, o stats.js, as falhas. -->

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
