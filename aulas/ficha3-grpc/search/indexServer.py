from concurrent import futures
import grpc
import index_pb2
import index_pb2_grpc
from google.protobuf import empty_pb2
import queue
import threading
import time
import sys

class IndexServicer(index_pb2_grpc.IndexServicer):
    def __init__(self):
        self.urlsToIndex = queue.Queue()
        self.indexedItems = {}
        self.lock = threading.Lock()
        self.urlsToIndex.put("https://www.uc.pt/")
        # Novas variáveis para estatísticas
        self.request_count = 0
        self.timestamp = time.time()

    def addToIndex(self, request, context):
        # set em vez de list: não guarda URLs repetidos e o "in" é O(1)
        with self.lock:
            self.indexedItems.setdefault(request.word, set()).add(request.url)
        return empty_pb2.Empty()

    def searchWord(self, request, context):
        # Copiar com o lock: um robot pode estar a alterar o mesmo set em simultâneo
        with self.lock:
            urls_encontrados = list(self.indexedItems.get(request.word, ()))
        return index_pb2.SearchWordResponse(urls=urls_encontrados)

    def putNew(self, request, context):
        print(request.url)
        self.urlsToIndex.put(request.url)
        return empty_pb2.Empty()

    def takeNext(self, request, context):
        # get() sem timeout prenderia uma thread do servidor enquanto a fila estiver vazia.
        # Com 10 robots à espera, as 10 threads ficavam ocupadas e nem o putNew era atendido.
        # Assim devolvemos um URL vazio e o robot volta a pedir mais tarde.
        try:
            url = self.urlsToIndex.get(timeout=1)
        except queue.Empty:
            return index_pb2.TakeNextResponse(url="")

        with self.lock:
            self.request_count += 1
            if self.request_count % 10 == 0:
                current_time = time.time()
                elapsed_time = current_time - self.timestamp
                tempo_medio = elapsed_time / 10.0
                
                # sys.getsizeof na queue acede à estrutura subjacente
                memoria_usada = sys.getsizeof(self.urlsToIndex.queue) + sys.getsizeof(self.indexedItems)
                
                print(f"\n[ESTATÍSTICAS] 10 páginas processadas.")
                print(f"Tempo médio por página: {tempo_medio:.4f} segundos")
                print(f"Memória aproximada (Queue + Índice): {memoria_usada} bytes\n")
                
                self.timestamp = current_time
        
        print("takeNext() called sending an URL")
        return index_pb2.TakeNextResponse(url=url)


def serve():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    index_pb2_grpc.add_IndexServicer_to_server(IndexServicer(), server)
    server_port = 8183
    server.add_insecure_port("0.0.0.0:{}".format(server_port))
    # server.add_insecure_port("[::]:{}".format(server_port))
    server.start()
    print("Server started on port {}".format(server_port))
    
    server.wait_for_termination()

if __name__ == "__main__":
    serve()
