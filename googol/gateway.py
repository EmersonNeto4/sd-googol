"""Gateway: o ponto de entrada do Googol.

Os clientes só falam com a Gateway. Ela não guarda dados do índice:

- as pesquisas vão para um barrel pronto, escolhido à vez (round-robin);
  se esse barrel falhar, o pedido é repetido no seguinte (failover);
- os URLs que o utilizador quer indexar vão para o início da fila (UrlQueue);
- os barrels registam-se aqui, e os downloaders pedem-lhe a lista deles;
- envia as estatísticas aos clientes subscritos, só quando mudam.

Arranque, a partir de ``googol/``::

    python gateway.py
"""
import sys
import threading
import time

import grpc
from google.protobuf import empty_pb2

import config
import googol_pb2
import googol_pb2_grpc
import parsing


class GatewayServicer(googol_pb2_grpc.GatewayServicer):
    """Implementação do serviço ``Gateway`` do ``googol.proto``."""

    def __init__(self, queue_address, stopwords, rpc_timeout, status_interval, reconnect_backoff):
        """Prepara a Gateway.

        :param rpc_timeout: segundos até desistir de um pedido a um barrel ou à fila.
        :param status_interval: segundos entre verificações dos barrels.
        :param reconnect_backoff: espera máxima, em segundos, entre tentativas de
            voltar a ligar à Queue depois de uma falha (ver ``config.channel``).
        """
        self.stopwords = stopwords
        self.rpc_timeout = rpc_timeout
        self.status_interval = status_interval
        # Volta a ligar depressa depois de uma falha longa da Queue (ver config.channel, issue #66)
        self.queue = googol_pb2_grpc.UrlQueueStub(config.channel(queue_address, reconnect_backoff))
        # id do barrel -> {"address", "ready", "stub", "index_size"}
        self.barrels = {}
        # pesquisa -> número de vezes que foi feita (para o top 10)
        self.searches = {}
        # id do barrel -> [tempo total das pesquisas em segundos, número de pesquisas]
        self.response_times = {}
        # Contador para escolher os barrels à vez
        self.next_barrel = 0
        self.lock = threading.Lock()
        # Acorda os clientes subscritos quando as estatísticas podem ter mudado
        self.changed = threading.Condition()

        threading.Thread(target=self.check_barrels, daemon=True).start()

    # ------------------------------------------------------------------
    # Barrels
    # ------------------------------------------------------------------

    def notify_change(self):
        """Avisa os clientes subscritos de que as estatísticas podem ter mudado."""
        with self.changed:
            self.changed.notify_all()

    def ready_barrels(self):
        """Barrels prontos, por ordem de round-robin: cada pesquisa começa no barrel seguinte."""
        with self.lock:
            ready = [(barrel_id, b["stub"]) for barrel_id, b in sorted(self.barrels.items()) if b["ready"]]
            self.next_barrel += 1
            start = self.next_barrel % len(ready) if ready else 0
        # Ex.: com [B1, B2] uma pesquisa tenta B1 e depois B2; a seguinte tenta B2 e depois B1
        return ready[start:] + ready[:start]

    def call_barrels(self, rpc_name, request):
        """Faz o pedido a um barrel pronto; se ele falhar, tenta o seguinte (failover).

        ``getattr(stub, "Search")`` é o mesmo que ``stub.Search``: assim o mesmo
        código serve para o ``Search`` e para o ``GetBacklinks``.
        Devolve ``(id do barrel, resposta, segundos que demorou)``, ou ``None``
        se nenhum barrel responder.
        """
        for barrel_id, stub in self.ready_barrels():
            start = time.time()
            try:
                response = getattr(stub, rpc_name)(request, timeout=self.rpc_timeout)
            except grpc.RpcError as e:
                print(f"Barrel {barrel_id} falhou no {rpc_name} ({e.code()}): a tentar o seguinte")
                continue
            return barrel_id, response, time.time() - start
        return None

    def update_index_size(self, barrel_id, stub):
        """Pede o estado a um barrel e guarda o tamanho do índice.

        Se o barrel não responder, não faz nada: tirá-lo da lista fica para o
        ``check_barrels``, e o tamanho fica para a verificação seguinte.
        """
        try:
            status = stub.GetStatus(empty_pb2.Empty(), timeout=self.rpc_timeout)
        except grpc.RpcError:
            return
        with self.lock:
            barrel = self.barrels.get(barrel_id)
            if barrel is not None:
                barrel["index_size"] = status.index_size

    def check_barrels(self):
        """Thread que, de ``status_interval`` em ``status_interval`` segundos, pede o estado a cada barrel.

        Atualiza o tamanho do índice para as estatísticas e tira da lista os
        barrels que não respondem. Um barrel que volte a registar-se entra de novo.
        """
        while True:
            time.sleep(self.status_interval)
            with self.lock:
                barrels = [(barrel_id, b["stub"]) for barrel_id, b in self.barrels.items()]
            for barrel_id, stub in barrels:
                try:
                    status = stub.GetStatus(empty_pb2.Empty(), timeout=self.rpc_timeout)
                except grpc.RpcError:
                    with self.lock:
                        self.barrels.pop(barrel_id, None)
                    print(f"Barrel {barrel_id} não responde: retirado da lista")
                    self.notify_change()
                    continue
                with self.lock:
                    barrel = self.barrels.get(barrel_id)
                    changed = barrel is not None and barrel["index_size"] != status.index_size
                    if changed:
                        barrel["index_size"] = status.index_size
                if changed:
                    self.notify_change()

    # ------------------------------------------------------------------
    # Métodos RPC
    # ------------------------------------------------------------------

    def IndexUrl(self, request, context):
        """Envia o URL do utilizador para o início da fila (priority = true)."""
        try:
            self.queue.PutUrls(googol_pb2.PutUrlsRequest(urls=[request.url], priority=True),
                               timeout=self.rpc_timeout)
        except grpc.RpcError as e:
            # O cliente recebe o erro e repete o pedido: o URL não se perde
            print(f"Fila indisponível ao indexar {request.url}: {e.code()}")
            context.abort(grpc.StatusCode.UNAVAILABLE, "A fila de URLs não está disponível")
        print(f"URL para indexar: {request.url}")
        return empty_pb2.Empty()

    def Search(self, request, context):
        """Pesquisa num barrel pronto e regista a pesquisa e o tempo de resposta para as estatísticas.

        Os termos passam pelo mesmo ``tokenize`` das páginas. Sem isto, um termo
        que nunca entra no índice (ex.: a stopword "de" ou "coimbra," com a
        vírgula) deixava o AND vazio.
        """
        terms = parsing.tokenize(" ".join(request.terms), self.stopwords)
        if not terms:
            # Só stopwords ou pontuação: não há nada para procurar nem para o top 10
            return googol_pb2.SearchResponse()

        answer = self.call_barrels("Search", googol_pb2.SearchRequest(terms=terms, page=request.page))
        if answer is None:
            context.abort(grpc.StatusCode.UNAVAILABLE, "Nenhum barrel disponível")
        barrel_id, response, seconds = answer

        with self.lock:
            # Só a primeira página conta para o top 10: ver a página 2 não é uma pesquisa nova
            if request.page == 0:
                query = " ".join(terms)
                self.searches[query] = self.searches.get(query, 0) + 1
            times = self.response_times.setdefault(barrel_id, [0.0, 0])
            times[0] += seconds
            times[1] += 1
        self.notify_change()
        return response

    def GetBacklinks(self, request, context):
        """Páginas com ligação para o URL pedido, perguntando a um barrel pronto."""
        answer = self.call_barrels("GetBacklinks", request)
        if answer is None:
            context.abort(grpc.StatusCode.UNAVAILABLE, "Nenhum barrel disponível")
        return answer[1]

    def build_stats(self):
        """Top 10 das pesquisas e barrels ativos, com o tamanho do índice e o tempo médio."""
        with self.lock:
            # Mais vezes primeiro; em empate, ordem alfabética
            top = sorted(self.searches.items(), key=lambda item: (-item[1], item[0]))[:10]
            barrels = []
            for barrel_id, b in sorted(self.barrels.items()):
                if not b["ready"]:
                    continue
                total, count = self.response_times.get(barrel_id, [0.0, 0])
                # Segundos -> décimas de segundo
                average = total / count * 10 if count else 0.0
                barrels.append(googol_pb2.BarrelStats(
                    id=barrel_id, index_size=b["index_size"], avg_response_tenths=average))
        return googol_pb2.Stats(
            top_searches=[googol_pb2.TopSearch(query=query, count=count) for query, count in top],
            barrels=barrels,
        )

    def SubscribeStats(self, request, context):
        """Stream de estatísticas: envia uma mensagem só quando algo mudou.

        O cliente não volta a pedir (não há refresh): fica à espera no stream.
        Quando o cliente cancela, ``context.is_active()`` passa a falso e o ciclo termina.
        """
        print("Cliente subscreveu as estatísticas")
        last_sent = None
        while context.is_active():
            stats = self.build_stats()
            if stats != last_sent:
                yield stats
                last_sent = stats
            # Espera por uma mudança. O timeout serve só para ver de vez em quando
            # se o cliente cancelou; nada é enviado se as estatísticas forem iguais.
            with self.changed:
                self.changed.wait(timeout=1)
        print("Cliente cancelou a subscrição das estatísticas")

    def RegisterBarrel(self, request, context):
        """Regista um barrel (ou confirma que continua vivo). Os barrels repetem isto de 5 em 5 s.

        Quando o barrel passa a pronto, pede-lhe logo o tamanho do índice, antes de
        avisar os clientes subscritos. Sem isto, o barrel aparecia nas estatísticas
        com 0 palavras até à verificação seguinte (``check_barrels``, de 2 em 2 s),
        e no painel parecia que tinha perdido o índice (teste W30).
        """
        with self.lock:
            barrel = self.barrels.get(request.id)
            is_new = barrel is None or barrel["address"] != request.address
            if is_new:
                barrel = {
                    "address": request.address,
                    "ready": request.ready,
                    "stub": googol_pb2_grpc.BarrelStub(grpc.insecure_channel(request.address)),
                    "index_size": 0,
                }
                self.barrels[request.id] = barrel
            changed = is_new or barrel["ready"] != request.ready
            barrel["ready"] = request.ready
            stub = barrel["stub"]
        if changed and request.ready:
            self.update_index_size(request.id, stub)
        if changed:
            state = "pronto" if request.ready else "a recuperar"
            print(f"Barrel {request.id} registado em {request.address} ({state})")
            self.notify_change()
        return empty_pb2.Empty()

    def GetBarrels(self, request, context):
        """Todos os barrels registados, prontos ou a recuperar (os downloaders enviam para todos)."""
        with self.lock:
            barrels = [googol_pb2.BarrelInfo(id=barrel_id, address=b["address"], ready=b["ready"])
                       for barrel_id, b in sorted(self.barrels.items())]
        return googol_pb2.BarrelList(barrels=barrels)


