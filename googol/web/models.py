"""Model do servidor Web: o acesso à Gateway por gRPC e os dados que as páginas mostram.

No MVC do servidor Web, este módulo é o *model*: as rotas (controllers, em
``routes.py``) chamam os métodos da classe ``Gateway`` e passam o resultado
aos templates (views). Nenhuma rota usa o gRPC diretamente.

O servidor Web é mais um cliente da Gateway, como o ``client.py`` da Meta 1:
usa os mesmos métodos remotos (``IndexUrl``, ``Search``, ``GetBacklinks``),
por isso os utilizadores da Web e da consola veem a mesma informação.
"""
import math
import time
from dataclasses import dataclass

import grpc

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
                # e.details() diz o motivo: a fila ou os barrels em baixo, ou a Gateway sem responder
                reason = e.details() or e.code().name
                print(f"Pedido à Gateway falhou ({reason}): tentativa {attempt} de {self.retries}")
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

    def close(self):
        """Fecha a ligação à Gateway (quando o servidor Web termina)."""
        self.channel.close()
