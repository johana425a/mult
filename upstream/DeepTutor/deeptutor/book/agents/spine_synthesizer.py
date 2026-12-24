"""
SpineSynthesizer
================

Stage 2 of the BookEngine pipeline (replaces the legacy ``SpineAgent``).

Implements a multi-round **Draft → Critique → Revise** reasoning loop driven
by the notes on all of the learner's materials (:mod:`..materials`) and by an
``ExplorationReport`` produced by ``SourceExplorer``. The synthesiser emits
*both* a chapter ``Spine`` AND a directed ``ConceptGraph`` in a single shot so
the two stay in sync. Every chapter names the pages that it is written from.

Pipeline (default ``max_rounds=2``):

1. **Draft** — one LLM call that produces ``{concept_graph, chapters}``.
2. **Critique** — second LLM call that checks coverage / ordering / cycles
   and returns ``{issues, verdict}``. It hears which pages no chapter uses.
3. **Revise** — third LLM call that incorporates the critique.

If the critique or the revision fails, the draft stands. If the draft itself
fails, the error is raised: DeepSteam does not hand the learner a book of one
made-up "Overview" chapter as if it were the outline they asked for (ADR 0043).

After the LLM rounds, deterministic post-processing applies:

- **Coverage padding** — concepts with no covering chapter are attached to
  the most relevant existing chapter (Jaccard over labels).

The chapters stay in the order in which the model wrote them. They used to be
sorted by the ``depends_on`` edges of the concept graph. "A depends_on B" can be
read both ways, models write both, and one that turned the edges round turned
the whole book round: its first chapter came last (ADR 0099).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
import re
from typing import Any

from deeptutor.agents.base_agent import BaseAgent
from deeptutor.reading.search import terms_of
from deeptutor.services.llm.types import StreamOutcome
from deeptutor.utils.model_replies import (
    ask_until_enough,
    first_value,
    reply_object,
    rows_of,
    words,
)

from ..chapter_map import with_root
from ..errors import OutlineUnavailable
from ..evidence import balanced_slice, excerpt_of
from ..materials import BookMaterials
from ..models import (
    BookProposal,
    Chapter,
    ConceptEdge,
    ConceptGraph,
    ConceptNode,
    ContentType,
    ExplorationReport,
    Spine,
)

logger = logging.getLogger(__name__)

# The longest draft the critique and the revision get to see. They always see
# all of it: a revision of half an outline is an outline without its last half.
_WHOLE_DRAFT_CHARS = 80_000

# What one chapter takes in the reply, with its concepts and their links.
_TOKENS_PER_CHAPTER = 1_500

_CHAPTER_NUMBER = re.compile(
    r"^\s*(?:第\s*[\d一二三四五六七八九十]{1,3}\s*[章节讲课]|chapter\s+\d{1,2}|\d{1,2}\s*[.、)）:：])\s*[:：.、\-–—]?\s*",
    re.IGNORECASE,
)


def _chapter_title(value: Any) -> str:
    """A title without its own number: the page numbers the chapters."""
    title = words(value, 160)
    return _CHAPTER_NUMBER.sub("", title, count=1).strip(" *#") or title


_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+([^\r\n]+)", re.MULTILINE)
_KEEP_HEADINGS = re.compile(
    r"(?:見出し|章題|章名|章タイトル)(?:と順番|と順序)?[をはも]?\s*"
    r"(?:(?:原文|原稿|元)のまま|そのまま|原文どおり|変えない|変更しない|維持して|残して)"
    r"(?!にしない|にせず|にしなく)"
    r"|(?<!不)(?<!不要)(?<!无需)(?<!勿)(?:保留|保持)原?(?:章节标题|章标题|章名|小标题)"
    r"|(?<!not )(?<!n't )(?<!never )\b(?:keep|preserve|retain) "
    r"(?:the |all )?(?:original )?chapter (?:headings|titles)\b",
    re.IGNORECASE,
)


def _restore_manuscript_headings(
    chapters: list[Chapter], request: str, materials: BookMaterials | None
) -> None:
    """Match the original spelling once, before the map and the learner's edits."""
    first = _HEADING.search(request)
    instructions = request[: first.start()] if first else request
    if not _KEEP_HEADINGS.search(instructions):
        return

    def headings(text: str) -> list[str]:
        return [
            title for match in _HEADING.finditer(text)
            if (title := match[1].strip()) and _CHAPTER_NUMBER.match(title)
        ]

    originals = headings(request)
    if not originals and materials:
        originals = [name for chunk in materials.chunks for name in headings(chunk.text)]
    # A repeated or unmatched heading cannot safely be assigned by position.
    by_title = {_chapter_title(name).casefold(): name for name in originals}
    if len(by_title) != len(originals) or len(originals) != len(chapters):
        return
    if set(by_title) != {chapter.title.casefold() for chapter in chapters}:
        return
    for chapter in chapters:
        chapter.title = by_title[chapter.title.casefold()]
        chapter.prerequisites = [by_title.get(p.casefold(), p) for p in chapter.prerequisites]


