import grpc
import index_pb2
import index_pb2_grpc

def run():
    # Cria a ligação ao servidor local
    channel = grpc.insecure_channel('localhost:8183')
    stub = index_pb2_grpc.IndexStub(channel)

    print("--- Motor de Busca Distribuído ---")
    print("Insira um URL (http/https) para indexar.")
    print("Insira qualquer outra palavra para pesquisar.")
    print("Prima Ctrl+C para sair.\n")

    while True:
        try:
            comando = input("Input: ").strip()

            if not comando:
                continue

            # Regra definida no passo 8: se começa por http/https, submete o URL
            if comando.startswith("http://") or comando.startswith("https://"):
                stub.putNew(index_pb2.PutNewRequest(url=comando))
                print(f"-> Server: added {comando}")

            # Caso contrário, trata como pesquisa de palavra
            else:
                # Normaliza a pesquisa para minúsculas (correspondendo à limpeza do Robot)
                palavra_pesquisa = comando.lower()
                resposta = stub.searchWord(index_pb2.SearchWordRequest(word=palavra_pesquisa))

                if resposta.urls:
                    print(f"-> Server: {set(resposta.urls)}") # Usa set() para remover eventuais duplicados visuais
                else:
                    print(f"-> Server: Nenhuns resultados encontrados para '{comando}'.")

        except grpc.RpcError as e:
            print(f"Erro gRPC: {e.details()}")
        except KeyboardInterrupt:
            print("\nA encerrar o cliente...")
            break

if __name__=='__main__':
    run()