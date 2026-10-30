"""Tratamento de texto e de URLs partilhado pelos componentes do Googol.

* ``normalize_url``: a forma única de um URL, usada pela Queue (para não
  repetir URLs) e pelos downloaders (para os links de cada página);
* ``load_stopwords`` e ``tokenize``: as palavras de um texto que entram no
  índice. Os termos de uma pesquisa têm de passar pelo mesmo ``tokenize``
  para baterem certo com o índice;
* ``parse_page``: o título, a citação, as palavras e os links de uma página
  HTML, que o downloader envia aos barrels.

As stopwords vêm do stopwords-iso, em português e em inglês, e estão na pasta
``stopwords/`` (fonte e licença no ``README.md`` dessa pasta).
"""
import os
import re
import unicodedata
from urllib.parse import urldefrag, urljoin

from bs4 import BeautifulSoup

STOPWORDS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stopwords")
STOPWORD_FILES = ("stopwords-pt.txt", "stopwords-en.txt")

# Uma palavra é uma sequência de letras ou algarismos: \w sem o "_".
# Em Python o \w inclui as letras acentuadas (á, ç, ...), por isso os acentos ficam.
WORD_RE = re.compile(r"[^\W_]+")
SPACE_BEFORE_PUNCTUATION_RE = re.compile(r" ([.,;:!?)\]»])")

# Tamanho aproximado da citação mostrada em cada resultado da pesquisa
QUOTE_LENGTH = 200
# Elementos cujo conteúdo não é texto da página
NON_TEXT_TAGS = ["script", "style", "noscript"]


def normalize_url(url):
    """Normaliza um URL para não haver duplicados por diferenças irrelevantes.

    Tira os espaços e o fragmento (``#...``), que aponta para uma parte da mesma
    página. Devolve ``None`` se o URL não for http(s) (ex.: ``mailto:``).
    """
    url = urldefrag(url.strip()).url
    return url if url.startswith(("http://", "https://")) else None


def _normalize_text(text):
    """Minúsculas e Unicode na forma NFC.

    Um "é" pode vir como um só carácter ou como "e" + acento separado. O NFC
    junta-os num só, para a mesma palavra ser sempre escrita da mesma forma
    (e para o acento separado não partir a palavra em duas).
    """
    return unicodedata.normalize("NFC", text).lower()


def load_stopwords(directory=STOPWORDS_DIR):
    """Lê as listas de stopwords (uma palavra por linha) e devolve um ``frozenset``.

    Chamar uma vez no arranque. Lança ``OSError`` se faltar um ficheiro: quem
    chama decide como avisar o utilizador.
    """
    words = set()
    for name in STOPWORD_FILES:
        with open(os.path.join(directory, name), encoding="utf-8") as f:
            words.update(_normalize_text(line.strip()) for line in f if line.strip())
    return frozenset(words)


def tokenize(text, stopwords):
    """Palavras de um texto que entram no índice, cada uma só uma vez.

    Passa o texto a minúsculas (mantendo os acentos), separa-o nas sequências
    de letras e algarismos, o que tira a pontuação, e deixa de fora as palavras
    de 1 letra e as stopwords. Devolve uma lista pela ordem em que as palavras
    aparecem pela primeira vez, para o resultado ser sempre o mesmo.
    """
    words = []
    seen = set()
    for word in WORD_RE.findall(_normalize_text(text)):
        if len(word) < 2 or word in stopwords or word in seen:
            continue
        seen.add(word)
        words.append(word)
    return words


def _clean(text):
    """Junta os espaços, tabs e mudanças de linha seguidos num só espaço.

    Tira também o espaço antes da pontuação: o ``get_text(" ")`` põe um espaço
    entre elementos, e ``O <b>fim</b>.`` ficaria ``O fim .`` na citação.
    """
    return SPACE_BEFORE_PUNCTUATION_RE.sub(r"\1", " ".join(text.split()))


def shorten(text, length=QUOTE_LENGTH):
    """Corta um texto em cerca de ``length`` caracteres, no fim de uma palavra.

    Se for preciso cortar, acrescenta "…". Uma palavra maior do que ``length``
    (ex.: um URL comprido) é cortada a meio, para a citação não ficar vazia.
    """
    if len(text) <= length:
        return text
    cut = text[:length]
    if text[length] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]  # não deixar meia palavra no fim
    return cut.rstrip() + "…"


def parse_page(url, content, stopwords):
    """Lê uma página HTML e devolve o que os barrels guardam dela.

    :param url: URL da página, para resolver os links relativos.
    :param content: o HTML em bytes (``response.content``), e não em texto
        (``response.text``). Com os bytes, o BeautifulSoup descobre a
        codificação pelo ``<meta charset>`` da própria página; o ``requests``
        só olha para o cabeçalho HTTP e, se este não a indicar, assume
        ISO-8859-1, o que estraga os acentos de uma página em UTF-8.
    :param stopwords: conjunto devolvido por ``load_stopwords``.
    :return: ``dict`` com ``title``, ``quote``, ``words`` e ``links``, os
        campos do ``PageData`` do ``googol.proto`` (menos o URL).
    """
    soup = BeautifulSoup(content, "html.parser")
    for tag in soup(NON_TEXT_TAGS):
        tag.decompose()

    # Título: o <title>, ou o próprio URL se a página não tiver
    title = _clean(soup.title.get_text(" ")) if soup.title else ""
    title = title or url

    # Texto da página. O separador " " impede que "<p>a</p><p>b</p>" dê "ab".
    text = _clean(soup.get_text(" "))

    # Citação: a meta description, que é o resumo escrito pelo autor da página;
    # senão o primeiro parágrafo com texto; senão o início do texto da página
    meta = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    description = _clean(meta.get("content", "")) if meta else ""
    quote = description
    if not quote:
        for paragraph in soup.find_all("p"):
            quote = _clean(paragraph.get_text(" "))
            if quote:
                break
    quote = shorten(quote or text)

    # Palavras: as do texto (que já inclui o <title>) e as da description,
    # porque esta aparece na citação e deve poder ser encontrada
    words = tokenize(f"{description} {text}", stopwords)

    # Links absolutos e normalizados, sem repetidos e sem a própria página,
    # para uma página não contar como backlink de si mesma.
    # Um <base href> muda o ponto de partida dos links relativos.
    base_tag = soup.find("base", href=True)
    base = _absolute(url, base_tag["href"]) if base_tag else url
    base = base or url
    own_url = normalize_url(url)
    links = []
    seen = set()
    for a in soup.find_all("a", href=True):
        link = _absolute(base, a["href"])
        if link is None or link == own_url or link in seen:
            continue
        seen.add(link)
        links.append(link)

    return {"title": title, "quote": quote, "words": words, "links": links}


def _absolute(base, href):
    """URL absoluto e normalizado de um ``href``, ou ``None`` se não servir.

    O ``urljoin`` lança ``ValueError`` com alguns ``href`` malformados
    (ex.: ``http://[abc``). Uma página com um link estragado não pode deitar
    abaixo o downloader: esse link é só ignorado.
    """
    try:
        return normalize_url(urljoin(base, href))
    except ValueError:
        return None
