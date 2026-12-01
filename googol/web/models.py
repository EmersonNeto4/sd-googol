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


# As únicas mensagens que a própria Gateway escreve quando recusa um pedido
# (context.abort no gateway.py). São nossas, em português e sem endereços, por
# isso podem ser mostradas no browser. Um teste confirma que o gateway.py
# continua a usar exatamente estas frases.
GATEWAY_MESSAGES = {"Nenhum barrel disponível", "A fila de URLs não está disponível"}


def reason_for_user(error):
    """O motivo de uma falha da Gateway, numa frase que se pode mostrar no browser.

    Lista branca: só as mensagens da própria Gateway (``GATEWAY_MESSAGES``)
    passam tal como vêm. Tudo o resto vem da biblioteca gRPC, em inglês e
    muitas vezes com o IP e a porta da Gateway (ex.: "failed to connect to all
    addresses; ... ipv4:IP:porta: Connection refused", "DNS resolution
    failed for host:porta"), e o texto pode mudar entre versões do ``grpcio``:
    passa a uma frase genérica. O texto técnico fica no log do servidor Web.

    :param error: o ``grpc.RpcError`` apanhado.
    """
    if error.code() == grpc.StatusCode.DEADLINE_EXCEEDED:
        return "a Gateway não respondeu a tempo"
    if error.details() in GATEWAY_MESSAGES:
        return error.details()
    return "não foi possível ligar à Gateway"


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


class Gateway:
    """Acesso à Gateway por gRPC, com retry.

    Há uma só instância para todo o servidor Web (guardada em ``app.state``,
    como o contador de aplicação da ficha 4). O canal e o stub do gRPC podem
    ser usados por várias threads ao mesmo tempo, por isso os pedidos de
    browsers diferentes partilham a mesma ligação.
    """

    def __init__(self, address, rpc_timeout, retries, retry_wait, reconnect_backoff=5):
        """Prepara a ligação à Gateway.

        O ``insecure_channel`` não liga logo: a ligação só é feita no primeiro
        pedido. Por isso o servidor Web arranca mesmo com a Gateway em baixo.

        :param address: ``host:port`` da Gateway.
        :param rpc_timeout: segundos até desistir de cada tentativa.
        :param retries: número de tentativas antes de desistir.
        :param retry_wait: segundos de espera entre tentativas.
        :param reconnect_backoff: espera máxima, em segundos, entre tentativas
            de voltar a ligar à Gateway (ver abaixo).
        """
        # Quando não consegue ligar, o canal gRPC volta a tentar com espera
        # exponencial, que por omissão chega aos 120 s; enquanto espera, os
        # pedidos falham logo, mesmo com a Gateway de volta. Com a Gateway em
        # baixo 4 minutos, o servidor Web só recuperava cerca de 1 minuto depois
        # de ela voltar (apontado pelo Emerson na revisão do #62, e medido).
        # Este limite faz o canal tentar pelo menos de reconnect_backoff em
        # reconnect_backoff segundos.
        self.channel = grpc.insecure_channel(
            address, options=[("grpc.max_reconnect_backoff_ms", int(reconnect_backoff * 1000))])
        self.stub = googol_pb2_grpc.GatewayStub(self.channel)
        self.rpc_timeout = rpc_timeout
        self.retries = retries
        self.retry_wait = retry_wait

    def _call(self, rpc, request):
        """Chama um método da Gateway e, se falhar, repete o pedido (retry).

        É o mesmo ciclo do ``call`` do ``client.py``, mas em vez de devolver
        ``None`` lança ``GatewayUnavailable``: assim a rota sabe que falhou e
        escolhe a página de erro.

        Depois de um timeout (``DEADLINE_EXCEEDED``) não repete: a Gateway está
        viva mas não respondeu em ``rpc_timeout`` segundos, e cada tentativa a
        mais fazia o utilizador esperar outra vez o timeout inteiro (com os
        valores do ``googol.env``, 3 x 12 s + 2 x 1 s = 38 s em vez de 12 s).
        Os outros erros falham logo (ex.: a Gateway desligada), e repetir ajuda
        a aguentar um reinício rápido da Gateway.

        :param rpc: o método do stub, ex.: ``self.stub.Search``.
        :raises GatewayUnavailable: se todas as tentativas falharem.
        """
        # Com WEB_RETRIES=0 o ciclo não corre: a mensagem de erro tem de existir na mesma
        reason = "nenhuma tentativa feita"
        for attempt in range(1, self.retries + 1):
            try:
                return rpc(request, timeout=self.rpc_timeout)
            except grpc.RpcError as e:
                # Na página, só uma frase segura (reason_for_user); no log, o texto técnico completo
                reason = reason_for_user(e)
                print(f"Pedido à Gateway falhou ({e.code().name}: {e.details()}): "
                      f"tentativa {attempt} de {self.retries}")
                if e.code() == grpc.StatusCode.DEADLINE_EXCEEDED:
                    # Já esperámos o timeout inteiro: desiste já (ver a docstring)
                    break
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
        """Fecha a ligação à Gateway. Chamado no lifespan do ``main.py``, quando o servidor Web termina."""
        self.channel.close()
