"""Model do servidor Web: o acesso à Gateway por gRPC e os dados que as páginas mostram.

No MVC do servidor Web, este módulo é o *model*: as rotas (controllers, em
``routes.py``) chamam os métodos da classe ``Gateway`` e passam o resultado
aos templates (views). Nenhuma rota usa o gRPC diretamente.

O servidor Web é mais um cliente da Gateway, como o ``client.py`` da Meta 1:
usa os mesmos métodos remotos (``IndexUrl``, ``Search``, ``GetBacklinks``,
``SubscribeStats``), por isso os utilizadores da Web e da consola veem a
mesma informação.
"""
import math
import time
from dataclasses import dataclass

import grpc
from google.protobuf import empty_pb2

import googol_pb2
import googol_pb2_grpc

# Os barrels devolvem os resultados 10 a 10
RESULTS_PER_PAGE = 10


class GatewayUnavailable(Exception):
    """A Gateway não respondeu em nenhuma das tentativas.

    As rotas apanham esta exceção e mostram uma página de erro, em vez de o
    utilizador ver um erro 500. A mensagem pode ser mostrada na página.
    """


@dataclass
class SearchPage:
    """Uma página de resultados de uma pesquisa, pronta para o template.

    ``results`` são as mensagens ``SearchResult`` do ``googol.proto``: o
    template lê os campos diretamente (``result.title``, ``result.url``, ...).
    """
    query: str
    results: list
    total: int
    page: int           # começa em 0, como no SearchRequest
    pages: int          # número total de páginas

    @property
    def has_previous(self):
        """Há uma página antes desta."""
        return self.page > 0

    @property
    def has_next(self):
        """Há uma página depois desta."""
        return self.page + 1 < self.pages


def stats_to_dict(stats):
    """Converte uma mensagem ``Stats`` do ``googol.proto`` num dict, pronto para JSON.

    É este dict que vai por WebSocket para o browser. O tempo médio vai sem
    arredondar: o JavaScript mostra-o com 2 casas decimais, como o cliente de
    consola.
    """
    return {
        "top": [{"query": top.query, "count": top.count} for top in stats.top_searches],
        "barrels": [{"id": barrel.id,
                     "index_size": barrel.index_size,
                     "avg_tenths": barrel.avg_response_tenths}
                    for barrel in stats.barrels],
    }


def reason_for_user(error):
    """O motivo de uma falha da Gateway, numa frase que se pode mostrar no browser.

    Há dois tipos de falha:

    - a própria Gateway recusou o pedido (``context.abort`` na ``gateway.py``),
      com uma mensagem nossa, em português, ex.: "Nenhum barrel disponível":
      essa mensagem é útil e é mostrada tal como vem;
    - a biblioteca gRPC não conseguiu falar com a Gateway: a mensagem é técnica
      e em inglês, com endereços internos ("failed to connect to all
      addresses; ... ipv4:127.0.0.1:50051 ..."). Essa é trocada por uma frase
      simples; o texto técnico fica no log do servidor Web.

    :param error: o ``grpc.RpcError`` apanhado.
    """
    details = error.details() or ""
    if error.code() == grpc.StatusCode.DEADLINE_EXCEEDED:
        return "a Gateway não respondeu a tempo"
    # Gateway desligada, ou que morreu a meio do pedido (a ligação TCP caiu)
    if error.code() == grpc.StatusCode.UNAVAILABLE and (
            "failed to connect" in details.lower() or "socket closed" in details.lower()):
        return "não foi possível ligar à Gateway"
    return details or error.code().name


