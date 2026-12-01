"""Leitura da configuração do Googol a partir de ficheiros ``.env``.

Usa a biblioteca ``python-dotenv``, o equivalente em Python aos ficheiros
``.properties`` do Java: uma ``CHAVE=valor`` por linha e ``#`` para comentários.

Cada componente lê sempre ``config/googol.env`` (partilhado, igual em todas as
máquinas) e, quando tem várias instâncias, o ficheiro da sua instância, passado
na linha de comandos::

    python barrel.py config/barrel1.env

Mudar endereços ou portas é só editar estes ficheiros: o código não muda.

Os segredos (chaves de APIs externas, como o *client secret* do GitHub) ficam
noutro ficheiro, ``config/secrets.env``, que o Git ignora: os outros ``.env``
vão para o repositório e nunca podem ter segredos. O ficheiro é opcional. Cada
um cria o seu a partir de ``config/secrets.env.example``, e sem ele só ficam
desativadas as funcionalidades que precisam dos segredos.
"""
import os
import sys

import grpc
from dotenv import dotenv_values

CONFIG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config")
SHARED_CONFIG = os.path.join(CONFIG_DIR, "googol.env")
SECRETS_CONFIG = os.path.join(CONFIG_DIR, "secrets.env")


def _read(path):
    """Lê um ficheiro ``.env`` para um dict.

    O ``dotenv_values`` devolve um dict vazio, sem erro, quando o ficheiro não
    existe. Verificamos antes para que um nome mal escrito termine logo com uma
    mensagem clara, em vez de dar uma chave em falta mais tarde.
    """
    if not os.path.isfile(path):
        sys.exit(f"Erro: não encontrei o ficheiro de configuração '{path}'")
    return dotenv_values(path)


def load_config(instance_path=None):
    """Junta as quatro fontes da configuração, cada uma por cima da anterior.

    1. ``config/googol.env``, partilhado;
    2. ``config/secrets.env``, os segredos, se o ficheiro existir;
    3. o ficheiro da instância (ex.: ``config/barrel1.env``), se for dado;
    4. as variáveis de ambiente, para mudar um valor só numa execução, ex.:
       ``GATEWAY_HOST=192.168.1.10 python barrel.py config/barrel1.env``.
    """
    config = _read(SHARED_CONFIG)
    # Ao contrário dos outros ficheiros, a falta deste não é um erro
    if os.path.isfile(SECRETS_CONFIG):
        config.update(dotenv_values(SECRETS_CONFIG))
    if instance_path:
        config.update(_read(instance_path))
    config.update(os.environ)
    return config


def get(config, key):
    """Valor de uma chave obrigatória; termina com uma mensagem clara se faltar."""
    value = config.get(key)
    if value is None:
        sys.exit(f"Erro: falta a chave '{key}' na configuração")
    return value


def optional(config, key):
    """Valor de uma chave opcional, ou ``None`` se faltar ou estiver vazia.

    Serve para os segredos: o ``secrets.env.example`` tem as chaves sem valor,
    por isso uma chave vazia conta como em falta. Quem chama decide o que fazer
    sem ela (normalmente, desativar a funcionalidade e avisar o utilizador).
    """
    return config.get(key) or None


def address(config, service):
    """Endereço ``host:port`` de um serviço, ex.: ``address(config, "gateway")``.

    Lê as chaves ``<SERVIÇO>_HOST`` e ``<SERVIÇO>_PORT`` (ex.: ``GATEWAY_HOST``).
    """
    prefix = service.upper()
    return f"{get(config, prefix + '_HOST')}:{get(config, prefix + '_PORT')}"


def reconnect_backoff(config):
    """Espera máxima, em segundos, entre tentativas de voltar a ligar a um serviço (``RECONNECT_BACKOFF``).

    Termina com uma mensagem clara se o valor não for um número.
    """
    try:
        return float(get(config, "RECONNECT_BACKOFF"))
    except ValueError:
        sys.exit("Erro: valor inválido na configuração: RECONNECT_BACKOFF tem de ser um número de segundos")


def channel(address, backoff):
    """Canal gRPC para ``address``, que volta a ligar depressa depois de uma falha longa.

    Quando não consegue ligar, um canal gRPC volta a tentar com espera
    exponencial, que por omissão chega aos 120 s; enquanto espera, os pedidos
    falham logo, mesmo com o serviço de volta. Medido no servidor Web (teste
    W22): com a Gateway em baixo 4 minutos, só voltava a falar com ela 63 s
    depois de ela voltar; com este limite, 5 s. Todos os componentes criam os
    canais que ficam abertos muito tempo com esta função, para a opção estar
    num só sítio (issue #66).

    :param address: ``host:port`` do serviço.
    :param backoff: espera máxima entre tentativas, em segundos (``reconnect_backoff``).
    """
    return grpc.insecure_channel(address, options=[("grpc.max_reconnect_backoff_ms", int(backoff * 1000))])
