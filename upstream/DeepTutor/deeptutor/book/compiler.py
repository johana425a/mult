"""
BookCompiler
============

Drives the per-page block-generation pipeline.

Responsibilities
----------------
1. Plan a page (call :class:`PagePlanner`) if it has no blocks yet.
2. For each block, look up the right :class:`BlockGenerator` and run it.
3. Persist the page after every block (atomic incremental progress).
4. Emit fine-grained ``BookStream`` events so the frontend can stream
   blocks as they become ready.
5. Aggregate page status (READY / PARTIAL / ERROR).

The compiler is intentionally isolated from the orchestrator (``BookEngine``)
so it can be reused by background workers, recovery flows, and ad-hoc
re-generation requests.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import time

from .agents.page_planner import SectionArchitect, runnable_block
from .blocks.base import BlockContext, get_block_registry
from .blocks.text import generate_bridge_text
from .brief import BookBrief
from .evidence import ChapterSources
from .model_selection import current_book_model
from .models import (
    Block,
    BlockStatus,
    BlockType,
    Book,
    Chapter,
    ContentType,
    Page,
    PageStatus,
    SourceAnchor,
)
from .storage import BookStorage, get_book_storage
from .streaming import STAGE_BLOCK, STAGE_COMPILATION, STAGE_PAGE_PLAN, BookStream

logger = logging.getLogger(__name__)


# Failure kinds (from ``blocks.base._classify_failure``) that say something is
# wrong with the *provider account* rather than with this particular block —
# a bad API key, an exhausted quota, an outage. One is worth retrying; a page
# made entirely of them means the next page will fail the same way.
SYSTEMIC_FAILURE_KINDS = frozenset({"rate_limit", "provider_error", "timeout"})


def _parse_allowed_block_types(values: object) -> set[BlockType] | None:
    if not isinstance(values, list):
        return None
    parsed: set[BlockType] = set()
    for value in values:
        if isinstance(value, BlockType):
            parsed.add(value)
            continue
        if not isinstance(value, str):
            continue
        try:
            parsed.add(BlockType(value.strip().lower()))
        except ValueError:
            continue
    return parsed or None


def is_planned(page: Page) -> bool:
    """Whether the blocks of the chapter itself exist.

    A note or an added block on a chapter that is not written yet is not the
    chapter. Taken for it, one note kept the chapter from ever being written.
    """
    return any(
        block.type != BlockType.USER_NOTE and not (block.metadata or {}).get("added_by_reader")
        for block in page.blocks
    )


def keep_version(block: Block) -> None:
    """Remember a readable block before it is written again."""
    if block.status == BlockStatus.READY and block.payload:
        block.metadata = {
            **(block.metadata or {}),
            "kept_version": {
                "type": block.type.value,
                "payload": block.payload,
                "source_anchors": [anchor.model_dump() for anchor in block.source_anchors],
            },
        }


def _settle_version(block: Block) -> None:
    """Drop the old version once there is a new one, or put it back without one.

    ``failure`` stays in the metadata, so the page can say that this is still
    the earlier text.
    """
    kept = block.metadata.pop("kept_version", None)
    if kept and block.status == BlockStatus.ERROR:
        block.type = BlockType(kept["type"])
        block.payload = kept["payload"]
        block.source_anchors = [SourceAnchor.model_validate(row) for row in kept["source_anchors"]]
        block.status = BlockStatus.READY
        block.error = ""


def _failures(page: Page) -> list[dict[str, Any]]:
    failed = (block for block in page.blocks if block.status == BlockStatus.ERROR)
    return [(block.metadata or {}).get("failure") or {} for block in failed]


def systemic_failure(page: Page) -> dict[str, Any]:
    """Why the next page would fail like *page* did — empty if it wouldn't.

    Lets the engine's breaker tell "this chapter didn't work" apart from
    "nothing is going to work until the user fixes their setup". It is the
    ``failure`` of one of the blocks, with the sentence for the reader.
    """
    failures = _failures(page)
    if lasting := next((row for row in failures if row.get("lasting")), None):
        # Whatever else the page has was written before the account ran empty.
        return lasting
    systemic = [row for row in failures if row.get("kind") in SYSTEMIC_FAILURE_KINDS]
    # A single flaky block is normal; a page that is *mostly* provider errors
    # means the next page will hit the same wall.
    if page.status != PageStatus.ERROR or not systemic or len(systemic) * 2 < len(failures):
        return {}
    return systemic[0]


def _passes(block: Block) -> bool:
    """Whether *block* was refused for a reason that goes away by itself."""
    failure = (block.metadata or {}).get("failure") or {}
    return block.status == BlockStatus.ERROR and bool(failure.get("code") and failure.get("retryable"))


def passing_failure(page: Page) -> dict[str, Any]:
    """The failure that has left gaps in *page* and passes by itself — empty if there is none."""
    if any(row.get("lasting") for row in _failures(page)):
        return {}
    return next((block.metadata["failure"] for block in page.blocks if _passes(block)), {})


def take_back_failures(page: Page) -> None:
    """The parts that the provider did not deliver are still to be written, not failed."""
    for block in page.blocks:
        if _passes(block):
            block.status, block.error = BlockStatus.PENDING, ""
            block.metadata = {name: row for name, row in block.metadata.items() if name != "failure"}
    page.status, page.error = PageStatus.PENDING, ""


def waits_for_the_model(page: Page) -> bool:
    """Whether a readable page still lacks parts that the provider did not deliver."""
    return page.status == PageStatus.PARTIAL and any(
        row.get("kind") in SYSTEMIC_FAILURE_KINDS for row in _failures(page)
    )


@dataclass
class CompilerOptions:
    """Knobs that influence how a page is compiled."""

    phase: int = 1
    """1 → only emit text/callout/quiz blocks (Phase 1 substitution)."""

    rag_enabled: bool = True
    """Whether block generators may call the RAG tool."""

    block_concurrency: int = 1
    """Maximum number of blocks generated in parallel for a single page.

    Phase 1 uses sequential (1) for predictable streaming order; later phases
    can crank this up for faster compilation.
    """

    persist_after_each_block: bool = True
    """Save the page JSON to disk after every block completes."""

    architect_llm_enabled: bool = True
    """When True, ``SectionArchitect`` may use the LLM layer to plan blocks."""

    block_retry_attempts: int = 1
    """Extra attempts for a block whose failure metadata says ``retryable``.

    Transient provider hiccups (a 429, a stalled response) are the single most
    common reason a block dies, and one backed-off retry recovers most of them
    — the difference between a chapter with a hole in it and a whole one.
    """

    block_retry_backoff_seconds: float = 2.0
    """Base delay before a retry; doubles per attempt."""


class BookCompiler:
    """Compile a single page (or list of pages) end-to-end."""

    def __init__(
        self,
        *,
        storage: BookStorage | None = None,
        options: CompilerOptions | None = None,
    ) -> None:
        self.storage = storage or get_book_storage()
        self.options = options or CompilerOptions()
        self.registry = get_block_registry()
        self.architect = SectionArchitect(
            phase=self.options.phase,
            llm_enabled=self.options.architect_llm_enabled,
        )

    # ── Public API ───────────────────────────────────────────────────────

    async def compile_page(
        self,
        *,
        book_id: str,
        chapter: Chapter,
        page: Page,
        stream: BookStream,
        knowledge_bases: list[str] | None = None,
        language: str = "en",
        depth: str | None = None,
        can_wait: bool = False,
    ) -> Page:
        """Plan (if needed) and generate every block on *page*.

        With ``can_wait`` the rest is left for later once the model does not
        answer. The next blocks would meet the same, and a story must not go on
        without the part that is missing.
        """
        await stream.book_event(
            "page_compile_started",
            {
                "page_id": page.id,
                "chapter_id": chapter.id,
                "title": page.title,
                "resolved_model": current_book_model(),
            },
            stage=STAGE_COMPILATION,
        )

        sources, brief = await self._read_for(book_id, chapter, language)

        await self._plan_if_needed(
            book_id,
            chapter,
            page,
            stream,
            language=language,
            depth=depth,
            sources=sources,
            brief=brief,
        )

        page.status = PageStatus.GENERATING
        self._save(page)

        ctx_factory = lambda block: BlockContext(  # noqa: E731
            book_id=book_id,
            chapter=chapter,
            page=page,
            block=block,
            language=language,
            knowledge_bases=knowledge_bases or [],
            rag_enabled=self.options.rag_enabled,
            sources=sources,
            brief=brief,
        )

        sem = asyncio.Semaphore(max(1, self.options.block_concurrency))

        async def _run(block: Block, prev: Block | None) -> None:
            async with sem:
                await self._generate_block(
                    book_id,
                    page,
                    block,
                    ctx_factory(block),
                    stream,
                    chapter=chapter,
                    language=language,
                    previous_block=prev,
                )

        # Sequential keeps streaming order; concurrent if requested.
        if self.options.block_concurrency <= 1:
            prev: Block | None = None
            for block in list(page.blocks):
                if block.status != BlockStatus.READY:
                    await _run(block, prev)
                    if can_wait and _passes(block):
                        break
                prev = block
        else:
            # Concurrent path uses planning order to derive prev pointers.
            pending: list[tuple[Block, Block | None]] = []
            prev = None
            for block in page.blocks:
                if block.status != BlockStatus.READY:
                    pending.append((block, prev))
                prev = block
            await asyncio.gather(*(_run(b, p) for b, p in pending))

        self._save(page, finalize=True)
        self.storage.append_log(
            book_id,
            f"page {page.id} → {page.status.value} "
            f"({sum(1 for b in page.blocks if b.status == BlockStatus.READY)}/{len(page.blocks)} blocks ready)",
            op="compile_page",
        )

        await stream.book_event(
            "page_compiled",
            {
                "page_id": page.id,
                "chapter_id": chapter.id,
                "status": page.status.value,
                "blocks": [
                    {"id": b.id, "type": b.type.value, "status": b.status.value}
                    for b in page.blocks
                ],
            },
            stage=STAGE_COMPILATION,
        )
        return page

    async def _read_for(
        self, book_id: str, chapter: Chapter, language: str
    ) -> tuple[ChapterSources, BookBrief]:
        """What *chapter* is written from, and how the learner wants it.

        A long textbook takes a moment to open.
        """

        def load() -> tuple[ChapterSources, BookBrief]:
            try:
                report = self.storage.load_exploration(book_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("The sources of %s could not be opened: %s", book_id, exc)
                report = None
            return (
                ChapterSources(report, chapter, language=language),
                self._brief_for(book_id, chapter, language),
            )

        return await asyncio.to_thread(load)

    def _brief_for(self, book_id: str, chapter: Chapter, language: str) -> BookBrief:
        book, inputs = self.storage.load_book(book_id), self.storage.load_inputs(book_id)
        spine = self.storage.load_spine(book_id)
        proposal = book.proposal if book else None
        chapters = [
            row
            for row in (spine.chapters if spine else [])
            if row.content_type != ContentType.OVERVIEW
        ]
        at = next((at for at, row in enumerate(chapters) if row.id == chapter.id), 0)
        before = chapters[at - 1].page_ids if at else []
        return BookBrief.of(
            chapter,
            language=language,
            request=inputs.user_intent if inputs else "",
            level=proposal.target_level if proposal else "",
            length=proposal.chapter_length if proposal else None,
            chapters=chapters,
            page_before=self.storage.load_page(book_id, before[0]) if before else None,
        )

    # ── Block-level helpers ──────────────────────────────────────────────

    def _save(self, page: Page, block: Block | None = None, *, finalize: bool = False) -> None:
        self.storage.refresh_page(page, block)
        if finalize:
            self._finalize_page_status(page)
        page.updated_at = time.time()
        self.storage.save_page(page)

    async def write_block(
        self,
        *,
        book: Book,
        chapter: Chapter,
        page: Page,
        block: Block,
    ) -> None:
        """Generate one block the reader asked for, as well as the page run does.

        With the sources of the book and a second attempt. The buttons on a
        block used to go straight to the generator: a block of a book made from
        files was written again without those files.
        """
        sources, brief = await self._read_for(book.id, chapter, book.language)
        await self._generate_with_retry(
            self.registry.get(block.type),
            BlockContext(
                book_id=book.id,
                chapter=chapter,
                page=page,
                block=block,
                language=book.language,
                knowledge_bases=book.knowledge_bases,
                rag_enabled=self.options.rag_enabled,
                sources=sources,
                brief=brief,
            ),
            block,
        )
        if block.status == BlockStatus.READY and "failure" not in block.metadata:
            # The text is machine-written again. Left on, the mark of the
            # reader's edit would exempt the block from every later run.
            block.metadata.pop("edited_by_user", None)
            ids = [item.id for item in page.blocks]
            position = ids.index(block.id) if block.id in ids else 0
            await self.attach_bridge_text(
                block,
                chapter=chapter,
                previous_block=page.blocks[position - 1] if position else None,
                language=book.language,
            )
        block.updated_at = time.time()
        self._save(page, block, finalize=True)

    async def _generate_block(
        self,
        book_id: str,
        page: Page,
        block: Block,
        ctx: BlockContext,
        stream: BookStream,
        *,
        chapter: Chapter,
        language: str,
        previous_block: Block | None,
    ) -> None:
        current = self.storage.load_page(book_id, page.id)
        on_page = current.block_by_id(block.id) if current is not None else block
        if on_page is None or on_page.status == BlockStatus.READY:
            # Removed, or written by the reader's own request, since the page
            # was planned.
            return

        # A page planned by another build may hold a block this one cannot make.
        block.type, block.params = runnable_block(block.type, block.params)
        await stream.book_event(
            "block_started",
            {
                "page_id": page.id,
                "block_id": block.id,
                "block_type": block.type.value,
            },
            stage=STAGE_BLOCK,
        )

        generator = self.registry.get(block.type)
        if generator is None:
            block.status = BlockStatus.ERROR
            block.error = f"No generator registered for block type {block.type.value}"
            logger.warning(block.error)
        else:
            await self._generate_with_retry(generator, ctx, block)

        if block.status == BlockStatus.READY and "failure" not in block.metadata:
            await self._attach_bridge_text(
                block, chapter=chapter, previous_block=previous_block, language=language
            )

        block.updated_at = time.time()

        if self.options.persist_after_each_block:
            self._save(page, block)
        else:
            self.storage.refresh_page(page, block)

        kind = "block_ready" if block.status == BlockStatus.READY else "block_error"
        await stream.book_event(
            kind,
            {
                "page_id": page.id,
                "block_id": block.id,
                "block_type": block.type.value,
                "status": block.status.value,
                "error": block.error,
                "failure": block.metadata.get("failure") if block.metadata else None,
                "payload_keys": list(block.payload.keys()),
                "resolved_model": block.metadata.get("resolved_model"),
            },
            stage=STAGE_BLOCK,
        )

    async def _generate_with_retry(self, generator, ctx: BlockContext, block: Block) -> None:
        """Run *generator*, retrying once (backed off) on a retryable failure.

        ``BlockGenerator.generate`` never raises — it records the outcome on the
        block, tagging failures with a ``kind`` and a ``retryable`` flag. This
        is the only place that acts on that flag; without it the classification
        was computed and then thrown away.

        A block that could be read before stays readable when it cannot be
        written again.
        """
        try:
            await self._generate_attempts(generator, ctx, block)
        finally:
            _settle_version(block)

    async def _generate_attempts(self, generator, ctx: BlockContext, block: Block) -> None:
        attempts = max(0, self.options.block_retry_attempts) + 1
        for attempt in range(attempts):
            t0 = time.time()
            await generator.generate(ctx)
            block.metadata.setdefault("generation_ms", int((time.time() - t0) * 1000))

            if block.status != BlockStatus.ERROR:
                return
            failure = (block.metadata or {}).get("failure") or {}
            if not failure.get("retryable") or attempt == attempts - 1:
                return

            delay = self.options.block_retry_backoff_seconds * (2**attempt)
            logger.info(
                f"block {block.id} ({block.type.value}) failed with "
                f"{failure.get('kind')}; retrying in {delay:.1f}s"
            )
            await asyncio.sleep(delay)
            block.metadata["retry_attempts"] = attempt + 1

    # ── Bridge text attachment ─────────────────────────────────────────

    async def attach_bridge_text(
        self,
        block: Block,
        *,
        chapter: Chapter,
        previous_block: Block | None,
        language: str,
    ) -> None:
        """If the block carries a ``transition_in`` hint, generate a short
        plain-text bridge paragraph and store it on the block's payload as
        ``bridge_text``. The hint stays on ``metadata`` so the bridge can be
        regenerated when the target block is replaced or refreshed.
        """
        hint = str((block.metadata or {}).get("transition_in") or "").strip()
        if not hint or previous_block is None:
            block.payload.pop("bridge_text", None)
            return

        previous_summary = f"{previous_block.type.value} block on {chapter.title}"
        try:
            text = await generate_bridge_text(
                chapter_title=chapter.title,
                previous_block_summary=previous_summary,
                next_block_hint=hint,
                language=language,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"bridge_text generation failed: {exc}")
            text = ""

        if text:
            block.payload["bridge_text"] = text
        else:
            block.payload.pop("bridge_text", None)

    async def _attach_bridge_text(
        self,
        block: Block,
        *,
        chapter: Chapter,
        previous_block: Block | None,
        language: str,
    ) -> None:
        await self.attach_bridge_text(
            block,
            chapter=chapter,
            previous_block=previous_block,
            language=language,
        )

    # ── Planning ─────────────────────────────────────────────────────────

    async def _plan_if_needed(
        self,
        book_id: str,
        chapter: Chapter,
        page: Page,
        stream: BookStream,
        *,
        language: str = "en",
        depth: str | None = None,
        sources: ChapterSources | None = None,
        brief: BookBrief | None = None,
    ) -> None:
        if is_planned(page):
            return
        page.status = PageStatus.PLANNING
        self._save(page)
        await stream.book_event(
            "page_planning",
            {"page_id": page.id, "chapter_id": chapter.id, "title": page.title},
            stage=STAGE_PAGE_PLAN,
        )

        book = self.storage.load_book(book_id)
        allowed = _parse_allowed_block_types(
            (book.metadata or {}).get("block_types") if book is not None else None
        )
        planned = await self.architect.plan_blocks_async(
            chapter,
            sources=sources,
            language=language,
            depth=depth,
            allowed=allowed,
            brief=brief,
        )
        page.blocks = planned
        self.storage.refresh_page(page, planned=True)
        if not page.content_type:
            page.content_type = chapter.content_type
        if not page.learning_objectives:
            page.learning_objectives = list(chapter.learning_objectives)
        page.updated_at = time.time()
        self.storage.save_page(page)

        await stream.book_event(
            "page_planned",
            {
                "page_id": page.id,
                "chapter_id": chapter.id,
                "block_types": [b.type.value for b in page.blocks],
            },
            stage=STAGE_PAGE_PLAN,
        )

    # ── Status aggregation ─────────────────────────────────────────────

    @staticmethod
    def _finalize_page_status(page: Page) -> None:
        if not page.blocks:
            page.status = PageStatus.ERROR
            page.error = "No blocks were planned for this page."
            return
        if not is_planned(page):
            # The chapter still has to be written, or was removed on purpose.
            return

        ready = sum(1 for b in page.blocks if b.status == BlockStatus.READY)
        errored = sum(1 for b in page.blocks if b.status == BlockStatus.ERROR)
        if ready == len(page.blocks):
            page.status = PageStatus.READY
            page.error = ""
        elif ready == 0:
            page.status = PageStatus.ERROR
            page.error = f"All {errored} blocks failed to generate."
        else:
            page.status = PageStatus.PARTIAL
            page.error = f"{errored}/{len(page.blocks)} blocks failed."


__all__ = ["BookCompiler", "CompilerOptions", "is_planned", "keep_version"]
