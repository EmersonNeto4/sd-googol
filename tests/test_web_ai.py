"""Testes da análise por IA no servidor Web: o model ``AIAnalyst`` e a rota ``POST /ai/analysis``.

Nenhum teste contacta o serviço de IA: o ``requests.post`` do ``ai_api`` é
substituído pelo ``FakeRequest`` do ``test_github_api.py``. A Gateway é a falsa
do ``test_web_models.py``.
"""
import pytest
from fastapi.testclient import TestClient

from test_ai_api import completion
from test_github_api import FakeRequest, FakeResponse
from test_web_app import web_test_config
from test_web_models import RETRIES, RETRY_WAIT, RPC_TIMEOUT, FakeGateway, start_server
from web import ai_api
from web.ai_analysis import AIAnalyst, cache_key, parse_models, parse_reasoning
from web.main import create_app
from web.models import Gateway

RESULTS = [{"title": "Universidade de Coimbra", "quote": "Fundada em 1290."}]


@pytest.fixture
def fake_ai(monkeypatch):
    """Simula o serviço de IA, com uma análise de sucesso por omissão."""
    fake = FakeRequest(FakeResponse(json_data=completion("Análise dos resultados.")))
    monkeypatch.setattr(ai_api.requests, "post", fake)
    return fake


# --- model --------------------------------------------------------------------

def analyst(**kwargs):
    return AIAnalyst("https://ia.example/v1", "chave", ["modelo:free"], 5, **kwargs)


def test_chave_da_cache_ignora_espacos_e_maiusculas():
    assert cache_key("  Universidade   Coimbra ") == cache_key("universidade coimbra")


def test_desligado_sem_chave():
    assert not AIAnalyst("https://ia.example/v1", None, ["modelo:free"], 5).enabled
    assert analyst().enabled


def test_sem_resultados_guardados_nao_pede_nada(fake_ai):
    with pytest.raises(LookupError):
        analyst().analysis("coimbra")
    assert fake_ai.calls == []


def test_analise_usa_os_resultados_guardados_e_fica_em_cache(fake_ai):
    ai = analyst(reasoning=False)
    ai.remember_results("Universidade Coimbra", RESULTS)
    assert ai.analysis("universidade  coimbra") == "Análise dos resultados."
    assert ai.analysis("UNIVERSIDADE COIMBRA") == "Análise dos resultados."
    # Um só pedido: a segunda vez veio da cache
    assert len(fake_ai.calls) == 1
    payload = fake_ai.calls[0][1]["json"]
    assert "Universidade de Coimbra: Fundada em 1290." in payload["messages"][1]["content"]
    assert payload["reasoning"] == {"enabled": False}


def test_erro_nao_fica_em_cache(fake_ai):
    ai = analyst()
    ai.remember_results("coimbra", RESULTS)
    fake_ai.result = FakeResponse(status_code=429, json_data={"error": {"message": "rate limited"}})
    with pytest.raises(ai_api.AIError):
        ai.analysis("coimbra")
    fake_ai.result = FakeResponse(json_data=completion("Agora sim."))
    assert ai.analysis("coimbra") == "Agora sim."
    assert len(fake_ai.calls) == 2


def test_resultados_novos_esquecem_a_analise(fake_ai):
    # Mais páginas indexadas: a mesma pesquisa passa a ter outros resultados
    ai = analyst()
    ai.remember_results("coimbra", RESULTS)
    assert ai.analysis("coimbra") == "Análise dos resultados."
    fake_ai.result = FakeResponse(json_data=completion("Análise dos 2 resultados."))
    ai.remember_results("coimbra", RESULTS + [{"title": "Sé Velha", "quote": "Século XII."}])
    assert ai.analysis("coimbra") == "Análise dos 2 resultados."
    assert len(fake_ai.calls) == 2
    assert "Sé Velha: Século XII." in fake_ai.calls[1][1]["json"]["messages"][1]["content"]


def test_mesmos_resultados_mantem_a_analise(fake_ai):
    # Recarregar a página mostra os mesmos resultados: não gasta outro pedido
    ai = analyst()
    ai.remember_results("coimbra", RESULTS)
    ai.analysis("coimbra")
    ai.remember_results("coimbra", [dict(r) for r in RESULTS])
    ai.analysis("coimbra")
    assert len(fake_ai.calls) == 1


