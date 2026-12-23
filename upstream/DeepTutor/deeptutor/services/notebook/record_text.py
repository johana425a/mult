"""What saved records give to a prompt, and what a record says about itself."""

from __future__ import annotations

import re
from typing import Any

from deeptutor.utils.passages import best_passage, shares

#: Below this a piece of a record says too little to answer from.
_MIN_SHARE = 400
#: The heading and the blank lines around a record.
_OVERHEAD = 40

#: How a saved conversation marks who speaks: in English from older pages, in
#: the learner's language from the chat tool and today's pages.
_SPEAKERS = {
    "user": "user", "用户": "user", "提问": "user",
    "assistant": "assistant", "助手": "assistant", "回答": "assistant",
    "system": "system", "系统": "system",
}  # fmt: skip
ROLE_HEADING = re.compile(rf"^#{{1,6}}\s*({'|'.join(_SPEAKERS)})\s*$", re.IGNORECASE | re.MULTILINE)
_MARKS = re.compile(r"!\[[^\]]*\]\([^)]*\)|```[\w+-]*|^\s*(?:#{1,6}|>|[-*+]|\d{1,2}[.、)])\s+|\*\*|__|`|\$\$", re.MULTILINE)
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")


def role_of(heading: str) -> str:
    """``user``, ``assistant`` or ``system`` for a heading that names a speaker."""
    return _SPEAKERS.get(heading.strip().lstrip("#").strip().lower(), "")


def records_text(
    records: list[dict[str, Any]], question: str = "", *, limit: int
) -> tuple[str, bool]:
    """The records below their titles, and whether all of their text is there.

    When *limit* cannot hold them, every record keeps the passage that is about
    *question*. When there are too many for that, those that share the most
    words with it are kept, and the others are named.
    """
    rows = [(record, _body(record)) for record in records]
    rows = [(record, body) for record, body in rows if body]
    heads = [_head(record) for record, _ in rows]
    if sum(len(body) + len(head) + _OVERHEAD for (_, body), head in zip(rows, heads, strict=True)) <= limit:
        text = "\n\n".join(f"## {head}\n{body}" for (_, body), head in zip(rows, heads, strict=True))
        return text, True

    fits = max(1, limit // (_MIN_SHARE + _OVERHEAD))
    left_out: list[str] = []
    kept = list(range(len(rows)))
    if len(rows) > fits:
        from deeptutor.reading.search import terms_of

        terms = terms_of(question)
        words = [f"{head}\n{body}".lower() for (_, body), head in zip(rows, heads, strict=True)]
        ranked = sorted(kept, key=lambda i: -sum(term in words[i] for term in terms))
        kept = sorted(ranked[:fits])
        left_out = [heads[index] for index in ranked[fits:]]
    room = limit - sum(len(heads[index]) + _OVERHEAD for index in kept)
    given = shares([len(rows[index][1]) for index in kept], max(0, room))
    blocks = [
        f"## {heads[index]}\n{best_passage(rows[index][1], question, share)}"
        for index, share in zip(kept, given, strict=True)
    ]
    if left_out:
        named = ", ".join(left_out[:20])
        blocks.append(f"[{len(left_out)} more record(s) are not shown here: {named}]")
    return "\n\n".join(blocks), False


def plain_summary(output: str, *, limit: int = 200) -> str:
    """The beginning of what a record says, for a list, without a model.

    Of a saved conversation that is the first answer, not the question that is
    already its title.
    """
    parts = ROLE_HEADING.split(str(output or ""))
    said = [
        text
        for role, text in zip(parts[1::2], parts[2::2], strict=False)
        if role_of(role) == "assistant" and text.strip()
    ]
    text = " ".join(_LINK.sub(r"\1", _MARKS.sub("", said[0] if said else ROLE_HEADING.sub("", output or ""))).split())
    text = text.strip("- ")
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _body(record: dict[str, Any]) -> str:
    return str(record.get("output") or record.get("summary") or "").strip()


def _head(record: dict[str, Any]) -> str:
    title = " ".join(str(record.get("title") or record.get("id") or "Untitled").split())[:120]
    notebook = " ".join(str(record.get("notebook_name") or "").split())[:60]
    return f"{title} ({notebook})" if notebook else title


__all__ = ["ROLE_HEADING", "plain_summary", "records_text", "role_of"]
