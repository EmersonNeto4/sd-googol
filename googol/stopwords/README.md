# Stopwords

Palavras tão comuns que não ajudam a distinguir páginas ("de", "que", "the", ...). O `parsing.py` tira-as do texto antes de as páginas irem para o índice.

| Ficheiro | Língua | Palavras | Fonte |
| --- | --- | --- | --- |
| `stopwords-pt.txt` | português | 560 | [stopwords-iso/stopwords-pt](https://github.com/stopwords-iso/stopwords-pt) |
| `stopwords-en.txt` | inglês | 1298 | [stopwords-iso/stopwords-en](https://github.com/stopwords-iso/stopwords-en) |

Ambas fazem parte da coleção [stopwords-iso](https://github.com/stopwords-iso/stopwords-iso), indicada pelo professor, e são iguais às do `stopwords-iso.json` do repositório principal. Foram copiadas sem alterações a 30/10/2026. Licença MIT, de Gene Diaz: ver [LICENSE](LICENSE).

Formato: uma palavra por linha, em minúsculas e em UTF-8.

**Limitação:** as listas do stopwords-iso são muito abrangentes e incluem algumas palavras com conteúdo (ex.: `sistema`, `grupo`, `computer`, `research`). Estas palavras não entram no índice, por isso não se pode pesquisar por elas. Para o AND funcionar, os termos da pesquisa têm de passar pelo mesmo `tokenize`: uma stopword que chegue ao barrel não está no índice e anula a interseção.