def test_resultados_mudam_durante_o_pedido(monkeypatch):
    # A análise dos resultados antigos não pode ficar em cache para os novos
    ai = analyst()
    ai.remember_results("coimbra", RESULTS)
    fake = FakeRequest(FakeResponse(json_data=completion("Análise antiga.")))

    def post_while_results_change(url, **kwargs):
        ai.remember_results("coimbra", [{"title": "Outra", "quote": "Página nova."}])
        return fake(url, **kwargs)

    monkeypatch.setattr(ai_api.requests, "post", post_while_results_change)
    assert ai.analysis("coimbra") == "Análise antiga."
    fake.result = FakeResponse(json_data=completion("Análise nova."))
    monkeypatch.setattr(ai_api.requests, "post", fake)
    assert ai.analysis("coimbra") == "Análise nova."
    assert "Outra: Página nova." in fake.calls[1][1]["json"]["messages"][1]["content"]


def test_mesmos_resultados_durante_o_pedido_mantem_a_cache(monkeypatch):
    # Recarregar a página enquanto a análise está a ser gerada não a deixa fora da cache
    ai = analyst()
    ai.remember_results("coimbra", RESULTS)
    fake = FakeRequest(FakeResponse(json_data=completion("Análise.")))

    def post_while_page_reloads(url, **kwargs):
        ai.remember_results("coimbra", [dict(r) for r in RESULTS])
        return fake(url, **kwargs)

    monkeypatch.setattr(ai_api.requests, "post", post_while_page_reloads)
    ai.analysis("coimbra")
    ai.analysis("coimbra")
    assert len(fake.calls) == 1


def test_caches_tem_tamanho_maximo(fake_ai):
    ai = analyst(max_entries=2)
    for query in ("a", "b", "c"):
        ai.remember_results(query, RESULTS)
    # Saiu a pesquisa usada há mais tempo
    assert not ai.has_results("a")
    assert ai.has_results("b") and ai.has_results("c")
    ai.analysis("b")
    ai.analysis("c")
    ai.remember_results("a", RESULTS)
    ai.analysis("a")
    assert len(ai._analyses) == 2 and "b" not in ai._analyses


def test_guarda_resultados_do_protobuf_so_com_titulo_e_citacao():
    import googol_pb2
    ai = analyst()
    ai.remember_results("x", [googol_pb2.SearchResult(url="https://a.pt/", title="A", quote="citação")])
    assert ai._results["x"] == [{"title": "A", "quote": "citação"}]


@pytest.mark.parametrize("value, expected", [
    ("true", True), ("FALSE", False), ("", None), (None, None), (" true ", True),
])
def test_parse_reasoning(value, expected):
    assert parse_reasoning(value) is expected


@pytest.mark.parametrize("value, expected", [
    ("a:free", ["a:free"]),
    (" a:free , b:free,,c:free ", ["a:free", "b:free", "c:free"]),
])
def test_parse_models(value, expected):
    assert parse_models(value) == expected


@pytest.mark.parametrize("value", ["", " , ", None])
def test_parse_models_sem_nenhum(value):
    with pytest.raises(ValueError, match="AI_MODEL"):
        parse_models(value)


def test_parse_reasoning_invalido():
    with pytest.raises(ValueError, match="AI_REASONING"):
        parse_reasoning("talvez")


# --- rota ---------------------------------------------------------------------

@pytest.fixture
def web(fake_ai):
    """App com a análise ligada, ligada a uma Gateway falsa com 25 resultados."""
    app = create_app(web_test_config(OPENROUTER_API_KEY="chave", AI_REASONING="false"))
    servicer = FakeGateway()
    server, address = start_server(servicer)
    app.state.gateway = Gateway(address, RPC_TIMEOUT, RETRIES, RETRY_WAIT)
    client = TestClient(app)
    client.gateway = servicer
    yield client
    app.state.gateway.close()
    server.stop(grace=None)


def searches(gateway):
    """Pedidos ``Search`` que a Gateway falsa recebeu."""
    return [r for r in gateway.requests if hasattr(r, "terms")]


def test_analise_depois_da_pesquisa(web, fake_ai):
    web.get("/search", params={"q": "zebra"})
    response = web.post("/ai/analysis", json={"q": "zebra"})
    assert response.status_code == 200
    assert response.json() == {"text": "Análise dos resultados."}
    # Os resultados da página 1 foram para o prompt
    assert "Página 0: citação" in fake_ai.calls[0][1]["json"]["messages"][1]["content"]


def test_analise_nao_volta_a_pesquisar_na_gateway(web, fake_ai):
    # Cada pesquisa da página 1 conta para o top 10: a análise não pode contar outra vez
    web.get("/search", params={"q": "zebra"})
    web.post("/ai/analysis", json={"q": "zebra"})
    web.post("/ai/analysis", json={"q": "zebra"})
    assert len(searches(web.gateway)) == 1
    assert len(fake_ai.calls) == 1


def test_sem_pesquisa_feita_nao_ha_analise(web, fake_ai):
    response = web.post("/ai/analysis", json={"q": "nunca pesquisado"})
    assert response.status_code == 400
    assert "error" in response.json()
    assert fake_ai.calls == []


