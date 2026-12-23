"""
SourceExplorer
==============

Stage 2 prep of the BookEngine pipeline.

Given the user's confirmed ``BookProposal`` plus the ``BookInputs`` snapshot,
``SourceExplorer`` gathers what the book is written from and keeps it in an
``ExplorationReport``, which drives every later stage.

What the learner chose (files, notebooks, chats, the documents of a knowledge
base) is read from its first page to its last, and the report has the notes on
every page and the text (:mod:`..materials`, ADR 0099). A knowledge base that has
more than was read is searched as well. For it there are two more LLM calls:

1. Query design (``queries_system`` / ``queries_user``) — turns the proposal
   into a small, diverse set of search queries, which run *in parallel* across
   queries × KBs.
2. Synthesis (``summary_system`` / ``summary_user``) — distils the retrieved
   chunks into a short summary, candidate concepts, and notes. Pages that have
   only a picture are looked at here as well.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from deeptutor.agents.base_agent import BaseAgent
from deeptutor.core.context import UnifiedContext
from deeptutor.learning.material_notes import Tell
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.llm.structured_retry import json_with_reasoning_retry
from deeptutor.services.llm.types import StreamOutcome

from ..evidence import PICTURE_ONLY, balanced_slice, excerpt_of, source_text
from ..materials import BookMaterials
from ..models import (
    BookInputs,
    BookProposal,
    ExplorationReport,
    SourceChunk,
    is_from_base,
)

logger = logging.getLogger(__name__)

# The sweep runs one retrieval per (knowledge base x query) pair, and each is a
# vector search plus — on most backends — an LLM synthesis call. Left ungated,
# eight KBs against a dozen queries fired ~100 concurrent provider calls.
RETRIEVAL_CONCURRENCY = 6
MAX_RETRIEVAL_CALLS = 48
#: Tables and formulas of the summary prompt as data, next to their text.
_MAX_STRUCTURED_CHARS = 40_000


# Retrieval queries should follow the *sources*, not the book. Say so explicitly
# rather than leaving the model to guess from the prompt's own language.
_QUERY_LANGUAGE_HINT = (
    "\n\n[Query language] Write each query in the language the source material is "
    "most likely written in — usually the language of the user's intent or the "
    "knowledge base itself. Where a concept has a widely used English term "
    "(model names, algorithms, APIs), include it verbatim. These queries are "
    "matched against documents, never shown to the reader."
)


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


# ─────────────────────────────────────────────────────────────────────────────
# Defaults / fallbacks
# ─────────────────────────────────────────────────────────────────────────────


_DEFAULT_QUERIES = [
    "overview and definition",
    "core mechanisms and theory",
    "representative examples and case studies",
    "common pitfalls and edge cases",
    "applications and use cases",
    "comparisons and history",
]


_FALLBACK_QUERIES_SYSTEM = (
    "Design 4-8 short, diverse search queries that, run against the user's "
    "knowledge bases, will surface useful evidence for the proposed book. "
    'Output JSON: {"queries": ["..."]}'
)
_FALLBACK_QUERIES_USER = (
    "Intent:\n{user_intent}\n\nProposal:\n{proposal_block}\n\n"
    "KBs: {kb_list}\n\nExtra context:\n{extra_context}\n\n"
    "Respond with the JSON object only."
)
_FALLBACK_SUMMARY_SYSTEM = (
    "Summarise the retrieved chunks. Output JSON: "
    '{"summary": str, "candidate_concepts": [str], "notes": [str]}.'
)
_FALLBACK_SUMMARY_USER = (
    "Intent:\n{user_intent}\n\nProposal title: {proposal_title}\n\n"
    "Coverage:\n{coverage_block}\n\nChunks:\n{chunks_block}\n\n"
    "Respond with the JSON object only."
)


# ─────────────────────────────────────────────────────────────────────────────
# Agent
# ─────────────────────────────────────────────────────────────────────────────


class SourceExplorer(BaseAgent):
    """Gathers the sources of a book into an ``ExplorationReport``."""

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
        max_queries: int = 8,
        chunks_per_query: int = 4,
    ) -> None:
        super().__init__(
            module_name="book",
            agent_name="source_explorer",
            api_key=api_key,
            base_url=base_url,
            api_version=api_version,
            language=language,
            binding=binding,
        )
        self.max_queries = max_queries
        self.skipped_knowledge_bases: list[str] = []
        self.failed_knowledge_bases: dict[str, Exception] = {}
        self.chunks_per_query = chunks_per_query

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    async def process(self, *args: Any, **kwargs: Any) -> Any:
        """``BaseAgent.process`` adapter — forwards to :meth:`explore`."""
        return await self.explore(*args, **kwargs)

    async def explore(
        self,
        *,
        book_id: str,
        proposal: BookProposal,
        inputs: BookInputs,
        materials: BookMaterials | None = None,
        stream: StreamBus | None = None,
        tell: Tell | None = None,
    ) -> ExplorationReport:
        """Read the materials and search the knowledge bases; *tell* hears of the pages read."""

        intent = (inputs.user_intent or proposal.description or "").strip()
        kb_list = [name for name in inputs.knowledge_bases if name not in inputs.whole_bases]
        from deeptutor.services.rag.pipelines.pageindex import (
            validate_pageindex_oss_selection,
        )

        validate_pageindex_oss_selection(kb_list)

        # Validate/fetch selected workspace visuals before anything is asked of
        # the model. A text-only provider must not spend calls and then silently
        # produce a book from the OCR fragments alone.
        from deeptutor.learning.models import TopicSource
        from deeptutor.learning.workspace_visuals import collect_workspace_visuals

        visuals = await collect_workspace_visuals(
            [TopicSource.model_validate(row) for row in inputs.source_refs
             if row.get("kind") == "workspace_file"],
            model=self.get_model(), binding=self.binding,
        )
        if materials is None:
            materials = await asyncio.to_thread(BookMaterials, inputs, language=self.language)
        await materials.begin()

        self.failed_knowledge_bases = {}
        queries: list[str] = []
        found: list[SourceChunk] = []
        if kb_list:
            queries = await self._design_queries(
                proposal=proposal, inputs=inputs, knowledge_bases=kb_list
            )
            queries = (queries or _DEFAULT_QUERIES)[: self.max_queries]
            found = _each_once(await self._retrieve_kb_chunks(queries, kb_list, stream=stream))
            found = _not_read_yet(found, inputs)
        if self.failed_knowledge_bases and not found and not materials.chunks:
            # Nothing was read at all. Reported as "no relevant content", a
            # broken index produced a book that looked like it had sources.
            raise next(iter(self.failed_knowledge_bases.values()))

        # A page that is only a picture says nothing unless a model looks at it.
        pages = [
            chunk
            for chunk in materials.chunks
            if source_text(chunk) != PICTURE_ONLY or _pictured(chunk, visuals)
        ]
        pictured = [chunk for chunk in pages if _pictured(chunk, visuals)]
        chunks = [*found, *pages]
        coverage: dict[str, int] = {}
        for ch in chunks:
            coverage[ch.source] = coverage.get(ch.source, 0) + 1

        # The materials have their notes. What was found in a knowledge base is
        # summarised, and so is what the pictures show.
        summary, concepts, notes = "", [], []
        if found or pictured:
            summary, concepts, notes = await self._summarise(
                proposal=proposal,
                intent=intent,
                chunks=[*found, *pictured],
                coverage=coverage,
                visuals=visuals,
            )
        if visuals.unseen:
            notes = [*notes, visuals.unseen_note()]
        await materials.wait(tell)

        # Connected KBs contributed nothing because nothing could read them.
        # Say so in the report rather than letting an empty contribution look
        # like a source with no relevant content.
        if self.skipped_knowledge_bases:
            notes = [
                *notes,
                "Not swept (no local index — these need their own capability): "
                + ", ".join(self.skipped_knowledge_bases),
            ]
        if self.failed_knowledge_bases:
            notes = [*notes, "Search failed: " + ", ".join(self.failed_knowledge_bases)]

        return ExplorationReport(
            book_id=book_id,
            queries=queries,
            chunks=chunks,
            summary=summary,
            coverage=coverage,
            candidate_concepts=concepts,
            notes=notes,
            unseen_pictures=visuals.unseen,
            unread_knowledge_bases=[
                name
                for name in (*self.skipped_knowledge_bases, *self.failed_knowledge_bases)
                if not any(chunk.kb_name == name for chunk in chunks)
            ],
            whole_bases=inputs.whole_bases,
            page_notes=materials.page_notes,
            skimmed=materials.skimmed,
        )

    # ------------------------------------------------------------------ #
    # Step 1 — query design
    # ------------------------------------------------------------------ #

    async def _design_queries(
        self,
        *,
        proposal: BookProposal,
        inputs: BookInputs,
        knowledge_bases: list[str],
    ) -> list[str]:
        system_prompt = self.get_prompt("queries_system") or _FALLBACK_QUERIES_SYSTEM
        # Deliberately no language directive here. These strings are matched
        # against document text, not shown to anyone: pinning them to the book's
        # language starves retrieval whenever the sources are written in a
        # different one. The summary below *is* reader-facing and does get it.
        system_prompt = system_prompt.rstrip() + _QUERY_LANGUAGE_HINT
        user_template = self.get_prompt("queries_user") or _FALLBACK_QUERIES_USER

        intent = (inputs.user_intent or proposal.description or "").strip() or "(empty)"
        kb_list = ", ".join(knowledge_bases) or "(none)"
        proposal_block = (
            f"title: {proposal.title}\n"
            f"description: {proposal.description}\n"
            f"scope: {proposal.scope}\n"
            f"target_level: {proposal.target_level}\n"
            f"estimated_chapters: {proposal.estimated_chapters}"
        )
        extra_context_lines: list[str] = []
        if inputs.notebook_refs:
            extra_context_lines.append(
                f"- Notebook records selected: "
                f"{sum(len(r.record_ids) for r in inputs.notebook_refs) or 'all'}"
            )
        if inputs.chat_history:
            recent = inputs.chat_history[-4:]
            extra_context_lines.append(
                "- Recent chat highlights: " + " | ".join(_clip(m.content, 120) for m in recent)
            )
        if inputs.question_categories or inputs.question_entries:
            extra_context_lines.append(
                f"- Quiz items: cats={len(inputs.question_categories)} "
                f"entries={len(inputs.question_entries)}"
            )
        extra_context = "\n".join(extra_context_lines) or "(none)"

        user_prompt = user_template.format(
            user_intent=intent,
            proposal_block=proposal_block,
            kb_list=kb_list,
            extra_context=extra_context,
        )

        async def _run(reasoning_effort: str | None) -> str:
            chunks: list[str] = []
            outcome = StreamOutcome()
            async for piece in self.stream_llm(
                user_prompt=user_prompt,
                system_prompt=system_prompt,
                response_format={"type": "json_object"},
                stage="explore_queries",
                reasoning_effort=reasoning_effort,
                outcome=outcome,
            ):
                chunks.append(piece)
            if outcome.unfinished:
                return ""
            return "".join(chunks)

        try:
            payload = await json_with_reasoning_retry(
                _run,
                expected_key="queries",
                logger_instance=self.logger,
            )
        except Exception as exc:
            logger.warning(f"SourceExplorer query LLM failed: {exc}")
            return []

        queries_raw = payload.get("queries")
        if not isinstance(queries_raw, list):
            return []

        seen: set[str] = set()
        result: list[str] = []
        for q in queries_raw:
            text = str(q or "").strip()
            if not text:
                continue
            key = text.lower()
            if key in seen:
                continue
            seen.add(key)
            result.append(text[:160])
            if len(result) >= self.max_queries:
                break
        return result

    # ------------------------------------------------------------------ #
    # Step 2 — parallel RAG retrieval
    # ------------------------------------------------------------------ #

    @staticmethod
    def partition_knowledge_bases(kb_list: list[str]) -> tuple[list[str], list[str]]:
        """Split *kb_list* into (retrievable, unreachable).

        Only the KBs ``rag_search`` genuinely cannot reach are set aside: an
        Obsidian vault (no index — its capability navigates live files), a
        MarginNote 4 library (same shape: synced objects in their own store,
        reachable only through the MN4 tools) and a connected subagent (not a
        document collection). Sweeping those returned nothing and looked
        identical to a source that simply had no relevant content, so the
        reader never learned their vault contributed zero; reaching them
        properly means driving each capability, which is separate work, and
        naming them is the honest interim.

        Every other pointer KB *is* retrievable and is swept normally — a
        ``linked`` folder mounts an index built elsewhere, and ``lightrag_server``
        / ``ima`` offload retrieval over HTTP. Treating "connected" as
        "unsearchable" silently dropped those sources from every book.
        """
        retrievable: list[str] = []
        unreachable: list[str] = []
        for kb in kb_list:
            try:
                from deeptutor.knowledge.kb_types import supports_rag_retrieval
                from deeptutor.multi_user.knowledge_access import resolve_kb_metadata

                meta = resolve_kb_metadata(kb)
            except Exception:  # noqa: BLE001 - unresolvable → treat as ordinary
                meta = None
            (retrievable if supports_rag_retrieval(meta) else unreachable).append(kb)
        return retrievable, unreachable

    async def _retrieve_kb_chunks(
        self,
        queries: list[str],
        kb_list: list[str],
        *,
        stream: StreamBus | None = None,
    ) -> list[SourceChunk]:
        kb_list, connected = self.partition_knowledge_bases(kb_list)
        if connected:
            self.skipped_knowledge_bases = list(connected)
            logger.info(
                "source exploration skipped %d connected KB(s) with no local index: %s",
                len(connected),
                ", ".join(connected),
            )

        pageindex_kbs: list[str] = []
        traditional_kbs: list[str] = []
        for kb in kb_list:
            try:
                from deeptutor.multi_user.knowledge_access import resolve_kb
                from deeptutor.services.rag.factory import (
                    PAGEINDEX_OSS_PROVIDER,
                    PAGEINDEX_PROVIDER,
                )
                from deeptutor.services.rag.provider_binding import resolve_bound_provider

                resource = resolve_kb(kb, require_write=False)
                provider = resolve_bound_provider(str(resource.base_dir), resource.name)
            except Exception:
                provider = ""
            (
                pageindex_kbs
                if provider in {PAGEINDEX_PROVIDER, PAGEINDEX_OSS_PROVIDER}
                else traditional_kbs
            ).append(kb)

        pageindex_chunks = await self._retrieve_pageindex_chunks(
            queries,
            pageindex_kbs,
            stream=stream,
        )
        if not traditional_kbs:
            return pageindex_chunks

        try:
            from deeptutor.tools.rag_tool import retrieve_material
        except Exception as exc:  # pragma: no cover - import guard
            logger.warning(f"rag_tool unavailable: {exc}")
            return pageindex_chunks

        async def _one_query(kb: str, query: str) -> list[SourceChunk]:
            try:
                result = await retrieve_material(query=query, kb_name=kb)
            except Exception as exc:
                logger.warning(f"rag_search({kb}, {query!r}) failed: {exc}")
                self.failed_knowledge_bases[kb] = exc
                return []
            if not isinstance(result, dict):
                return []
            sources = result.get("sources")
            if not isinstance(sources, list):
                return []

            answer = str(result.get("answer") or result.get("content") or "").strip()
            out: list[SourceChunk] = []
            for idx, src in enumerate(sources[: self.chunks_per_query]):
                if not isinstance(src, dict):
                    continue
                ref = (
                    src.get("id")
                    or src.get("doc_id")
                    or src.get("path")
                    or src.get("source")
                    or f"{kb}#{idx}"
                )
                text = src.get("text") or src.get("snippet") or src.get("content") or ""
                score = src.get("score") or src.get("similarity") or 0.0
                try:
                    score_f = float(score)
                except (TypeError, ValueError):
                    score_f = 0.0
                out.append(
                    SourceChunk(
                        chunk_id=str(ref)[:200],
                        kb_name=kb,
                        source="kb",
                        ref=str(ref)[:200],
                        text=_clip(str(text), 1200),
                        score=score_f,
                        query=query,
                    )
                )
            # If RAG returned an answer but no usable sources, surface it as
            # a synthesised chunk so the spine still has something to chew on.
            if not out and answer:
                out.append(
                    SourceChunk(
                        chunk_id=f"{kb}::synth::{abs(hash(query)) % 10_000}",
                        kb_name=kb,
                        source="kb",
                        ref=f"synthesised::{kb}",
                        text=_clip(answer, 1200),
                        score=0.0,
                        query=query,
                        metadata={"synthesised": True},
                    )
                )
            return out

        # Query-major, not KB-major: the pair list gets trimmed below, and
        # trimming a KB-major list would starve the last knowledge bases of
        # every query. Interleaving keeps coverage even when the budget bites.
        pairs = [(kb, q) for q in queries for kb in traditional_kbs]
        if not pairs:
            return []

        dropped = 0
        if len(pairs) > MAX_RETRIEVAL_CALLS:
            dropped = len(pairs) - MAX_RETRIEVAL_CALLS
            pairs = pairs[:MAX_RETRIEVAL_CALLS]
            logger.info(
                f"source exploration capped at {MAX_RETRIEVAL_CALLS} retrievals "
                f"({len(traditional_kbs)} KBs x {len(queries)} queries); {dropped} skipped"
            )

        # Every pair is a retrieval plus, on most backends, an LLM synthesis
        # call. Firing all of them at once trips provider rate limits and
        # spikes memory; a gate keeps the sweep fast without the stampede.
        gate = asyncio.Semaphore(RETRIEVAL_CONCURRENCY)

        async def _guarded(kb: str, query: str) -> list[SourceChunk]:
            async with gate:
                return await _one_query(kb, query)

        gathered = await asyncio.gather(
            *(_guarded(kb, q) for kb, q in pairs), return_exceptions=False
        )
        chunks: list[SourceChunk] = []
        for batch in gathered:
            chunks.extend(batch)
        return [*pageindex_chunks, *chunks]

    async def _retrieve_pageindex_chunks(
        self,
        queries: list[str],
        kb_list: list[str],
        *,
        stream: StreamBus | None,
    ) -> list[SourceChunk]:
        if not kb_list:
            return []
        from deeptutor.services.rag.pipelines.pageindex.reasoning import (
            read_pageindex_with_agent,
        )

        query_block = "\n".join(f"- {query}" for query in queries)

        async def read_one(kb: str) -> SourceChunk | None:
            try:
                result = await read_pageindex_with_agent(
                    kb_name=kb,
                    system_prompt=(
                        "You are the SourceExplorer for a book workflow. Build a dense evidence "
                        "brief that later planning and block-generation stages can reuse. Cover "
                        "the supplied research questions, preserve concrete facts and page "
                        "references, and do not draft the book itself."
                    ),
                    user_prompt=f"Collect source evidence for these questions:\n{query_block}",
                    context=UnifiedContext(
                        user_message=query_block,
                        knowledge_bases=[kb],
                    ),
                    stream=stream,
                    source="book_source_explorer",
                    stage="exploration",
                )
            except Exception as exc:
                logger.warning("PageIndex SourceExplorer failed for %s: %s", kb, exc)
                self.failed_knowledge_bases[kb] = exc
                return None
            if not result.text:
                return None
            return SourceChunk(
                chunk_id=f"pageindex::{kb}",
                kb_name=kb,
                source="kb",
                ref=f"pageindex::{kb}",
                text=_clip(result.text, 8000),
                score=1.0,
                query="; ".join(queries),
                metadata={"provider": result.tool_context.provider, "sources": result.sources},
            )

        rows = await asyncio.gather(*(read_one(kb) for kb in kb_list))
        return [row for row in rows if row is not None]

    # ------------------------------------------------------------------ #
    # Step 3 — synthesis LLM call
    # ------------------------------------------------------------------ #

    async def _summarise(
        self,
        *,
        proposal: BookProposal,
        intent: str,
        chunks: list[SourceChunk],
        coverage: dict[str, int],
        visuals: Any,
    ) -> tuple[str, list[str], list[str]]:
        from ..blocks._language import language_directive

        system_prompt = self.get_prompt("summary_system") or _FALLBACK_SUMMARY_SYSTEM
        system_prompt = system_prompt.rstrip() + language_directive(self.language)
        user_template = self.get_prompt("summary_user") or _FALLBACK_SUMMARY_USER

        # Send only the most informative slice to the synthesiser — but pick it
        # per source, not by a global sort. Scores come from different engines
        # (cosine, BM25, a remote service's own scale) and are not comparable,
        # so ranking them together let one KB's numbers crowd out every other.
        slice_chunks = balanced_slice(chunks, limit=24)
        chunks_block = "\n".join(
            f"- [{c.source}/{c.kb_name or 'n/a'}] (q={c.query!r}) {excerpt_of(c, limit=320)}{evidence}"
            for c, evidence in zip(slice_chunks, _structured_evidence(slice_chunks))
        )
        coverage_block = ", ".join(f"{k}={v}" for k, v in coverage.items()) or "(none)"

        user_prompt = user_template.format(
            user_intent=intent or "(empty)",
            proposal_title=proposal.title,
            proposal_scope=proposal.scope,
            coverage_block=coverage_block,
            chunks_block=chunks_block,
        )

        async def _run(reasoning_effort: str | None) -> str:
            buf: list[str] = []
            outcome = StreamOutcome()
            async for piece in self.stream_llm(
                user_prompt=user_prompt,
                system_prompt=system_prompt,
                response_format={"type": "json_object"},
                stage="explore_summary",
                reasoning_effort=reasoning_effort,
                outcome=outcome,
                **({"messages": visuals.messages(system_prompt, user_prompt), "allow_image_fallback": False}
                   if visuals.manifest else {}),
            ):
                buf.append(piece)
            if outcome.unfinished:
                return ""
            return "".join(buf)

        try:
            payload = await json_with_reasoning_retry(
                _run,
                expected_key="summary",
                logger_instance=self.logger,
            )
            if visuals.manifest and not str(payload.get("summary") or "").strip():
                raise ValueError("The vision model did not return a source summary.")
        except Exception as exc:
            if visuals.manifest:
                from deeptutor.learning.workspace_visuals import WorkspaceVisualError

                raise WorkspaceVisualError(
                    "Image reading is incomplete. Check the selected vision model and retry; generation has not continued with text alone."
                ) from exc
            logger.warning(f"SourceExplorer summary LLM failed: {exc}")
            return ("", [], [])

        summary = _clip(str(payload.get("summary") or ""), 2400)
        concepts_raw = payload.get("candidate_concepts")
        notes_raw = payload.get("notes")
        concepts = _coerce_str_list(concepts_raw, max_items=24, max_len=80)
        notes = _coerce_str_list(notes_raw, max_items=8, max_len=240)
        if visuals.manifest:
            # Persist source identity and the dispatch evidence, never base64.
            for chunk in chunks:
                if chunk.source == "workspace_file":
                    chunk.metadata["visual_evidence"] = [
                        item for item in visuals.manifest
                        if item["path"] == chunk.ref
                        and item["document_sha256"] == chunk.metadata.get("document_sha256")
                        and item["locator"] == chunk.metadata.get("locator")
                    ]
            notes.append(f"The vision model received {len(visuals.manifest)} selected source images. This covers only the current selection; it does not verify the whole book or perfect recognition.")
        return summary, concepts, notes


def _each_once(chunks: list[SourceChunk]) -> list[SourceChunk]:
    """What several searches have found, without the repetitions."""
    found: dict[tuple[str, str, str], SourceChunk] = {}
    for chunk in chunks:
        found.setdefault((chunk.kb_name, chunk.ref, chunk.text[:200]), chunk)
    return list(found.values())


def _not_read_yet(found: list[SourceChunk], inputs: BookInputs) -> list[SourceChunk]:
    """*found* without the passages of the documents that the book has whole."""
    whole = [
        (row["metadata"]["kb_name"], f"/{row['metadata']['path']}")
        for row in inputs.source_refs
        if is_from_base(row) and not row["metadata"].get("partial")
    ]

    def known(chunk: SourceChunk) -> bool:
        place = "/" + chunk.ref.replace("\\", "/")
        return any(chunk.kb_name == base and place.endswith(path) for base, path in whole)

    return [chunk for chunk in found if not known(chunk)]


def _pictured(chunk: SourceChunk, visuals: Any) -> bool:
    """Whether the model gets a picture of this page."""
    return any(
        item["document_sha256"] == chunk.metadata.get("document_sha256")
        and item["locator"] == chunk.metadata.get("locator")
        for item in visuals.manifest
    )


def _structured_evidence(chunks: list[SourceChunk]) -> list[str]:
    """Tables and formulas as data, for as many chunks as the prompt has room for.

    Their text is in the excerpt already, so a large table is left out here
    instead of ending the book.
    """
    room = _MAX_STRUCTURED_CHARS
    evidence = []
    for chunk in chunks:
        data = {
            key: chunk.metadata[key]
            for key in ("locator", "equations", "table")
            if chunk.source == "workspace_file" and chunk.metadata.get(key)
        }
        text = json.dumps(data, ensure_ascii=False) if len(data) > ("locator" in data) else ""
        shown = bool(text) and len(text) <= room
        room -= len(text) if shown else 0
        evidence.append(f"\nStructured source evidence: {text}" if shown else "")
    return evidence


def _coerce_str_list(raw: Any, *, max_items: int, max_len: int) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        text = str(item or "").strip()
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(_clip(text, max_len))
        if len(out) >= max_items:
            break
    return out


__all__ = ["SourceExplorer"]
