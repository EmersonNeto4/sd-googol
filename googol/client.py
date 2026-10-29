"""Cliente do Googol: a interface de linha de comandos para o utilizador.

O cliente só fala com a Gateway. Limita-se a mostrar um menu e a chamar os
métodos remotos da Gateway.

Arranque, a partir de ``googol/``::

    python client.py
"""
import grpc

import config
import googol_pb2
import googol_pb2_grpc

# Segundos até desistir de um pedido à Gateway (sem isto, uma Gateway presa prendia o cliente)
RPC_TIMEOUT = 5

MENU = """
--- Googol ---
1. Indexar um URL
2. Pesquisar
3. Estatísticas em tempo real
0. Sair"""


def index_url(gateway):
    """Pede um URL e envia-o à Gateway, que o põe no início da fila."""
    url = input("URL: ").strip()
    # Como na ficha 3: só aceitamos endereços web
    if not (url.startswith("http://") or url.startswith("https://")):
        print("O URL tem de começar por http:// ou https://")
        return
    gateway.IndexUrl(googol_pb2.Url(url=url), timeout=RPC_TIMEOUT)
    print(f"URL enviado para indexar: {url}")


def run():
    """Liga-se à Gateway e mostra o menu até o utilizador sair."""
    cfg = config.load_config()
    channel = grpc.insecure_channel(config.address(cfg, "gateway"))
    gateway = googol_pb2_grpc.GatewayStub(channel)

    try:
        while True:
            print(MENU)
            option = input("Opção: ").strip()
            if option == "1":
                index_url(gateway)
            elif option == "2":
                print("(por fazer)")
            elif option == "3":
                print("(por fazer)")
            elif option == "0":
                break
            else:
                print("Opção inválida")
    except (KeyboardInterrupt, EOFError):
        # Ctrl+C (ou Ctrl+D) em qualquer altura: sair sem mostrar um erro
        print()
    print("A encerrar o cliente...")
    channel.close()


if __name__ == "__main__":
    run()
