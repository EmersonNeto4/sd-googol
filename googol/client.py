"""Cliente do Googol: a interface de linha de comandos para o utilizador.

O cliente só fala com a Gateway. Limita-se a mostrar um menu e a chamar os
métodos remotos da Gateway.

Arranque, a partir de ``googol/``::

    python client.py
"""
import math
import sys
import threading
import time

import grpc
from google.protobuf import empty_pb2

import config
import googol_pb2
import googol_pb2_grpc

cfg = config.load_config()
try:
    # Segundos até desistir de um pedido à Gateway (sem isto, uma Gateway presa prendia o cliente)
    RPC_TIMEOUT = float(config.get(cfg, "CLIENT_RPC_TIMEOUT"))
    # Tentativas antes de desistir, e segundos entre elas: o tempo de a Gateway reiniciar
    RETRIES = int(config.get(cfg, "CLIENT_RETRIES"))
    RETRY_WAIT = float(config.get(cfg, "CLIENT_RETRY_WAIT"))
except ValueError as e:
    sys.exit(f"Erro: valor inválido na configuração do cliente: {e}")
# Os barrels devolvem os resultados 10 a 10
RESULTS_PER_PAGE = 10

MENU = """
--- Googol ---
1. Indexar um URL
2. Pesquisar
3. Estatísticas em tempo real
0. Sair"""


def call(rpc, request):
    """Chama um método da Gateway e, se falhar, repete o pedido (retry).

    ``rpc`` é o método do stub, ex.: ``call(gateway.IndexUrl, pedido)``.
    Devolve a resposta, ou ``None`` se o pedido falhar em todas as tentativas.
    Assim nenhum ``grpc.RpcError`` chega ao utilizador como um crash.
    """
    for attempt in range(1, RETRIES + 1):
        try:
            return rpc(request, timeout=RPC_TIMEOUT)
        except grpc.RpcError as e:
            # e.details() diz o motivo: a fila ou os barrels em baixo, ou a Gateway sem responder
            print(f"O pedido falhou ({e.details()}): tentativa {attempt} de {RETRIES}")
            time.sleep(RETRY_WAIT)
    print("O pedido não foi concluído. Tente outra vez mais tarde.")
    return None


def index_url(gateway):
    """Pede um URL e envia-o à Gateway, que o põe no início da fila."""
    url = input("URL: ").strip()
    # Como na ficha 3: só aceitamos endereços web
    if not (url.startswith("http://") or url.startswith("https://")):
        print("O URL tem de começar por http:// ou https://")
        return
    if call(gateway.IndexUrl, googol_pb2.Url(url=url)) is not None:
        print(f"URL enviado para indexar: {url}")


def show_results(response, page, pages):
    """Mostra uma página de resultados: título, URL, citação e ligações recebidas."""
    print(f"\n{response.total} resultados, página {page + 1} de {pages}")
    for number, result in enumerate(response.results, start=1):
        print(f"\n{number}. {result.title or '(sem título)'}")
        print(f"   {result.url}")
        print(f"   {result.quote}")
        print(f"   {result.backlink_count} ligações recebidas")


def show_backlinks(gateway, url):
    """Mostra as páginas que têm uma ligação para o URL dado."""
    response = call(gateway.GetBacklinks, googol_pb2.Url(url=url))
    if response is None:
        return
    if not response.urls:
        print(f"Nenhuma página conhecida aponta para {url}")
        return
    print(f"\n{len(response.urls)} páginas apontam para {url}:")
    for link in response.urls:
        print(f"   {link}")


def choose_page(gateway, response, page, pages):
    """Pergunta para onde ir. Devolve a nova página, ou ``None`` para voltar ao menu.

    Um número mostra as ligações para esse resultado e volta a perguntar.
    Repete a pergunta até a opção ser válida, sem voltar a pedir a mesma
    página à Gateway.
    """
    count = len(response.results)
    while True:
        option = input(f"\n[s] seguinte  [a] anterior  [1-{count}] ligações para esse resultado"
                       "  [Enter] voltar ao menu: ").strip().lower()
        if option == "":
            return None
        # isdigit() garante que o int() não falha com texto como "abc"
        if option.isdigit() and 1 <= int(option) <= count:
            show_backlinks(gateway, response.results[int(option) - 1].url)
            continue
        if option == "s" and page + 1 < pages:
            return page + 1
        if option == "a" and page > 0:
            return page - 1
        print("Opção inválida")


