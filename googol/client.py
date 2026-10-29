"""Cliente do Googol: a interface de linha de comandos para o utilizador.

O cliente só fala com a Gateway. Limita-se a mostrar um menu e a chamar os
métodos remotos da Gateway.

Arranque, a partir de ``googol/``::

    python client.py
"""
import grpc

import config
import googol_pb2_grpc

MENU = """
--- Googol ---
1. Indexar um URL
2. Pesquisar
3. Estatísticas em tempo real
0. Sair"""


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
                print("(por fazer)")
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