class Gateway:
    """Acesso à Gateway por gRPC, com retry.

    Há uma só instância para todo o servidor Web (guardada em ``app.state``,
    como o contador de aplicação da ficha 4). O canal e o stub do gRPC podem
    ser usados por várias threads ao mesmo tempo, por isso os pedidos de
    browsers diferentes partilham a mesma ligação.
    """

    def __init__(self, address, rpc_timeout, retries, retry_wait):
        """Prepara a ligação à Gateway.

        O ``insecure_channel`` não liga logo: a ligação só é feita no primeiro
        pedido. Por isso o servidor Web arranca mesmo com a Gateway em baixo.

        :param address: ``host:port`` da Gateway.
        :param rpc_timeout: segundos até desistir de cada tentativa.
        :param retries: número de tentativas antes de desistir.
        :param retry_wait: segundos de espera entre tentativas.
        """
        self.channel = grpc.insecure_channel(address)
        self.stub = googol_pb2_grpc.GatewayStub(self.channel)
        self.rpc_timeout = rpc_timeout
        self.retries = retries
        self.retry_wait = retry_wait

    def _call(self, rpc, request):
        """Chama um método da Gateway e, se falhar, repete o pedido (retry).

        É o mesmo ciclo do ``call`` do ``client.py``, mas em vez de devolver
        ``None`` lança ``GatewayUnavailable``: assim a rota sabe que falhou e
        escolhe a página de erro.

        :param rpc: o método do stub, ex.: ``self.stub.Search``.
        :raises GatewayUnavailable: se todas as tentativas falharem.
        """
        # Com WEB_RETRIES=0 o ciclo não corre: a mensagem de erro tem de existir na mesma
        reason = "nenhuma tentativa feita"
        for attempt in range(1, self.retries + 1):
            try:
                return rpc(request, timeout=self.rpc_timeout)
            except grpc.RpcError as e:
                # No log fica o texto técnico completo; na página, a frase simples
                reason = reason_for_user(e)
                print(f"Pedido à Gateway falhou ({e.code().name}: {e.details()}): "
                      f"tentativa {attempt} de {self.retries}")
                # Não vale a pena esperar depois da última tentativa
                if attempt < self.retries:
                    time.sleep(self.retry_wait)
        raise GatewayUnavailable(f"O Googol não está disponível de momento ({reason}). "
                                 "Tente outra vez daqui a pouco.")

    def index_url(self, url):
        """Pede à Gateway para indexar ``url``: entra no início da fila.

        :raises GatewayUnavailable: se a Gateway (ou a fila) não responder.
        """
        self._call(self.stub.IndexUrl, googol_pb2.Url(url=url))

    def search(self, query, page=0):
        """Uma página de resultados para ``query``, com 10 resultados no máximo.

        Os termos são separados por espaços, como no cliente de consola. A
        Gateway limpa-os com o ``tokenize`` (minúsculas, sem stopwords, ...).
        Cada página é um pedido novo: a Gateway não guarda em que página estamos.

        :param page: número da página, a começar em 0.
        :raises GatewayUnavailable: se a Gateway não responder.
        """
        response = self._call(self.stub.Search,
                              googol_pb2.SearchRequest(terms=query.split(), page=page))
        return SearchPage(
            query=query,
            results=list(response.results),
            total=response.total,
            page=page,
            pages=math.ceil(response.total / RESULTS_PER_PAGE),
        )

    def backlinks(self, url):
        """Lista dos URLs das páginas que têm uma ligação para ``url``.

        :raises GatewayUnavailable: se a Gateway não responder.
        """
        response = self._call(self.stub.GetBacklinks, googol_pb2.Url(url=url))
        return list(response.urls)

    def subscribe_stats(self):
        """Abre a subscrição das estatísticas: um stream gRPC que fica aberto.

        Devolve o stream: um ``for stats in stream`` fica parado até a Gateway
        enviar uma mensagem, e a Gateway só envia quando algo muda. Não tem
        timeout nem retry, porque é para ficar aberto enquanto o servidor Web
        estiver a correr: quem o usa (``web.stats.StatsHub``) trata as falhas e
        volta a subscrever. ``stream.cancel()`` termina a subscrição.
        """
        return self.stub.SubscribeStats(empty_pb2.Empty())

    def close(self):
        """Fecha a ligação à Gateway (quando o servidor Web termina)."""
        self.channel.close()
