"""The part of a long text that a prompt has room for."""

from __future__ import annotations

import re

#: Chinese, Japanese and Korean: about one token for each character.
_DENSE = re.compile(r"[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]")


def tokens_in(text: str) -> int:
    """About how many tokens *text* has for a model, rather too many than too few."""
    dense = len(_DENSE.findall(text))
    return dense + (len(text) - dense) // 3


def best_passage(text: str, query: str, limit: int) -> str:
    """The stretch of *text* that shares the most words with *query*."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    from deeptutor.reading.search import terms_of  # the reading package is heavy

    terms = terms_of(query)
    start = 0
    if terms:
        lowered = text.lower()
        step = max(1, limit // 2)
        start = max(
            range(0, max(1, len(text) - step), step),
            key=lambda at: (sum(term in lowered[at : at + limit] for term in terms), -at),
        )
    if start:
        # Begin with a sentence, when one begins nearby.
        window = text[start : start + limit // 4]
        opening = re.search(r"[\n。！？.!?]\s*", window)
        start += opening.end() if opening else 0
    piece = text[start : start + limit].rstrip()
    return ("…" if start else "") + piece + ("…" if start + limit < len(text) else "")


def both_ends(text: str, limit: int) -> str:
    """The beginning and the end of a long message, with ``[… 2300 …]`` for what is left out."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    head, tail = text[: limit // 2].rstrip(), text[-(limit // 2) :].lstrip()
    return f"{head}\n[… {len(text) - len(head) - len(tail)} …]\n{tail}"


def shares(lengths: list[int], limit: int) -> list[int]:
    """How much of *limit* each of several texts gets; short ones pass theirs on."""
    given = [0] * len(lengths)
    room = limit
    waiting = sorted(range(len(lengths)), key=lengths.__getitem__)
    while waiting:
        index = waiting.pop(0)
        given[index] = min(lengths[index], room // (len(waiting) + 1))
        room -= given[index]
    return given


__all__ = ["best_passage", "both_ends", "shares", "tokens_in"]