def read_outline(raw: str) -> dict[str, Any]:
    """The chapters and the concept graph of a reply, in any usable form."""
    data = reply_object(raw)
    names = ("chapters", "outline", "spine", "sections", "toc", "章节", "目录")
    for inner in list(data.values()):
        if isinstance(inner, dict) and not rows_of(data, "chapters"):
            # {"spine": {"chapters": [...]}, "concept_graph": {...}}
            if isinstance(inner.get("chapters"), list):
                data = {**data, **inner}
    rows = [row for row in rows_of(data, *names) if isinstance(row, (dict, str))]
    if len(rows) == 1 and isinstance(rows[0], str):
        # One sentence is an apology, not an outline.
        rows = []
    chapters = [row if isinstance(row, dict) else {"title": row} for row in rows]
    if not chapters:
        numbered = [line.strip(" *#\t") for line in raw.splitlines()]
        titles = [line for line in numbered if _CHAPTER_NUMBER.match(line) and len(line) <= 120]
        chapters = [{"title": line} for line in titles] if len(titles) >= 2 else []
    return {**data, "chapters": [row for row in chapters if _title_of(row)]}


def _title_of(row: dict[str, Any]) -> str:
    return _chapter_title(
        first_value(row, ("title", "name", "chapter_title", "heading", "chapter", "标题", "章节"))
    )


def _completed_from(draft: dict[str, Any], revised: dict[str, Any]) -> dict[str, Any]:
    """What a revision does not mention, the pages or the notes of a chapter, stays as it was."""
    named = {_title_of(row).casefold(): row for row in draft["chapters"]}
    for row in revised["chapters"]:
        before = named.get(_title_of(row).casefold(), {})
        if not row.get("source_pages"):
            row["source_pages"] = before.get("source_pages") or []
        row.setdefault("author_notes", before.get("author_notes"))
    return revised


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def _slug(text: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "_" for ch in (text or "").strip())
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_")[:48] or "concept"


_FALLBACK_SYSTEM = (
    "Design BOTH a concept_graph and a chapter spine. "
    'Output JSON with keys {"concept_graph": {"nodes":[...], "edges":[...]}, '
    '"chapters": [...]}.'
)
_FALLBACK_USER = (
    "Proposal:\n{proposal_block}\n\n{materials_block}\n\nExploration:\n{exploration_summary}"
)


# ─────────────────────────────────────────────────────────────────────────────
# Agent
# ─────────────────────────────────────────────────────────────────────────────


