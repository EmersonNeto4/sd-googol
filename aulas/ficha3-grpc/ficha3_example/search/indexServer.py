from concurrent import futures
import grpc
import index_pb2
import index_pb2_grpc
import threading
from google.protobuf import empty_pb2
from collections import deque


class IndexServicer(index_pb2_grpc.IndexServicer):
    def __init__(self):
        self.urlsToIndex = deque()
        self.indexItems = {}
        self.addUrl("https://pt.wikipedia.org/wiki/Wikip%C3%A9dia:P%C3%A1gina_principal")
        # Start user input thread
        input_thread = threading.Thread(target=self.getUserInput, daemon=True)
        input_thread.start()

    def getUserInput(self):
        while True:
            print("##################################################")
            print("### Add urls for indexing: Start with \"http\"   ###")
            print("### Search keywords: start with anything else  ###")
            print("##################################################")
            try:
                user_input = input("Write something: ")
                if (user_input.startswith("http:") or user_input.startswith("https:")):
                    self.addUrl(user_input)
                else:
                    print(self.search_word_in_index(user_input))
            except EOFError:
                # Handle case when input is interrupted
                break
    
    def addUrl(self, url):
        self.urlsToIndex.append(url)
        print(f"added {url}")
    
    def search_word_in_index(self, word):
        if word not in self.indexItems:
            print(f"Word '{word}' not found in index")
            return set()
        return self.indexItems[word]

    def putNew(self, request, context):
        self.addUrl(request.url)
        return empty_pb2.Empty()

    def takeNext(self, request, context):
        print("takeNext() called sending an URL")
        if not self.urlsToIndex:
            return index_pb2.TakeNextResponse(url="")
        url = self.urlsToIndex.popleft()
        print(f"Sending URL: {url}")
        return index_pb2.TakeNextResponse(url=url)
    
    def addToIndex(self, request, context):
        if request.word not in self.indexItems:
            self.indexItems[request.word] = set()

        self.indexItems[request.word].add(request.url)
        return empty_pb2.Empty()
    
    def searchWord(self, request, context):            
        urls = self.search_word_in_index(request.word)
        return index_pb2.SearchWordResponse(urls=urls)



def serve():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    index_pb2_grpc.add_IndexServicer_to_server(IndexServicer(), server)
    server_port = 8183
    # binding to ipv6 and ipv4
    server.add_insecure_port("0.0.0.0:{}".format(server_port))
    server.add_insecure_port("[::]:{}".format(server_port))
    server.start()
    print("Server started on port {}".format(server_port))
    server.wait_for_termination()


if __name__ == "__main__":
    serve()
