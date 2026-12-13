"""Integração com uma API de IA generativa por REST: a análise dos resultados de uma pesquisa.

Usa o formato *chat completions*: um ``POST`` com o modelo e a lista de
mensagens (``system``, com as instruções, e ``user``, com os dados), e a
resposta vem em ``choices[0].message.content``. É o formato do OpenRouter (o
que usamos, com modelos gratuitos), da OpenAI e do endpoint compatível do
Ollama: trocar de fornecedor é só mudar o URL, o modelo e a chave na
configuração.

Como no ``github_api.py``, os pedidos são feitos à mão com o ``requests``, sem
o SDK do fornecedor, como pede o enunciado; e o módulo não lê a configuração
nem depende do FastAPI: recebe tudo por parâmetro.
"""
import requests

# Instruções ao modelo. Texto simples e curto: a página mostra-o tal como vem
# (com textContent), por isso o markdown apareceria com os asteriscos.
SYSTEM_PROMPT = (
    "És o assistente de um motor de pesquisa. Recebes os termos de uma pesquisa e os "
    "resultados encontrados (título e citação de cada página) e escreves uma análise "
    "curta do que os resultados dizem sobre esses termos. Escreve em português europeu, "
    "em 3 a 5 frases, em texto simples, sem markdown, sem listas e sem inventar "
    "informação que não esteja nos resultados."
)

# Resultados enviados ao modelo: os da primeira página
MAX_RESULTS = 10


class AIError(Exception):
    """Falha ao obter a análise. A mensagem pode ser mostrada ao utilizador."""


def build_messages(query, results):
    """Mensagens do pedido: as instruções e os dados da pesquisa.

    :param query: os termos pesquisados, como o utilizador os escreveu.
    :param results: os resultados da primeira página, cada um um ``dict`` com
        ``title`` e ``quote``; só os primeiros ``MAX_RESULTS`` são enviados.
    """
    lines = [f"Termos da pesquisa: {query}", "", "Resultados:"]
    for number, result in enumerate(results[:MAX_RESULTS], start=1):
        lines.append(f"{number}. {result.get('title') or '(sem título)'}: {result.get('quote') or ''}")
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]


def analyse(url, api_key, models, messages, timeout, reasoning=None):
    """Pede ao modelo uma resposta às ``messages`` e devolve o texto.

    :param url: endpoint de chat completions (ex.: o do OpenRouter).
    :param api_key: chave da API, enviada em ``Authorization: Bearer``.
    :param models: lista com os nomes dos modelos, por ordem de preferência
        (ex.: modelos ``:free`` do OpenRouter). O primeiro vai no campo
        ``model``; os outros, se os houver, no campo ``models`` do OpenRouter,
        que os tenta por ordem quando o anterior falha (em baixo, limite de
        pedidos, moderação). Os modelos gratuitos vão e vêm: com reservas, a
        análise não depende de um só. Tudo no mesmo pedido HTTP.
    :param timeout: segundos até desistir do pedido.
    :param reasoning: ``True``/``False`` para ligar ou desligar o raciocínio dos
        modelos que o têm (parâmetro do OpenRouter); ``None`` não o envia, para
        fornecedores que não o conhecem.
    :raises AIError: falha de rede, timeout, resposta de erro, ou sem texto.
    """
    payload = {"model": models[0], "messages": messages, "temperature": 0.2}
    if len(models) > 1:
        payload["models"] = models[1:]
    if reasoning is not None:
        payload["reasoning"] = {"enabled": reasoning}
    try:
        response = requests.post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )
    except requests.Timeout as e:
        raise AIError(f"O serviço de IA não respondeu em {timeout:g} s") from e
    except requests.RequestException as e:
        raise AIError(f"Não foi possível contactar o serviço de IA ({type(e).__name__})") from e

    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise AIError(f"O serviço de IA devolveu uma resposta inválida (HTTP {response.status_code})")
    # Os erros vêm num campo "error" (às vezes com HTTP 200, quando falha o fornecedor do modelo)
    if response.status_code != 200 or "error" in data:
        raise AIError(_error_message(response.status_code, data.get("error")))

    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise AIError("O serviço de IA devolveu uma resposta sem texto") from e
    if not isinstance(text, str) or not text.strip():
        raise AIError("O modelo não devolveu nenhum texto")
    # O campo "model" da resposta diz que modelo respondeu: fica no log quando foi uma reserva
    answered = data.get("model")
    if answered and answered != models[0]:
        print(f"Análise por IA: o modelo {models[0]} falhou, respondeu o {answered}")
    return text.strip()


def _error_message(status, error):
    """Mensagem para o utilizador a partir do código HTTP e do campo ``error`` da resposta."""
    if status == 401:
        return "A chave do serviço de IA foi recusada"
    if status == 402:
        return "A conta do serviço de IA não tem créditos para este modelo"
    if status == 429:
        return "Limite de pedidos ao serviço de IA atingido: tente mais tarde"
    detail = error.get("message") if isinstance(error, dict) else None
    if detail:
        return f"O serviço de IA recusou o pedido: {detail}"
    return f"O serviço de IA respondeu com o código HTTP {status}"
