/*
 * Estatísticas em tempo real, na página inicial.
 *
 * Abre o WebSocket quando a página carrega (como no exercício 3 da ficha 6) e
 * desenha cada mensagem que o servidor envia. Este código nunca pede as
 * estatísticas: o servidor Web envia uma mensagem sempre que elas mudam
 * (server push), e uma logo que o browser se liga.
 *
 * Mensagens (JSON):
 *   {"top": [{"query", "count"}], "barrels": [{"id", "index_size", "avg_tenths"}]}
 *   {"error": "..."}  quando o servidor Web perdeu a ligação à Gateway
 *
 * O texto é posto com textContent e nunca com innerHTML: as pesquisas do top 10
 * foram escritas por utilizadores, e com textContent nunca são interpretadas
 * como HTML.
 */

// Se o WebSocket cair (ex.: o servidor Web reiniciou), volta a ligar ao fim deste tempo.
// Não é polling: não pergunta se há novidades, só repõe o canal por onde o servidor
// as envia (como o reconnectDelay do cliente STOMP da ficha 6).
const RECONNECT_DELAY_MS = 2000;

function connect() {
    // wss:// quando a página veio por HTTPS: o WebSocket tem de ter a mesma segurança
    const protocol = window.location.protocol === "https:" ? "wss://" : "ws://";
    const socket = new WebSocket(protocol + window.location.host + "/ws/stats");

    socket.onopen = () => setStatus("Ligado: atualiza sempre que algo muda.");
    socket.onmessage = (event) => show(JSON.parse(event.data));
    socket.onclose = () => {
        setStatus("Ligação ao servidor perdida: a voltar a ligar...");
        setTimeout(connect, RECONNECT_DELAY_MS);
    };
}

function setStatus(text) {
    document.getElementById("stats-status").textContent = text;
}

// Desenha uma mensagem: o top 10 e a tabela dos barrels ativos
function show(data) {
    const top = document.getElementById("stats-top");
    const barrels = document.getElementById("stats-barrels");

    if (data.error) {
        // Sem ligação à Gateway: não se mostram dados antigos como se fossem atuais
        setStatus(data.error);
        top.replaceChildren();
        barrels.replaceChildren();
        return;
    }

    setStatus("Atualizado às " + new Date().toLocaleTimeString("pt-PT") + ".");

    if (data.top.length === 0) {
        top.replaceChildren(element("li", "(ainda não há pesquisas)"));
    } else {
        top.replaceChildren(...data.top.map(
            (item) => element("li", item.query + " (" + item.count + (item.count === 1 ? " vez)" : " vezes)"))));
    }

    if (data.barrels.length === 0) {
        barrels.replaceChildren(row(["(nenhum)", "", ""]));
    } else {
        // Tempo médio com 2 casas decimais, como no cliente de consola
        barrels.replaceChildren(...data.barrels.map(
            (barrel) => row(["Barrel " + barrel.id, barrel.index_size, barrel.avg_tenths.toFixed(2)])));
    }
}

// Um elemento HTML com texto (textContent: o texto nunca é interpretado como HTML)
function element(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
}

// Uma linha da tabela, com uma célula por valor
function row(values) {
    const tr = document.createElement("tr");
    values.forEach((value) => tr.appendChild(element("td", String(value))));
    return tr;
}

window.addEventListener("load", connect);