def search(gateway):
    """Pede os termos da pesquisa e mostra os resultados 10 a 10."""
    terms = input("Pesquisa: ").split()
    if not terms:
        return
    page = 0
    while page is not None:
        # Cada página é um pedido novo: a Gateway e os barrels não guardam em que página estamos
        response = call(gateway.Search, googol_pb2.SearchRequest(terms=terms, page=page))
        if response is None:
            return
        if response.total == 0:
            print("Nenhuma página contém todos os termos.")
            return
        pages = math.ceil(response.total / RESULTS_PER_PAGE)
        show_results(response, page, pages)
        page = choose_page(gateway, response, page, pages)


def show_stats(stats):
    """Mostra uma atualização das estatísticas."""
    print("\n=== Estatísticas ===")
    print("Top 10 das pesquisas:")
    if not stats.top_searches:
        print("   (ainda não há pesquisas)")
    for position, top in enumerate(stats.top_searches, start=1):
        print(f"   {position}. {top.query} ({top.count} vezes)")
    print("Barrels ativos:")
    if not stats.barrels:
        print("   (nenhum)")
    for barrel in stats.barrels:
        print(f"   Barrel {barrel.id}: {barrel.index_size} palavras no índice, "
              f"tempo médio de resposta {barrel.avg_response_tenths:.2f} décimas de segundo")
    print("(Enter para voltar ao menu)")


def receive_stats(gateway, stop, current):
    """Thread que recebe o stream de estatísticas e mostra cada mensagem que chega.

    O ``for`` fica parado até a Gateway enviar uma mensagem nova: o cliente
    nunca volta a pedir (não há refresh). Se a ligação cair (por exemplo, a
    Gateway reiniciou), volta a subscrever. ``current`` guarda o stream atual,
    para o ciclo principal o poder cancelar.
    """
    while not stop.is_set():
        current["stream"] = gateway.SubscribeStats(empty_pb2.Empty())
        try:
            for stats in current["stream"]:
                show_stats(stats)
        except grpc.RpcError as e:
            if stop.is_set():
                # Fomos nós que cancelámos: o utilizador carregou em Enter
                return
            print(f"Ligação às estatísticas perdida ({e.code().name}): a voltar a ligar...")
            time.sleep(RETRY_WAIT)


def watch_stats(gateway):
    """Subscreve as estatísticas e mostra-as até o utilizador carregar em Enter.

    O ``input()`` bloqueia o programa à espera do Enter, por isso as mensagens
    do stream são recebidas noutra thread, ao mesmo tempo.
    """
    stop = threading.Event()
    current = {}
    threading.Thread(target=receive_stats, args=(gateway, stop, current), daemon=True).start()
    try:
        input()
    finally:
        # Mesmo com Ctrl+C: avisar a thread e cancelar o stream, o que termina a subscrição na Gateway
        stop.set()
        if "stream" in current:
            current["stream"].cancel()
    print("Subscrição das estatísticas cancelada")


def run():
    """Liga-se à Gateway e mostra o menu até o utilizador sair."""
    # Volta a ligar depressa depois de uma falha longa da Gateway (ver config.channel, issue #66)
    channel = config.channel(config.address(cfg, "gateway"), config.reconnect_backoff(cfg))
    gateway = googol_pb2_grpc.GatewayStub(channel)

    try:
        while True:
            print(MENU)
            option = input("Opção: ").strip()
            if option == "1":
                index_url(gateway)
            elif option == "2":
                search(gateway)
            elif option == "3":
                watch_stats(gateway)
            elif option == "0":
                break
            else:
                print("Opção inválida")
    except (KeyboardInterrupt, EOFError):
        # Ctrl+C (ou Ctrl+D) em qualquer altura: sair sem mostrar um erro
        print()
    print("A encerrar o cliente...")
    channel.close()


if __name__ == "__main__":
    run()
