import grpc
from google.protobuf import empty_pb2
import index_pb2
import index_pb2_grpc
import requests
import time
from urllib.parse import urljoin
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
                url = response.url
                if not url:
                    # Fila vazia no servidor: esperar um pouco antes de voltar a pedir
                    time.sleep(1)
                    continue
                print(f"Received URL: {url}")

                try:
                    # Fetch webpage using requests and parse with BeautifulSoup
                    # timeout: sem ele, uma página que não responde prende o robot para sempre
                    response = requests.get(url, timeout=10)
                    response.raise_for_status()  # Raise an exception for bad status codes
                    soup = jsoup(response.text, 'html.parser')
                    texto = soup.get_text(separator=' ')
                    # Pequena limpeza para remover pontuação colada e uniformizar em minúsculas.
                    # O set tira as palavras repetidas: uma chamada addToIndex por palavra distinta
                    # e não por cada ocorrência (menos RPCs; o tempo vai sobretudo no download).
                    palavras = {p.strip('.,()[]{}"\'').lower() for p in texto.split()}
                    palavras.discard('')
                    for palavra in palavras:
                        stub.addToIndex(index_pb2.AddToIndexRequest(word=palavra, url=url))
                    # Encontrar novos URLs e submeter para a queue do servidor
                    for link in soup.find_all('a', href=True):
                        # urljoin torna absolutos os links relativos (ex.: "/governo"), como o abs:href do jsoup
                        novo_url = urljoin(url, link['href'])
                        # Ignora mailto:, javascript:, tel:, ...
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
