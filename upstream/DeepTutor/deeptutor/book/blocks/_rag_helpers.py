"""What the sources of a book say, for the block that is being written.

First what the book has already read: the materials with their pages, and what
was found in its knowledge bases when it was planned. Those that have more than
that are asked again when it says little about the block. A failure is swallowed:
a block can be written without its sources, and its metadata says so.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import zip_longest
import logging
from typing import TYPE_CHECKING

from deeptutor.utils.passages import shares, tokens_in

from ..evidence import ChapterSources, Passage, room_for, within
from ..models import SourceAnchor
from ._prompts import get_book_prompt, load_book_prompts

if TYPE_CHECKING:
    from .base import BlockContext

logger = logging.getLogger(__name__)

#: Sources for a text of some length, and for a short block such as a callout.
TEXT_TOKENS = 5_000
SHORT_TOKENS = 2_500
_MAX_SEARCHED = 6


@dataclass
class RagLookup:
    """What the sources say about one thing."""

    text: str = ""
    #: Out of what the book has read.
    passages: list[Passage] = field(default_factory=list)
    #: Out of a search in the knowledge bases.
    anchors: list[SourceAnchor] = field(default_factory=list)
    used: bool = False


def _coerce_anchors(sources: list[dict] | None) -> list[SourceAnchor]:
    if not sources:
        return []
    anchors: list[SourceAnchor] = []
    for src in sources[:_MAX_SEARCHED]:
        if not isinstance(src, dict):
            continue
        ref = src.get("id") or src.get("doc_id") or src.get("path") or src.get("source") or ""
        snippet = src.get("text") or src.get("snippet") or src.get("content") or ""
        anchors.append(
            SourceAnchor(
                kind="kb",
                kb_name=str(src.get("kb_name") or src.get("kb") or "")[:120],
                ref=str(ref)[:200],
                snippet=str(snippet)[:300],
            )
        )
    return anchors


async def optional_rag_lookup(
    *, query: str, ctx: BlockContext, room: int = TEXT_TOKENS
) -> RagLookup:
    """What the sources of the book say about *query*, in about *room* tokens."""
    if not query.strip():
        return RagLookup()
    room = room_for(room)
    passages: list[Passage] = []
    if ctx.sources:
        passages = await asyncio.to_thread(ctx.sources.passages, query, room=room)
    searched = RagLookup()
    left = room - sum(tokens_in(passage.text) for passage in passages)
    if left * 2 > room and (bases := ctx.searched_bases):
        searched = await _search(query, bases, left)
        # It was asked for this very thing. What the plan of the book had found
        # in the same knowledge bases says the same once more, or less.
        asked = {anchor.kb_name for anchor in searched.anchors}
        passages = [
            passage
            for passage in passages
            if passage.chunk.source != "kb" or passage.chunk.kb_name[:120] not in asked
        ]
    text = "\n\n".join(filter(None, [*(passage.text for passage in passages), searched.text]))
    return RagLookup(text=text, passages=passages, anchors=searched.anchors, used=bool(text))


async def _search(query: str, knowledge_bases: list[str], room: int) -> RagLookup:
    """Ask every knowledge base of the book at once."""
    from deeptutor.agents._shared.turn_knowledge import turn_knowledge

    # Only what ``rag_search`` can read. The evidence of a PageIndex library is
    # gathered once, by SourceExplorer's own agent loop.
    libraries = (await turn_knowledge(knowledge_bases)).searched
    rows = await asyncio.gather(*(_ask_library(query, name) for name in libraries))
    found = _on_subject(query, [row for row in rows if row.used])
    given = shares([tokens_in(row.text) for row in found], room)
    texts = [within(row.text, limit, query) for row, limit in zip(found, given, strict=True)]
    in_turn = zip_longest(*(row.anchors for row in found))
    return RagLookup(
        text="\n\n".join(filter(None, texts)),
        anchors=[anchor for turn in in_turn for anchor in turn if anchor],
        used=bool(found),
    )


def _on_subject(query: str, found: list[RagLookup]) -> list[RagLookup]:
    """*found* without the libraries that share no word with *query*.

    An index returns its nearest passages even when it holds nothing on the
    subject, and such text only leads the writer away.
    """
    if len(found) < 2:
        return found
    from deeptutor.reading.search import terms_of  # the reading package is heavy

    terms = terms_of(query)
    hits = [sum(term in row.text.lower() for term in terms) for row in found]
    return [row for row, count in zip(found, hits) if count] or found


async def _ask_library(query: str, kb_name: str) -> RagLookup:
    try:
        from deeptutor.tools.rag_tool import rag_search

        result = await rag_search(query=query, kb_name=kb_name)
    except Exception as exc:
        logger.debug(f"RAG lookup skipped ({kb_name}): {exc}")
        return RagLookup()

    if not isinstance(result, dict):
        return RagLookup()

    # RAGService reports failure in-band: it fills `answer` with an error
    # message ("RAG search failed.", "needs re-index", …) and flags it with
    # `error_type` / `needs_reindex`. Reading `answer` unconditionally fed that
    # message into the generator as if it were retrieved evidence, so a broken
    # index quietly became source material in the finished book.
    if result.get("error_type") or result.get("needs_reindex"):
        logger.debug(
            f"RAG lookup unusable ({kb_name}): "
            f"error_type={result.get('error_type')!r} "
            f"needs_reindex={bool(result.get('needs_reindex'))}"
        )
        return RagLookup()

    answer = str(result.get("answer") or result.get("content") or "").strip()
    sources = result.get("sources")
    anchors = _coerce_anchors(sources if isinstance(sources, list) else None)
    for anchor in anchors:
        anchor.kb_name = anchor.kb_name or kb_name[:120]
    return RagLookup(
        text=answer,
        anchors=anchors,
        used=bool(answer or sources),
    )


def told(found: RagLookup, language: str) -> str:
    """*found* as a prompt has it, with the rules for its use; empty when there is nothing."""
    if not found.text:
        return ""
    prompts = load_book_prompts("sources", language)
    return get_book_prompt(prompts, "passages").format(passages=found.text) + "\n\n"


async def noted(
    sources: ChapterSources | None, *, about: str = "", room: int, language: str
) -> str:
    """What the materials say on the pages of the chapter, as a prompt has it.

    The passages of a knowledge base have no notes. Then it is the summary of
    what was found there for the whole book.
    """
    if sources is None:
        return ""
    lines = await asyncio.to_thread(sources.notes, about=about, room=room_for(room))
    prompts = load_book_prompts("sources", language)
    if lines:
        text = get_book_prompt(prompts, "notes").format(notes="\n".join(lines))
    elif sources.summary:
        text = get_book_prompt(prompts, "summary").format(summary=sources.summary)
    else:
        return ""
    return text + "\n\n"


def came_from(ctx: BlockContext, found: Iterable[RagLookup]) -> list[SourceAnchor]:
    """Where all of *found* stands, each place once: the pages first, in their order."""
    rows = list(found)
    passages = [passage for row in rows for passage in row.passages]
    anchors = ctx.sources.anchors(passages) if ctx.sources else []
    searched: dict[tuple[str, str], SourceAnchor] = {}
    for anchor in (anchor for row in rows for anchor in row.anchors):
        searched.setdefault((anchor.kb_name, anchor.ref), anchor)
    return [*anchors, *list(searched.values())[:_MAX_SEARCHED]]


__all__ = [
    "SHORT_TOKENS",
    "TEXT_TOKENS",
    "RagLookup",
    "came_from",
    "noted",
    "optional_rag_lookup",
    "told",
]
