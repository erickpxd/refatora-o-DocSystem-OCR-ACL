"""Política de roteamento: decide se uma consulta pode ir ao Search Service.

Princípio: **rotear só o que o serviço consegue responder com fidelidade**.
Tudo o que a política não reconhece como consulta simples segue pelo índice
Tantivy legado (comportamento idêntico ao monólito puro — o fallback "híbrido"
permitido pela Issue 9).

Regras (aplicadas em ``SearchRouter`` antes de qualquer HTTP):

1. Ordenação por campo (``sort_field`` definido, ex.: ``ordering=created``)
   fica no legado — o serviço só ordena por relevância.
2. Consulta vazia/whitespace fica no legado — o serviço retornaria zero termos
   (``re.findall(r"\\w+")``) e a resposta vazia só desperdiçaria um HTTP.
3. No modo ``query`` (gramática avançada do Paperless: ``tag:x``,
   ``AND``/``OR``/``NOT``, parênteses, aspas, curingas, ``campo:``) a consulta
   fica no legado — o serviço não interpreta gramática (gap de contrato,
   issues 2/4 do repositório irmão).
4. A consulta (após ``strip``) deve ser **um único token ASCII alfanumérico**
   (``[A-Za-z0-9]+``) em qualquer modo. Sondagens legado×serviço mostraram
   que qualquer coisa além disso diverge de verdade:
   * **vários termos**: o legado exige TODOS (E lógico em ``text``/``query``)
     e o serviço aceita QUALQUER (contagem de substring) — o serviço devolve
     união onde o legado devolve interseção;
   * **acentuação/não-ASCII** (``cafe`` × ``café``): o índice legado dobra
     para ASCII (``ascii_fold``) e o serviço conta a substring crua;
   * **pontuação** (``zephyridine!``): o legado simples tokeniza por
     pedaços não-espaço e o serviço remove a pontuação com ``\\w+`` —
     cada motor casa um resultado diferente;
   * **substring × termo** (``mail`` × ``email``): coberto quando o serviço
     erra por completo pelo ``SEARCH_ACL_FALLBACK_ON_EMPTY``; a política
     minimiza (não elimina) o resíduo ao rotear só tokens raros inteiros.
5. ``more_like_id``/autocompletar nem chegam aqui: não são métodos roteados
   (ficam 100% legados por construção).

Limite conhecido: o serviço casa por *substring* sobre título+conteúdo+tags
(sem campo ``correspondent``/``document_type``; nos modos ``text``/``title``
o legado também não busca tags). Casos em que o serviço não tem como
responder devolvem vazio e o ``SEARCH_ACL_FALLBACK_ON_EMPTY`` devolve a
consulta ao legado.
"""

from __future__ import annotations

import re
from typing import Final

# Modos de busca do Paperless (espelha ``documents.search.SearchMode``).
MODE_QUERY: Final = "query"
MODE_TEXT: Final = "text"
MODE_TITLE: Final = "title"

# Único formato roteável: um token ASCII alfanumérico (ver regra 4).
_SIMPLE_TOKEN_RE: Final = re.compile(r"[A-Za-z0-9]+\Z")

# Construções da gramática avançada (?query=): valor de campo, operadores
# booleanos, agrupamentos, aspas e curingas. Conservador de propósito —
# qualquer dúvida, a consulta vai ao legado.
_ADVANCED_GRAMMAR_RE: Final = re.compile(
    r"""
    :                  # prefixo de campo (tag:, type:, correspondent:, ...)
    | [()\[\]{}]       # agrupamento / intervalos
    | ["*?]            # aspas e curingas
    | \b(?:AND|OR|NOT|NEAR)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)


def normalize_mode(search_mode: object) -> str:
    """Converte o modo recebido (enum do Paperless, string ou None) em string.

    ``None`` (chamador que omitiu o argumento) equivale ao padrão do legado,
    ``SearchMode.QUERY``.
    """
    value = getattr(search_mode, "value", search_mode)
    if value is None:
        return MODE_QUERY
    return str(value)


def should_route(
    query: str | None,
    *,
    search_mode: object,
    sort_field: str | None = None,
) -> bool:
    """Decide se a consulta deve ser enviada ao Search Service.

    Args:
        query: texto exatamente como o Paperless repassaria ao Tantivy.
        search_mode: modo de busca (query/text/title; enum ou string).
        sort_field: campo de ordenação Tantivy solicitado — quando definido e
            não ``score``, a ordenação não é por relevância e o serviço não
            atende.

    Returns:
        ``True`` se a consulta deve ir ao serviço; caso contrário, o legado
        responde sem nenhuma chamada HTTP.
    """
    if sort_field is not None:
        return False
    if query is None:
        return False
    text = str(query)
    if not text.strip():
        return False
    if normalize_mode(search_mode) == MODE_QUERY and _ADVANCED_GRAMMAR_RE.search(text):
        return False
    return bool(_SIMPLE_TOKEN_RE.fullmatch(text.strip()))