class SpineSynthesizer(BaseAgent):
    """Draft → Critique → Revise spine designer with concept-graph output."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        api_version: str | None = None,
        language: str = "en",
        # None, not "openai": BaseAgent falls back to the configured
        # provider only when this is falsy. Hard-coding it forced every
        # user onto the OpenAI wire format. Matches the pattern in
        # deeptutor/agents/research/pipeline.py:403.
        binding: str | None = None,
        *,
        max_rounds: int = 2,
    ) -> None:
        super().__init__(
            module_name="book",
            agent_name="spine_synthesizer",
            api_key=api_key,
            base_url=base_url,
            api_version=api_version,
            language=language,
            binding=binding,
        )
        self.max_rounds = max(1, max_rounds)
        self._room = 0

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    async def process(self, *args: Any, **kwargs: Any) -> Spine:
        """``BaseAgent.process`` adapter — forwards to :meth:`synthesize`."""
        return await self.synthesize(*args, **kwargs)

    async def synthesize(
        self,
        *,
        book_id: str,
        proposal: BookProposal,
        exploration: ExplorationReport | None,
        materials: BookMaterials | None = None,
        request: str = "",
        on_round: Callable[[str, dict[str, Any]], Awaitable[None] | None] | None = None,
    ) -> Spine:
        proposal_block = self._render_proposal(proposal, request)
        self._room = 4_000 + _TOKENS_PER_CHAPTER * proposal.estimated_chapters
        materials_block = "(none)"
        if materials:
            about = f"{proposal.title} {proposal.description} {proposal.scope}"
            materials_block = await asyncio.to_thread(materials.told, about=about) or "(none)"
        exploration_summary = (exploration.summary if exploration else "") or "(none)"
        candidate_concepts_text = (
            ", ".join(exploration.candidate_concepts)
            if exploration and exploration.candidate_concepts
            else "(none)"
        )
        chunks_block = self._render_chunks(exploration)

        # ── Round 1: Draft ─────────────────────────────────────────────
        draft = await self._draft(
            proposal_block=proposal_block,
            materials_block=materials_block,
            exploration_summary=exploration_summary,
            candidate_concepts_text=candidate_concepts_text,
            chunks_block=chunks_block,
        )
        if not draft.get("chapters"):
            raise OutlineUnavailable("The model wrote no outline that could be read.")
        if on_round:
            await _maybe_await(on_round("draft", draft))

        current = draft

        # ── Round 2+: Critique → Revise ───────────────────────────────
        for round_idx in range(1, self.max_rounds):
            if len(_safe_json(current)) > _WHOLE_DRAFT_CHARS:
                break
            critique = await self._critique(
                proposal_block=proposal_block,
                materials_block=materials_block,
                exploration_summary=exploration_summary,
                draft=current,
                loose_ends=self._loose_ends(current, materials),
            )
            if on_round:
                await _maybe_await(on_round(f"critique_{round_idx}", critique))

            verdict = str(critique.get("verdict") or "").lower()
            issues = critique.get("issues") or []
            if verdict == "ok" or not issues:
                break

            revised = await self._revise(
                proposal_block=proposal_block,
                materials_block=materials_block,
                draft=current,
                critique=critique,
            )
            # A revision may merge chapters. One that comes back with less than
            # half of them lost its text on the way, and the draft is better.
            if len(revised.get("chapters") or []) * 2 >= len(current["chapters"]):
                if not isinstance(revised.get("concept_graph"), dict):
                    revised["concept_graph"] = current.get("concept_graph")
                current = _completed_from(current, revised)
                if on_round:
                    await _maybe_await(on_round(f"revise_{round_idx}", current))

        spine = self._materialise(
            book_id=book_id,
            proposal=proposal,
            payload=current,
            exploration=exploration,
            materials=materials,
            request=request,
        )
        return spine

    def _loose_ends(self, outline: dict[str, Any], materials: BookMaterials | None) -> str:
        if not materials:
            return "(none)"
        graph = self._coerce_graph(outline.get("concept_graph"))
        chapters = self._coerce_chapters(outline["chapters"], graph, materials)
        return materials.loose_ends(chapters) or "(none)"

    # ------------------------------------------------------------------ #
    # Round helpers
    # ------------------------------------------------------------------ #

    async def _draft(
        self,
        *,
        proposal_block: str,
        materials_block: str,
        exploration_summary: str,
        candidate_concepts_text: str,
        chunks_block: str,
    ) -> dict[str, Any]:
        system_prompt = self.get_prompt("draft_system") or _FALLBACK_SYSTEM
        user_template = self.get_prompt("draft_user") or _FALLBACK_USER
        user_prompt = user_template.format(
            proposal_block=proposal_block,
            materials_block=materials_block,
            exploration_summary=exploration_summary,
            candidate_concepts=candidate_concepts_text,
            chunks_block=chunks_block,
        )
        return await self._ask(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            stage="spine_draft",
            read=read_outline,
            size=lambda outline: len(outline["chapters"]),
        )

    async def _critique(
        self,
        *,
        proposal_block: str,
        materials_block: str,
        exploration_summary: str,
        draft: dict[str, Any],
        loose_ends: str,
    ) -> dict[str, Any]:
        system_prompt = self.get_prompt("critique_system")
        user_template = self.get_prompt("critique_user")
        if not system_prompt or not user_template:
            return {"issues": [], "verdict": "ok"}
        user_prompt = user_template.format(
            proposal_block=proposal_block,
            materials_block=materials_block,
            exploration_summary=exploration_summary,
            draft_block=_safe_json(draft),
            loose_ends=loose_ends,
        )
        try:
            return await self._ask(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                stage="spine_critique",
                read=reply_object,
                size=len,
            )
        except Exception as exc:
            logger.warning(f"SpineSynthesizer critique failed, the draft stands: {exc}")
            return {"issues": [], "verdict": "ok"}

    async def _revise(
        self,
        *,
        proposal_block: str,
        materials_block: str,
        draft: dict[str, Any],
        critique: dict[str, Any],
    ) -> dict[str, Any]:
        system_prompt = self.get_prompt("revise_system")
        user_template = self.get_prompt("revise_user")
        if not system_prompt or not user_template:
            return {}
        user_prompt = user_template.format(
            proposal_block=proposal_block,
            materials_block=materials_block,
            critique_block=_clip(_safe_json(critique), 2400),
            draft_block=_safe_json(draft),
        )
        try:
            return await self._ask(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                stage="spine_revise",
                read=read_outline,
                size=lambda outline: len(outline["chapters"]),
            )
        except Exception as exc:
            logger.warning(f"SpineSynthesizer revision failed, the draft stands: {exc}")
            return {}

    async def _ask(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        stage: str,
        read: Callable[[str], dict[str, Any]],
        size: Callable[[dict[str, Any]], int],
    ) -> dict[str, Any]:
        from ..blocks._language import language_directive

        system_prompt = system_prompt.rstrip() + language_directive(self.language)

        async def _run(reasoning_effort: str | None) -> str:
            # Collect the whole stream before parsing. Its terminal reason
            # distinguishes a capped, repairable fragment from a finished JSON
            # object; accepting that fragment can silently lose chapters.
            outcome = StreamOutcome()
            chunks: list[str] = []
            async for chunk in self.stream_llm(
                user_prompt=user_prompt,
                system_prompt=system_prompt,
                response_format={"type": "json_object"},
                max_tokens=max(self.get_max_tokens(), self._room),
                stage=stage,
                reasoning_effort=reasoning_effort,
                outcome=outcome,
            ):
                chunks.append(chunk)
            if outcome.unfinished:
                return ""
            return "".join(chunks)

        # A reasoning model can spend the whole budget thinking and return
        # nothing to parse; the second request asks the same question with
        # thinking turned down (#1316).
        return await ask_until_enough(_run, read, size=size)

    # ------------------------------------------------------------------ #
    # Materialise: payload → Spine + ConceptGraph (with validation)
    # ------------------------------------------------------------------ #

    def _materialise(
        self,
        *,
        book_id: str,
        proposal: BookProposal,
        payload: dict[str, Any],
        exploration: ExplorationReport | None,
        materials: BookMaterials | None = None,
        request: str = "",
    ) -> Spine:
        raw_graph = self._coerce_graph(payload.get("concept_graph"))
        chapters_raw = payload.get("chapters")
        chapters = self._coerce_chapters(chapters_raw, raw_graph, materials)

        if not chapters:
            raise OutlineUnavailable("The model wrote no outline that could be read.")

        _restore_manuscript_headings(chapters, request, materials)
        raw_graph = _ensure_full_coverage(chapters, raw_graph)

        for idx, chapter in enumerate(chapters):
            chapter.order = idx

        # ── Build a chapter-level mind map for the Overview page ──────
        # The user-facing graph should map 1-to-1 with chapters so the
        # Overview concept map reads like a mind map of the book.
        chapter_map = _build_chapter_map(
            chapters,
            raw_graph,
            book_title=proposal.title,
        )

        return Spine(
            book_id=book_id,
            chapters=chapters,
            concept_graph=chapter_map,
            exploration_summary=(exploration.summary if exploration else ""),
            left_out=materials.left_out(chapters) if materials else [],
        )

    # ------------------------------------------------------------------ #
    # Coercers
    # ------------------------------------------------------------------ #

    @staticmethod
    def _coerce_graph(raw: Any) -> ConceptGraph:
        if not isinstance(raw, dict):
            return ConceptGraph()
        nodes_raw = raw.get("nodes") or []
        edges_raw = raw.get("edges") or []

        nodes: list[ConceptNode] = []
        seen_ids: set[str] = set()
        for item in nodes_raw if isinstance(nodes_raw, list) else []:
            if not isinstance(item, dict):
                continue
            label = _clip(str(item.get("label") or ""), 80)
            if not label:
                continue
            nid = _slug(str(item.get("id") or label))
            if not nid or nid in seen_ids:
                continue
            seen_ids.add(nid)
            try:
                weight = float(item.get("weight", 1.0))
            except (TypeError, ValueError):
                weight = 1.0
            nodes.append(
                ConceptNode(
                    id=nid,
                    label=label,
                    description=_clip(str(item.get("description") or ""), 240),
                    weight=max(0.05, min(1.0, weight)),
                )
            )

        edges: list[ConceptEdge] = []
        seen_edges: set[tuple[str, str, str]] = set()
        for item in edges_raw if isinstance(edges_raw, list) else []:
            if not isinstance(item, dict):
                continue
            src = _slug(str(item.get("src") or ""))
            dst = _slug(str(item.get("dst") or ""))
            if not src or not dst or src == dst:
                continue
            if src not in seen_ids or dst not in seen_ids:
                continue
            relation = str(item.get("relation") or "depends_on").strip().lower()
            if relation not in {"depends_on", "extends", "related"}:
                relation = "depends_on"
            key = (src, dst, relation)
            if key in seen_edges:
                continue
            seen_edges.add(key)
            edges.append(
                ConceptEdge(
                    src=src,
                    dst=dst,
                    relation=relation,
                    rationale=_clip(str(item.get("rationale") or ""), 240),
                )
            )

        return ConceptGraph(nodes=nodes, edges=edges)

    @staticmethod
    def _coerce_chapters(
        raw: Any, graph: ConceptGraph, materials: BookMaterials | None = None
    ) -> list[Chapter]:
        if not isinstance(raw, list):
            return []
        node_ids = {n.id for n in graph.nodes}
        chapters: list[Chapter] = []
        seen_titles: set[str] = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            title = _title_of(item)
            if not title or title.lower() in seen_titles:
                continue
            seen_titles.add(title.lower())

            objectives_raw = rows_of(
                {"rows": first_value(item, ("learning_objectives", "objectives", "goals", "学习目标"))},
                "rows",
            )
            objectives = [text for text in (words(o, 200) for o in objectives_raw) if text][:6]

            content_type = ContentType.THEORY
            try:
                content_type = ContentType(
                    str(item.get("content_type") or "theory").strip().lower()
                )
            except ValueError:
                content_type = ContentType.THEORY
            if content_type == ContentType.OVERVIEW:
                # Overview is reserved for engine-injected first chapter.
                content_type = ContentType.THEORY

            prereq_raw = item.get("prerequisites") or []
            prerequisites = (
                [title for title in map(_chapter_title, prereq_raw) if title][:4]
                if isinstance(prereq_raw, list)
                else []
            )

            covers_raw = item.get("covers") or []
            covers = []
            if isinstance(covers_raw, list):
                for c in covers_raw:
                    cid = _slug(str(c or ""))
                    if cid and cid in node_ids and cid not in covers:
                        covers.append(cid)

            chapter = Chapter(
                title=title,
                learning_objectives=objectives,
                content_type=content_type,
                places=materials.places(item.get("source_pages")) if materials else [],
                prerequisites=prerequisites,
                summary=words(first_value(item, ("summary", "description", "摘要")), 400),
                author_notes=words(first_value(item, ("author_notes", "写作要求")), 600),
            )
            # Stash covered concept ids on the chapter (extra="allow" enabled).
            chapter.__pydantic_extra__ = chapter.__pydantic_extra__ or {}
            chapter.__pydantic_extra__["covers"] = covers
            chapters.append(chapter)
        return chapters

    # ------------------------------------------------------------------ #
    # Renderers
    # ------------------------------------------------------------------ #

    @staticmethod
    def _render_proposal(proposal: BookProposal, request: str = "") -> str:
        words_of_the_learner = request.strip()
        return (
            (f"learner_request: {words_of_the_learner}\n" if words_of_the_learner else "")
            + f"title: {proposal.title}\n"
            f"description: {proposal.description}\n"
            f"scope: {proposal.scope}\n"
            f"target_level: {proposal.target_level}\n"
            f"estimated_chapters: {proposal.estimated_chapters}\n"
            f"rationale: {proposal.rationale}"
        )

    @staticmethod
    def _render_chunks(exploration: ExplorationReport | None) -> str:
        """What a search has found, and passages of materials that nobody took notes on."""
        chunks = [
            chunk
            for chunk in (exploration.chunks if exploration else ())
            if chunk.place is None or exploration.skimmed
        ]
        return "\n".join(
            f"- [{chunk.kb_name or chunk.source}] {excerpt_of(chunk, limit=280)}"
            for chunk in balanced_slice(chunks, limit=18)
        ) or "(none)"


# ─────────────────────────────────────────────────────────────────────────────
# Validation helpers
# ─────────────────────────────────────────────────────────────────────────────


def _build_chapter_map(
    chapters: list[Chapter],
    raw_graph: ConceptGraph,
    *,
    book_title: str = "",
) -> ConceptGraph:
    """Derive a chapter-level mind map where each node IS a chapter.

    Edges come from two sources (merged, deduplicated):
    1. Concept-graph ``depends_on`` edges — lifted to chapter level via the
       ``covers`` mapping.
    2. Explicit ``prerequisites`` on each chapter (matched by title).

    Both lead from the earlier chapter to the later one. That is the order the
    reader meets them in, whichever way round the model has written the edge.

    If multiple root chapters exist (no incoming edges) and a *book_title* is
    given, a virtual root node is added to form a connected tree, giving the
    rendered Mermaid diagram a clear mind-map shape.
    """

    # ── Node per chapter ──────────────────────────────────────────────
    slug_of: dict[str, str] = {}  # chapter.id → slug
    title_to_slug: dict[str, str] = {}  # chapter.title.lower() → slug
    concept_to_slug: dict[str, str] = {}  # concept_id → owning chapter slug
    nodes: list[ConceptNode] = []

    for idx, ch in enumerate(chapters):
        slug = _slug(ch.title) or f"ch_{idx}"
        # Ensure uniqueness
        base = slug
        counter = 2
        while slug in {n.id for n in nodes}:
            slug = f"{base}_{counter}"
            counter += 1

        slug_of[ch.id] = slug
        title_to_slug[ch.title.strip().lower()] = slug
        for cid in (ch.__pydantic_extra__ or {}).get("covers") or []:
            concept_to_slug.setdefault(cid, slug)

        nodes.append(
            ConceptNode(
                id=slug,
                label=ch.title,
                description=ch.summary or "",
                weight=1.0,
                chapter_id=ch.id,
            )
        )

    # ── Edges: concept-graph dependencies lifted to chapter level ─────
    place = {node.id: idx for idx, node in enumerate(nodes)}
    seen_edges: set[tuple[str, str]] = set()
    edges: list[ConceptEdge] = []

    def lead(one: str | None, other: str | None, rationale: str = "") -> None:
        if not one or not other or one == other:
            return
        earlier, later = sorted((one, other), key=place.__getitem__)
        if (earlier, later) in seen_edges:
            return
        seen_edges.add((earlier, later))
        edges.append(
            ConceptEdge(src=earlier, dst=later, relation="depends_on", rationale=rationale)
        )

    for edge in raw_graph.edges:
        if edge.relation == "depends_on":
            lead(concept_to_slug.get(edge.src), concept_to_slug.get(edge.dst), edge.rationale)

    # ── Edges: explicit prerequisite titles ───────────────────────────
    for ch in chapters:
        for prereq_title in ch.prerequisites:
            lead(title_to_slug.get(prereq_title.strip().lower()), slug_of.get(ch.id))

    return with_root(ConceptGraph(nodes=nodes, edges=edges), book_title)


def _ensure_full_coverage(chapters: list[Chapter], graph: ConceptGraph) -> ConceptGraph:
    """Attach uncovered concept nodes to the most relevant chapter (Jaccard)."""
    if not graph.nodes or not chapters:
        return graph

    covered: set[str] = set()
    for ch in chapters:
        for nid in (ch.__pydantic_extra__ or {}).get("covers") or []:
            covered.add(nid)

    def _tokenize(text: str) -> set[str]:
        return set(terms_of((text or "").replace("_", " ")))

    chapter_tokens = [
        _tokenize(f"{ch.title} {ch.summary} {' '.join(ch.learning_objectives)}") for ch in chapters
    ]

    for node in graph.nodes:
        if node.id in covered:
            continue
        node_tokens = _tokenize(f"{node.label} {node.description}")
        if not node_tokens:
            target_idx = 0
        else:
            best_idx = 0
            best_score = -1.0
            for idx, ctoks in enumerate(chapter_tokens):
                if not ctoks:
                    score = 0.0
                else:
                    inter = len(node_tokens & ctoks)
                    union = len(node_tokens | ctoks)
                    score = inter / union if union else 0.0
                if score > best_score:
                    best_idx = idx
                    best_score = score
            target_idx = best_idx

        target = chapters[target_idx]
        target.__pydantic_extra__ = target.__pydantic_extra__ or {}
        covers = list(target.__pydantic_extra__.get("covers") or [])
        if node.id not in covers:
            covers.append(node.id)
        target.__pydantic_extra__["covers"] = covers
        node.chapter_id = target.id
        covered.add(node.id)

    # Fill chapter_id for nodes already covered.
    for ch in chapters:
        for nid in (ch.__pydantic_extra__ or {}).get("covers") or []:
            node = graph.node_by_id(nid)
            if node and not node.chapter_id:
                node.chapter_id = ch.id

    return graph


# ─────────────────────────────────────────────────────────────────────────────
# Misc helpers
# ─────────────────────────────────────────────────────────────────────────────


def _safe_json(payload: Any) -> str:
    import json

    try:
        return json.dumps(payload, ensure_ascii=False)
    except Exception:
        return str(payload)


async def _maybe_await(value: Any) -> None:
    import inspect

    if inspect.isawaitable(value):
        await value


__all__ = ["SpineSynthesizer"]
