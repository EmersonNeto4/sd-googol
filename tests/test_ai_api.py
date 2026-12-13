"""Testes da integração com a API de IA (``googol/web/ai_api.py``).

Nenhum teste contacta o serviço de IA: o ``requests.post`` é substituído pelo
``FakeRequest`` do ``test_github_api.py``, que regista o pedido e devolve uma
resposta escolhida pelo teste.
"""
import pytest
import requests

from test_github_api import FakeRequest, FakeResponse
from web import ai_api
from web.ai_api import AIError

URL = "https://openrouter.ai/api/v1/chat/completions"
KEY = "chave-de-teste"
MODEL = "modelo:free"
RESULTS = [
    {"title": "Universidade de Coimbra", "quote": "A universidade mais antiga de Portugal."},
    {"title": "", "quote": "Página sem título."},
]


def completion(text):
    """Corpo de uma resposta de sucesso do chat completions."""
    return {"id": "gen-1", "model": MODEL,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}}]}


@pytest.fixture
def fake_post(monkeypatch):
    """Substitui o ``requests.post``, com uma resposta de sucesso por omissão."""
    fake = FakeRequest(FakeResponse(json_data=completion("  Uma análise curta.  ")))
    monkeypatch.setattr(ai_api.requests, "post", fake)
    return fake


def analyse(**kwargs):
    messages = ai_api.build_messages("universidade coimbra", RESULTS)
    return ai_api.analyse(URL, KEY, [MODEL], messages, timeout=20, **kwargs)


# --- mensagens ----------------------------------------------------------------

def test_mensagens_tem_as_instrucoes_e_os_dados():
    system, user = ai_api.build_messages("universidade coimbra", RESULTS)
    assert system == {"role": "system", "content": ai_api.SYSTEM_PROMPT}
    assert "português europeu" in system["content"]
    assert user["role"] == "user"
    assert "Termos da pesquisa: universidade coimbra" in user["content"]
    assert "1. Universidade de Coimbra: A universidade mais antiga de Portugal." in user["content"]
    assert "2. (sem título): Página sem título." in user["content"]


def test_mensagens_so_levam_os_primeiros_10_resultados():
    results = [{"title": f"Página {i}", "quote": "citação"} for i in range(15)]
    user = ai_api.build_messages("x", results)[1]["content"]
    assert "10. Página 9" in user
    assert "Página 10" not in user


# --- pedido e resposta --------------------------------------------------------

def test_devolve_o_texto_sem_espacos_a_volta(fake_post):
    assert analyse() == "Uma análise curta."


def test_pedido_com_chave_modelo_mensagens_e_timeout(fake_post):
    analyse()
    url, kwargs = fake_post.calls[0]
    assert url == URL
    assert kwargs["headers"]["Authorization"] == f"Bearer {KEY}"
    assert kwargs["timeout"] == 20
    assert kwargs["json"]["model"] == MODEL
    assert kwargs["json"]["messages"][0]["role"] == "system"
    # Sem reasoning=..., o parâmetro não é enviado (outros fornecedores não o conhecem)
    assert "reasoning" not in kwargs["json"]
    # Com um só modelo, não há reservas
    assert "models" not in kwargs["json"]


def test_modelos_de_reserva_vao_no_campo_models(fake_post):
    messages = ai_api.build_messages("x", RESULTS)
    ai_api.analyse(URL, KEY, ["a:free", "b:free", "c:free"], messages, timeout=20)
    payload = fake_post.calls[0][1]["json"]
    assert payload["model"] == "a:free"
    assert payload["models"] == ["b:free", "c:free"]


def test_resposta_de_um_modelo_de_reserva_fica_no_log(fake_post, capsys):
    fake_post.result = FakeResponse(json_data={**completion("Texto."), "model": "b:free"})
    messages = ai_api.build_messages("x", RESULTS)
    assert ai_api.analyse(URL, KEY, ["a:free", "b:free"], messages, timeout=20) == "Texto."
    assert "o modelo a:free falhou, respondeu o b:free" in capsys.readouterr().out


@pytest.mark.parametrize("value", [True, False])
def test_reasoning_so_e_enviado_quando_pedido(fake_post, value):
    analyse(reasoning=value)
    assert fake_post.calls[0][1]["json"]["reasoning"] == {"enabled": value}


# --- falhas -------------------------------------------------------------------

def test_timeout(fake_post):
    fake_post.result = requests.Timeout()
    with pytest.raises(AIError, match="não respondeu em 20 s"):
        analyse()


def test_falha_de_rede(fake_post):
    fake_post.result = requests.ConnectionError()
    with pytest.raises(AIError, match="contactar o serviço de IA"):
        analyse()


@pytest.mark.parametrize("status, message", [
    (401, "chave do serviço de IA foi recusada"),
    (402, "não tem créditos"),
    (429, "Limite de pedidos"),
])
def test_codigos_de_erro_conhecidos(fake_post, status, message):
    fake_post.result = FakeResponse(status_code=status, json_data={"error": {"message": "x", "code": status}})
    with pytest.raises(AIError, match=message):
        analyse()


def test_erro_com_mensagem_do_servico(fake_post):
    fake_post.result = FakeResponse(status_code=400, json_data={"error": {"message": "model not found"}})
    with pytest.raises(AIError, match="model not found"):
        analyse()


def test_erro_com_http_200(fake_post):
    # O OpenRouter pode responder 200 com um "error" quando falha o fornecedor do modelo
    fake_post.result = FakeResponse(json_data={"error": {"message": "Provider returned error", "code": 502}})
    with pytest.raises(AIError, match="Provider returned error"):
        analyse()


def test_erro_sem_detalhes(fake_post):
    fake_post.result = FakeResponse(status_code=503, json_data={})
    with pytest.raises(AIError, match="503"):
        analyse()


@pytest.mark.parametrize("response", [
    FakeResponse(invalid_json=True),
    FakeResponse(json_data=["não", "é", "um", "objeto"]),
])
def test_resposta_invalida(fake_post, response):
    fake_post.result = response
    with pytest.raises(AIError, match="inválida"):
        analyse()


@pytest.mark.parametrize("body", [
    {"choices": []},
    {"choices": [{"message": {}}]},
    {},
])
def test_resposta_sem_texto(fake_post, body):
    fake_post.result = FakeResponse(json_data=body)
    with pytest.raises(AIError, match="sem texto"):
        analyse()


@pytest.mark.parametrize("content", [None, "", "   "])
def test_modelo_devolve_texto_vazio(fake_post, content):
    # Acontece com modelos que gastam os tokens todos a "pensar"
    fake_post.result = FakeResponse(json_data=completion(content))
    with pytest.raises(AIError, match="nenhum texto"):
        analyse()
