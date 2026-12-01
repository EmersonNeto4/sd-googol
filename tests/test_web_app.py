"""Testes do servidor Web (``googol/web/main.py`` e ``routes.py``).

Usam o ``TestClient`` do FastAPI, como a ficha 4: faz pedidos HTTP à
aplicação sem arrancar o uvicorn nem abrir uma porta. Não é preciso nenhum
componente do Googol a correr: a página inicial não fala com a Gateway.
"""
from fastapi.testclient import TestClient

from web.main import app
from web.models import Gateway

client = TestClient(app)


def test_pagina_inicial():
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<h1>Googol</h1>" in response.text


def test_pagina_inicial_preparada_para_telemovel():
    # Sem o viewport, o telemóvel mostra a página em miniatura
    assert 'name="viewport"' in client.get("/").text


def test_css_servido_como_ficheiro_estatico():
    page = client.get("/").text
    assert "/static/style.css" in page
    response = client.get("/static/style.css")
    assert response.status_code == 200
    assert "text/css" in response.headers["content-type"]


def test_uma_ligacao_a_gateway_para_toda_a_aplicacao(monkeypatch):
    # Os pedidos usam sempre o mesmo model (o mesmo canal gRPC) e nunca criam outro
    created = []
    original_init = Gateway.__init__

    def counting_init(self, *args, **kwargs):
        created.append(self)
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(Gateway, "__init__", counting_init)
    model = app.state.gateway
    for _ in range(3):
        client.get("/")
    assert isinstance(model, Gateway)
    assert app.state.gateway is model
    assert created == []


def test_pagina_que_nao_existe_da_404():
    assert client.get("/nao-existe").status_code == 404


class ClosingGateway:
    """Model falso que só regista se a ligação foi fechada."""

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_ligacao_a_gateway_fechada_quando_o_servidor_termina():
    # O "with" corre o lifespan: o arranque e, à saída, o fim do servidor
    original = app.state.gateway
    app.state.gateway = spy = ClosingGateway()
    try:
        with TestClient(app):
            assert not spy.closed
        assert spy.closed
    finally:
        app.state.gateway = original