def serve():
    """Arranca o servidor da Gateway."""
    cfg = config.load_config()
    port = config.get(cfg, "GATEWAY_PORT")
    try:
        rpc_timeout = float(config.get(cfg, "GATEWAY_RPC_TIMEOUT"))
        status_interval = float(config.get(cfg, "GATEWAY_STATUS_INTERVAL"))
    except ValueError as e:
        sys.exit(f"Erro: valor inválido na configuração da Gateway: {e}")
    try:
        stopwords = parsing.load_stopwords()
    except OSError as e:
        sys.exit(f"Erro: não consegui ler as stopwords: {e}")

    # Cada cliente subscrito às estatísticas ocupa uma thread enquanto o stream
    # estiver aberto (como o takeNext bloqueante na ficha 3): com poucas threads,
    # alguns clientes subscritos chegavam para a Gateway deixar de responder.
    # config.server: um segundo arranque na mesma porta falha (issue #70)
    server = config.server(max_workers=20)
    servicer = GatewayServicer(config.address(cfg, "queue"), stopwords, rpc_timeout, status_interval,
                               config.reconnect_backoff(cfg))
    googol_pb2_grpc.add_GatewayServicer_to_server(servicer, server)
    config.listen(server, port, "a Gateway")
    server.start()
    print(f"Gateway a escutar na porta {port}")
    try:
        server.wait_for_termination()
    except KeyboardInterrupt:
        print("\nA parar a Gateway...")
        server.stop(0)


if __name__ == "__main__":
    serve()
