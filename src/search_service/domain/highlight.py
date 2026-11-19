"""Query-term matching used for snippets, highlight ranges and markup.

Matching mirrors the index: terms are word tokens compared case- and
accent-insensitively, and a text token matches when it *starts with* a term
(the FTS5 prefix semantics). Offsets always refer to the original text, in
Unicode code points, so they can be applied to the exact string returned in
the response.
"""

from __future__ import annotations

import html
import re
import unicodedata

# Letters and digits only, like the FTS5 ``unicode61`` tokenizer (underscore is
# a separator there, unlike ``\w``). Combining diacritical marks stay attached
# to their letter so decomposed text (``u`` + U+0301) is one word.
TOKEN_PATTERN = re.compile(r"(?:[^\W_]|[\u0300-\u036f])+")

Range = tuple[int, int]


def fold(text: str) -> str:
    """Case-fold and strip diacritics: ``Indústria`` -> ``industria``."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def query_terms(query: str) -> list[str]:
    """Distinct case-folded search terms in the order they were typed.

    Accents are kept: the index tokenizer decides how diacritics are folded,
    and ``find_ranges`` folds them again when matching text.
    """
    seen: dict[str, None] = {}
    for token in TOKEN_PATTERN.findall(query):
        seen.setdefault(token.casefold(), None)
    return list(seen)


def find_ranges(text: str, terms: list[str]) -> list[Range]:
    """``[start, end)`` ranges of the tokens in ``text`` matching any term."""
    folded_terms = tuple(fold(term) for term in terms)
    if not folded_terms:
        return []
    return [
        (match.start(), match.end())
        for match in TOKEN_PATTERN.finditer(text)
        if fold(match.group()).startswith(folded_terms)
    ]


def _splits_a_word(text: str, index: int) -> bool:
    """True when cutting ``text`` before ``index`` would split a word."""
    return 0 < index < len(text) and text[index - 1].isalnum() and text[index].isalnum()


def snippet_window(
    content: str, terms: list[str], before: int = 30, after: int = 100
) -> str:
    """Window of ``content`` around its first match, cut on word boundaries."""
    ranges = find_ranges(content, terms)
    position = ranges[0][0] if ranges else 0
    start = max(0, position - before)
    end = min(len(content), position + after)
    while start < position and _splits_a_word(content, start):
        start += 1
    while end > position and _splits_a_word(content, end):
        end -= 1
    return content[start:end].replace("\n", " ")


def render_html(text: str, ranges: list[Range]) -> str:
    """HTML-safe copy of ``text`` with each range wrapped in ``<em>``.

    Every character of ``text`` is escaped; ``<em>``/``</em>`` are the only
    markup in the result, so it is safe to inject with ``innerHTML``.
    """
    parts: list[str] = []
    cursor = 0
    for start, end in ranges:
        parts.append(html.escape(text[cursor:start]))
        parts.append(f"<em>{html.escape(text[start:end])}</em>")
        cursor = end
    parts.append(html.escape(text[cursor:]))
    return "".join(parts)
