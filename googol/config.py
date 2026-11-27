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
