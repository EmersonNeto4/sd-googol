"""Tratamento de texto e de URLs partilhado pelos componentes do Googol.

* ``normalize_url``: a forma única de um URL, usada pela Queue (para não
  repetir URLs) e pelos downloaders (para os links de cada página);
* ``load_stopwords`` e ``tokenize``: as palavras de um texto que entram no
  índice. Os termos de uma pesquisa têm de passar pelo mesmo ``tokenize``
  para baterem certo com o índice.

As stopwords vêm do stopwords-iso, em português e em inglês, e estão na pasta
``stopwords/`` (fonte e licença no ``README.md`` dessa pasta).
"""
import os
import re
import unicodedata
from urllib.parse import urldefrag

STOPWORDS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stopwords")
STOPWORD_FILES = ("stopwords-pt.txt", "stopwords-en.txt")

# Uma palavra é uma sequência de letras ou algarismos: \w sem o "_".
# Em Python o \w inclui as letras acentuadas (á, ç, ...), por isso os acentos ficam.
WORD_RE = re.compile(r"[^\W_]+")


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
