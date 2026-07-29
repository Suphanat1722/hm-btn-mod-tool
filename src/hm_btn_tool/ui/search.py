from __future__ import annotations

from functools import lru_cache

from pythainlp.tokenize import word_tokenize


def _literal_spans(text: str, term: str) -> tuple[tuple[int, int], ...]:
    spans: list[tuple[int, int]] = []
    start = 0
    while (match := text.find(term, start)) >= 0:
        spans.append((match, len(term)))
        start = match + max(1, len(term))
    return tuple(spans)


def _contains_thai(text: str) -> bool:
    return any("\u0e00" <= character <= "\u0e7f" for character in text)


@lru_cache(maxsize=32_768)
def _word_boundaries(text: str) -> frozenset[int]:
    boundaries = {0, len(text)}
    cursor = 0
    for token in word_tokenize(text, engine="newmm", keep_whitespace=True):
        token_start = text.find(token, cursor)
        if token_start < 0:
            return frozenset((0, len(text)))
        boundaries.add(token_start)
        cursor = token_start + len(token)
        boundaries.add(cursor)
    return frozenset(boundaries)


def find_search_spans(text: str, term: str) -> tuple[tuple[int, int], ...]:
    """Return literal matches, constrained to Thai word boundaries when needed."""
    folded_text = text.casefold()
    folded_term = term.strip().casefold()
    if not folded_term:
        return ()
    literal = _literal_spans(folded_text, folded_term)
    if not literal or not _contains_thai(folded_term):
        return literal
    boundaries = _word_boundaries(folded_text)
    return tuple(
        (start, length)
        for start, length in literal
        if start in boundaries and start + length in boundaries
    )
