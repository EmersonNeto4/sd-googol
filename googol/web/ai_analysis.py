"""Model da análise por IA dos resultados de uma pesquisa.

A rota ``POST /ai/analysis`` (``routes.py``) usa esta classe; o pedido REST ao
serviço de IA está no ``ai_api.py``.

Guarda duas caches em memória, por pesquisa:

- **os resultados da primeira página**, guardados pela rota ``/search`` quando
  a mostra. A análise usa-os em vez de voltar a pesquisar na Gateway, porque
  cada pesquisa na primeira página conta para o top 10 das estatísticas: cada
  pesquisa contaria duas vezes. E não os pede ao browser, para o prompt não
  levar dados escritos pelo cliente;
- **as análises já feitas**. Os modelos gratuitos do OpenRouter têm um limite
  diário de pedidos (50 por dia): recarregar a página ou repetir a pesquisa
  não gasta outro. Os erros não ficam guardados, para a próxima tentativa
  pedir outra vez. Quando a primeira página de uma pesquisa muda (ex.: foram
  indexadas páginas novas), a análise guardada é esquecida, porque já não
  corresponde aos resultados mostrados.

As duas têm um tamanho máximo: quando enchem, sai a pesquisa usada há mais
tempo. As rotas correm em várias threads, por isso as caches são protegidas por
um lock. O lock não fica preso durante o pedido à IA (que demora segundos):
duas análises da mesma pesquisa ao mesmo tempo podem fazer dois pedidos, o que
é raro e não estraga nada.
"""
import threading
from collections import OrderedDict

from web import ai_api

# Pesquisas guardadas em cada cache antes de sair a usada há mais tempo
MAX_ENTRIES = 100


def cache_key(query):
    """A mesma chave para a mesma pesquisa: sem espaços a mais e em minúsculas.

    A Gateway também ignora as maiúsculas, por isso "Coimbra" e "coimbra" dão
    os mesmos resultados e podem partilhar a análise.
    """
    return " ".join(query.split()).lower()


class AIAnalyst:
    """O serviço de IA configurado e as caches das análises (uma instância em ``app.state.ai``)."""

    def __init__(self, url, api_key, models, timeout, reasoning=None, max_entries=MAX_ENTRIES):
        """
        :param url: endpoint de chat completions (``AI_API_URL``).
        :param api_key: chave do serviço (``OPENROUTER_API_KEY`` do ``secrets.env``; ``None`` se faltar).
        :param models: lista dos modelos, o preferido primeiro (``AI_MODEL``, ver ``parse_models``).
        :param timeout: segundos até desistir de um pedido (``AI_HTTP_TIMEOUT``).
        :param reasoning: ``True``/``False``/``None``, ver ``ai_api.analyse`` (``AI_REASONING``).
        :param max_entries: pesquisas guardadas em cada cache.
        """
        self.url = url
        self.api_key = api_key
        self.models = models
        self.timeout = timeout
        self.reasoning = reasoning
        self.max_entries = max_entries
        self._results = OrderedDict()
        self._analyses = OrderedDict()
        self._lock = threading.Lock()

    @property
    def enabled(self):
        """``False`` se falta a chave, o URL ou o modelo: a análise fica desligada."""
        return bool(self.api_key and self.url and self.models)

    def _put(self, cache, key, value):
        """Guarda ``value`` e tira a pesquisa usada há mais tempo se a cache passar do limite. Com o lock."""
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > self.max_entries:
            cache.popitem(last=False)

    def remember_results(self, query, results):
        """Guarda os resultados da primeira página de ``query`` para a análise.

        Se a página for diferente da que estava guardada, esquece a análise
        desta pesquisa: foi feita com os resultados antigos.

        :param results: as mensagens ``SearchResult`` (ou ``dict``) da página;
            só o título e a citação são guardados.
        """
        key = cache_key(query)
        page = [{"title": _field(r, "title"), "quote": _field(r, "quote")} for r in results]
        with self._lock:
            if self._results.get(key) == page:
                # A mesma página: fica a lista guardada, para um pedido à IA em
                # curso saber que os resultados não mudaram (ver analysis)
                page = self._results[key]
            else:
                self._analyses.pop(key, None)
            self._put(self._results, key, page)

    def has_results(self, query):
        """``True`` se a primeira página de ``query`` foi mostrada e tinha resultados."""
        with self._lock:
            return bool(self._results.get(cache_key(query)))

    def analysis(self, query):
        """A análise dos resultados de ``query``: da cache, ou pedida ao serviço de IA.

        :raises LookupError: se a primeira página desta pesquisa não foi mostrada
            (ou não tinha resultados): não há nada para analisar.
        :raises ai_api.AIError: se o serviço de IA falhar.
        """
        key = cache_key(query)
        with self._lock:
            if key in self._analyses:
                self._analyses.move_to_end(key)
                return self._analyses[key]
            results = self._results.get(key)
        if not results:
            raise LookupError(query)
        messages = ai_api.build_messages(query, results)
        text = ai_api.analyse(self.url, self.api_key, self.models, messages, self.timeout,
                              reasoning=self.reasoning)
        with self._lock:
            # Só fica em cache se os resultados não mudaram durante o pedido à IA:
            # senão, a análise dos resultados antigos ficava guardada para os novos
            if self._results.get(key) is results:
                self._put(self._analyses, key, text)
        return text


def _field(result, name):
    """Campo ``name`` de um ``SearchResult`` do protobuf ou de um ``dict``."""
    return result.get(name, "") if isinstance(result, dict) else getattr(result, name, "")


def parse_reasoning(value):
    """``AI_REASONING`` da configuração: ``"true"``/``"false"`` dão ``True``/``False``; vazio dá ``None``.

    :raises ValueError: qualquer outro valor.
    """
    value = (value or "").strip().lower()
    if not value:
        return None
    if value in ("true", "false"):
        return value == "true"
    raise ValueError(f"AI_REASONING tem de ser true, false ou vazio, e não '{value}'")


def parse_models(value):
    """``AI_MODEL`` da configuração: um modelo, ou vários separados por vírgulas (o preferido primeiro).

    Devolve a lista dos nomes, sem espaços à volta e sem entradas vazias.

    :raises ValueError: sem nenhum modelo.
    """
    models = [name.strip() for name in (value or "").split(",") if name.strip()]
    if not models:
        raise ValueError("AI_MODEL tem de ter pelo menos um modelo")
    return models
