"""Testes da leitura da configuração (``googol/config.py``), com foco nos segredos.

O ficheiro de segredos verdadeiro (``config/secrets.env``) nunca é usado: cada
teste aponta o ``SECRETS_CONFIG`` para um ficheiro temporário, ou para um que
não existe, para o resultado não depender do que cada um tem na sua máquina.
"""
import pytest
from dotenv import dotenv_values

import config

KEY = "GITHUB_CLIENT_SECRET"


@pytest.fixture(autouse=True)
def no_env_secret(monkeypatch):
    """Garante que a chave não vem de uma variável de ambiente da máquina."""
    monkeypatch.delenv(KEY, raising=False)


def use_secrets_file(monkeypatch, path):
    """Faz o ``load_config`` ler os segredos de ``path`` em vez do ficheiro real."""
    monkeypatch.setattr(config, "SECRETS_CONFIG", str(path))


def test_sem_ficheiro_de_segredos_arranca_e_a_chave_fica_em_falta(monkeypatch, tmp_path):
    use_secrets_file(monkeypatch, tmp_path / "nao_existe.env")
    cfg = config.load_config()
    assert config.optional(cfg, KEY) is None
    # O resto da configuração continua a ser lida
    assert config.get(cfg, "GATEWAY_PORT")


def test_le_a_chave_do_ficheiro_de_segredos(monkeypatch, tmp_path):
    secrets = tmp_path / "secrets.env"
    secrets.write_text(f"{KEY}=abc123\n", encoding="utf-8")
    use_secrets_file(monkeypatch, secrets)
    assert config.optional(config.load_config(), KEY) == "abc123"


def test_chave_vazia_conta_como_em_falta(monkeypatch, tmp_path):
    # É o caso de quem copiou o secrets.env.example e não preencheu a chave
    secrets = tmp_path / "secrets.env"
    secrets.write_text(f"{KEY}=\n", encoding="utf-8")
    use_secrets_file(monkeypatch, secrets)
    assert config.optional(config.load_config(), KEY) is None


def test_variavel_de_ambiente_sobrepoe_se_ao_ficheiro(monkeypatch, tmp_path):
    secrets = tmp_path / "secrets.env"
    secrets.write_text(f"{KEY}=do_ficheiro\n", encoding="utf-8")
    use_secrets_file(monkeypatch, secrets)
    monkeypatch.setenv(KEY, "do_ambiente")
    assert config.optional(config.load_config(), KEY) == "do_ambiente"


def test_exemplo_nao_tem_valores():
    # O exemplo vai para o Git: nenhuma chave pode ter valor preenchido
    example = config.SECRETS_CONFIG + ".example"
    values = dotenv_values(example)
    assert values, "o secrets.env.example devia ter as chaves"
    assert all(not v for v in values.values())



# --- Espera máxima para voltar a ligar (RECONNECT_BACKOFF, issue #66) -------

def test_espera_para_voltar_a_ligar_lida_do_googol_env():
    assert config.reconnect_backoff(config.load_config()) > 0


def test_espera_para_voltar_a_ligar_invalida_termina_com_mensagem():
    with pytest.raises(SystemExit) as error:
        config.reconnect_backoff({"RECONNECT_BACKOFF": "cinco"})
    assert "RECONNECT_BACKOFF tem de ser um número" in str(error.value)


def test_canal_com_espera_maxima_funciona():
    # O canal criado pela função liga e faz pedidos como um canal normal
    from test_web_models import FakeGateway, start_server
    import googol_pb2
    import googol_pb2_grpc

    server, address = start_server(FakeGateway())
    channel = config.channel(address, 1)
    try:
        stub = googol_pb2_grpc.GatewayStub(channel)
        response = stub.GetBacklinks(googol_pb2.Url(url="https://a.pt/"), timeout=2)
        assert list(response.urls) == ["https://b.pt/", "https://c.pt/"]
    finally:
        channel.close()
        server.stop(grace=None)


def test_segundo_servidor_na_mesma_porta_termina_com_mensagem():
    # Issue #70: com o SO_REUSEPORT do gRPC, o segundo arrancava sem erro na mesma porta
    first = config.server(1)
    port = config.listen(first, 0, "o primeiro")
    first.start()
    try:
        with pytest.raises(SystemExit) as error:
            config.listen(config.server(1), port, "o barrel 2")
        assert f"porta {port}" in str(error.value)
        assert "o barrel 2 já está a correr?" in str(error.value)
    finally:
        first.stop(grace=None)


class PortZeroServer:
    """Servidor falso: o add_insecure_port devolve 0 sem exceção, como algumas versões do grpcio."""

    def add_insecure_port(self, address):
        return 0


def test_porta_zero_sem_excecao_tambem_termina_com_mensagem():
    with pytest.raises(SystemExit) as error:
        config.listen(PortZeroServer(), 50062, "a Gateway")
    assert "a Gateway já está a correr?" in str(error.value)


def test_servidor_reiniciado_volta_a_abrir_a_mesma_porta():
    # Um barrel que cai e volta a arrancar tem de conseguir a porta logo, mesmo
    # depois de ter tido ligações (a porta pode ficar uns segundos em TIME_WAIT)
    from test_web_models import FakeGateway
    import googol_pb2
    import googol_pb2_grpc

    first = config.server(1)
    googol_pb2_grpc.add_GatewayServicer_to_server(FakeGateway(), first)
    port = config.listen(first, 0, "o primeiro")
    first.start()
    channel = config.channel(f"127.0.0.1:{port}", 1)
    googol_pb2_grpc.GatewayStub(channel).GetBacklinks(googol_pb2.Url(url="https://a.pt/"), timeout=2)
    channel.close()
    first.stop(grace=None).wait()

    second = config.server(1)
    try:
        assert config.listen(second, port, "o segundo") == port
    finally:
        second.stop(grace=None)