def test_outras_paginas_nao_guardam_resultados(web, fake_ai):
    web.get("/search", params={"q": "zebra", "page": 2})
    assert web.post("/ai/analysis", json={"q": "zebra"}).status_code == 400


def test_pesquisa_sem_resultados_nao_e_analisada(web, fake_ai):
    web.gateway.total = 0
    web.get("/search", params={"q": "nada"})
    assert web.post("/ai/analysis", json={"q": "nada"}).status_code == 400
    assert fake_ai.calls == []


def test_pesquisa_vazia(web, fake_ai):
    assert web.post("/ai/analysis", json={"q": "  "}).status_code == 400
    assert web.post("/ai/analysis", json={}).status_code == 400


def test_falha_da_ia_da_502_com_mensagem(web, fake_ai):
    web.get("/search", params={"q": "zebra"})
    fake_ai.result = FakeResponse(status_code=429, json_data={"error": {"message": "rate limited"}})
    response = web.post("/ai/analysis", json={"q": "zebra"})
    assert response.status_code == 502
    assert "Limite de pedidos" in response.json()["error"]


def test_analise_desligada_sem_chave(fake_ai):
    client = TestClient(create_app(web_test_config()))
    response = client.post("/ai/analysis", json={"q": "zebra"})
    assert response.status_code == 503
    assert fake_ai.calls == []


def test_get_nao_e_aceite(web):
    # Só POST com JSON: um <img src="/ai/analysis?q=..."> noutro site não gasta pedidos
    assert web.get("/ai/analysis", params={"q": "zebra"}).status_code == 405


def test_modelos_da_configuracao_chegam_ao_pedido(fake_ai):
    app = create_app(web_test_config(OPENROUTER_API_KEY="chave", AI_MODEL="a:free, b:free"))
    app.state.ai.remember_results("zebra", RESULTS)
    assert TestClient(app).post("/ai/analysis", json={"q": "zebra"}).status_code == 200
    payload = fake_ai.calls[0][1]["json"]
    assert payload["model"] == "a:free" and payload["models"] == ["b:free"]


def test_ai_model_vazio_termina_com_mensagem():
    with pytest.raises(SystemExit, match="AI_MODEL"):
        create_app(web_test_config(AI_MODEL=" "))


def test_ai_reasoning_invalido_termina_com_mensagem():
    with pytest.raises(SystemExit, match="AI_REASONING"):
        create_app(web_test_config(AI_REASONING="talvez"))


# --- página de resultados -----------------------------------------------------

def test_pagina_mostra_o_bloco_e_carrega_o_ai_js(web, fake_ai):
    page = web.get("/search", params={"q": "zebra"}).text
    assert 'id="ai-analysis" data-q="zebra"' in page
    assert '<script src="/static/ai.js"></script>' in page
    assert "<noscript>" in page
    # A página não espera pela IA: a análise só é pedida depois, pelo ai.js
    assert fake_ai.calls == []


def test_ai_js_servido_como_ficheiro_estatico(web):
    response = web.get("/static/ai.js")
    assert response.status_code == 200
    assert "/ai/analysis" in response.text
    # O texto da IA nunca é interpretado como HTML
    assert "innerHTML" not in response.text.split("*/", 1)[1]


def test_termos_escapados_no_atributo(web):
    # Umas aspas nos termos não podem fechar o atributo data-q
    page = web.get("/search", params={"q": 'a" onmouseover="x'}).text
    assert 'data-q="a&#34; onmouseover=&#34;x"' in page


def test_sem_bloco_noutras_paginas(web):
    page = web.get("/search", params={"q": "zebra", "page": 2}).text
    assert "ai-analysis" not in page and "ai.js" not in page


def test_sem_bloco_sem_resultados(web):
    web.gateway.total = 0
    page = web.get("/search", params={"q": "nada"}).text
    assert "ai-analysis" not in page and "ai.js" not in page


def test_sem_bloco_com_a_gateway_em_baixo(web):
    web.gateway.fail_times = RETRIES
    response = web.get("/search", params={"q": "zebra"})
    assert response.status_code == 503
    assert "ai-analysis" not in response.text


def test_sem_bloco_sem_chave(fake_ai):
    app = create_app(web_test_config())
    servicer = FakeGateway()
    server, address = start_server(servicer)
    app.state.gateway = Gateway(address, RPC_TIMEOUT, RETRIES, RETRY_WAIT)
    try:
        page = TestClient(app).get("/search", params={"q": "zebra"}).text
        assert "zebra" in page and "ai-analysis" not in page and "ai.js" not in page
    finally:
        app.state.gateway.close()
        server.stop(grace=None)
