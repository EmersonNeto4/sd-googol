import grpc
from google.protobuf import empty_pb2
import index_pb2
import index_pb2_grpc
import requests
from bs4 import BeautifulSoup as jsoup

def run():
    # Create a gRPC channel
    channel = grpc.insecure_channel('localhost:8183')
    
    # Create a stub (client)
    stub = index_pb2_grpc.IndexStub(channel)
    
    try:
        while True:
            try:
                response = stub.takeNext(empty_pb2.Empty())
                print(response.url)
                url = response.url
                print(f"Received URL: {url}")
                
                try:
                    # Fetch webpage using requests and parse with BeautifulSoup
                    response = requests.get(url)
                    response.raise_for_status()  # Raise an exception for bad status codes
                    soup = jsoup(response.text, 'html.parser')
                    print(soup)
                    texto = soup.get_text(separator=' ')
                    palavras = texto.split()
                    for palavra in palavras:
                        # Pequena limpeza para remover pontuação colada e uniformizar em minúsculas
                        palavra_limpa = palavra.strip('.,()[]{}"\'').lower()
                        if palavra_limpa:
                            stub.addToIndex(index_pb2.AddToIndexRequest(word=palavra_limpa, url=url))
                    # Encontrar novos URLs e submeter para a queue do servidor
                    for link in soup.find_all('a', href=True):
                        novo_url = link['href']
                        # Validar se é um link absoluto válido antes de enviar
                        if novo_url.startswith('http'):
                            stub.putNew(index_pb2.PutNewRequest(url=novo_url))

                except requests.RequestException as e:
                    print(f"Error fetching webpage: {e}")
                
            except grpc.RpcError as e:
                print(f"RPC failed: {e.code()}")
                print(f"RPC error details: {e.details()}")
                break
                
    except KeyboardInterrupt:
        print("\nStopping the robot...")
        
if __name__ == '__main__':
    run()
