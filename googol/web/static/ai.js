/*
 * Análise por IA, na página de resultados.
 *
 * A página de resultados chega ao browser sem a análise, porque a IA demora
 * alguns segundos a responder e os resultados não devem ficar à espera dela.
 * Quando a página carrega, este código pede a análise ao servidor Web uma
 * única vez e mostra-a quando chega. Não é polling: é um só pedido por página.
 *
 * Pedido: POST /ai/analysis com o JSON {"q": "<termos>"}. O servidor responde
 *   {"text": "..."}   com a análise (200)
 *   {"error": "..."}  com o motivo, se não a conseguiu gerar (400, 502 ou 503)
 *
 * POST com JSON, e não GET: o browser não deixa outro site fazer este pedido
 * sem autorização do nosso servidor (CORS), por isso só as nossas páginas
 * gastam os pedidos à IA.
 *
 * O texto é posto com textContent e nunca com innerHTML: vem de um modelo de
 * IA, que pode devolver qualquer coisa (até HTML), e com textContent nunca é
 * interpretado como HTML.
 */

async function loadAnalysis() {
    const section = document.getElementById("ai-analysis");
    const text = document.getElementById("ai-text");
    text.textContent = "A gerar a análise dos resultados (demora alguns segundos)...";
    text.className = "hint";

    try {
        const response = await fetch("/ai/analysis", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({q: section.dataset.q}),
        });
        const data = await response.json();
        if (response.ok) {
            text.textContent = data.text;
            text.className = "";
        } else {
            text.textContent = data.error;
            text.className = "error";
        }
    } catch (error) {
        // Servidor Web em baixo, ligação perdida, ou uma resposta que não é JSON
        text.textContent = "Não foi possível obter a análise: o servidor Web não respondeu.";
        text.className = "error";
    }
}

loadAnalysis();
