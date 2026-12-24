"""
BookEngine
==========

Top-level orchestrator for the Book Engine. Sits **parallel** to
``ChatOrchestrator`` (i.e. it is **not** a ``TurnCapability``) and is the
single public entry point used by the API router, CLI, and SDK.

Lifecycle
---------

::

    create_book(...)         → BookProposal       (Stage 1, requires user confirm)
    confirm_proposal(...)    → Spine              (Stage 2, requires user confirm)
    confirm_spine(...)       → page shells + queued compilation
    compile_page(book, page) → Page               (Stage 3-4, drives BookCompiler)
    resume_book(...)         → re-queue unfinished pages, keeping what exists
    rebuild_book(...)        → discard every page and regenerate from the spine
    list_books(), load_book(), delete_book()

Compilation queue
-----------------

The ledger of the Harness Host decides when the next chapter is written
(:mod:`.book_work`). Each book gets a ``_BookRuntime``: the worker that waits
for it, and an **in-flight table** keyed by page id. Every path that
can compile a page — the reader opening one, the worker reaching one, a forced
regenerate — goes through :meth:`BookEngine.compile_page`, which consults that
table so concurrent requests for the same page join a single run instead of
racing into duplicate generations.

The worker trips a breaker (``CONSECUTIVE_PAGE_FAILURE_LIMIT``) when pages fail
for provider-level reasons, pausing the book rather than grinding the remaining
chapters into half-generated debris. An empty account or a refused key trips it
at once, because only the reader can end that.

Progress is published to the book's long-lived stream in :mod:`.event_hub`,
never to a request-scoped bus — background compilation must keep streaming
after the call that queued it has returned.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from functools import partial, wraps
import logging
import time
from typing import Any
import uuid
from weakref import WeakValueDictionary

from deeptutor.agents._shared.turn_knowledge import library_name
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.llm.turn_recovery import is_rate_limited
from deeptutor.services.workspace.activity import workspace_writer
from integration.host_transport import ModelWork, work_here

from . import book_work
from . import progress as progress_ops
from .agents.ideation_agent import IdeationAgent
from .agents.page_planner import runnable_block
from .agents.source_explorer import SourceExplorer
from .agents.spine_synthesizer import SpineSynthesizer
from .chapter_map import after_edits
from .compiler import (
    BookCompiler,
    CompilerOptions,
    keep_version,
    passing_failure,
    systemic_failure,
    take_back_failures,
    waits_for_the_model,
)
from .errors import BookPausedError, ModelAway
from .event_hub import close_book_bus, get_book_bus
from .evidence import PICTURE_ONLY, source_text
from .failures import model_failure
from .inputs import IdeationContext, build_book_inputs
from .language import resolve_book_language
from .materials import BookMaterials
from .model_selection import (
    apply_book_model_snapshot,
    book_model_scope,
    normalize_book_selection,
)
from .models import (
    Block,
    BlockStatus,
    BlockType,
    Book,
    BookDepth,
    BookInputs,
    BookProposal,
    BookStatus,
    Chapter,
    ContentType,
    ExplorationReport,
    Page,
    PageLink,
    PageNote,
    PageStatus,
    Progress,
    Spine,
    by_material,
    is_from_base,
)
from .overview_copy import overview_copy
from .source_files import read_again
from .storage import BookStorage, get_book_storage
from .streaming import (
    STAGE_COMPILATION,
    STAGE_CRITIQUE,
    STAGE_EXPLORATION,
    STAGE_IDEATION,
    STAGE_OVERVIEW,
    STAGE_SPINE,
    STAGE_SYNTHESIS,
    BookStream,
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Per-book runtime state (queues, workers)
# ─────────────────────────────────────────────────────────────────────────────


# A page that fails *entirely* for provider-level reasons (quota exhausted,
# credentials revoked, provider down) will be followed by more of the same, so
# the queue trips a breaker instead of grinding the rest of the book into
# half-generated pages. Ungenerated pages are an asset; half-generated ones are
# debris the user has to clean up.
CONSECUTIVE_PAGE_FAILURE_LIMIT = 2

#: How often a chapter waits for a model that is busy or not to be reached,
#: before that counts as a failure. The ledger waits longer every time, and
#: gives a step up after five.
_MOST_WAITS = 4

#: How long the notes on a changed knowledge base hold up a page that is written once more.
_NOTES_SECONDS = 40.0
#: Enough to see which documents a book has not read through.
_MOST_NAMES = 8


# Statuses that mean "this page still has work owed to it". PARTIAL is
# deliberately absent: the compiler already ran every block and some failed for
# good, so re-queueing it on each open would re-spend the same model calls
# forever without changing the outcome. Force-regenerate is the way back in.
_UNFINISHED_PAGE_STATUSES = frozenset(
    {
        PageStatus.PENDING,
        PageStatus.PLANNING,
        PageStatus.GENERATING,
        PageStatus.ERROR,
    }
)


# What a book's manifest says about a pause, until the book goes on.
_PAUSE_KEYS = frozenset({"pause_reason", "pause_kind", "stopped_pages"})
# Which chapters a run writes in a book whose others wait to be opened. It is
# on disk, so a run that goes on after the app was closed knows it as well.
_RUN_KEYS = _PAUSE_KEYS | {"run_pages"}


# Blocks whose content is a single run of prose the reader can correct in
# place. Everything else carries structured payloads — a section's subsections,
# a quiz's questions, a figure's source — where a plain text box would either
# destroy the structure or edit a field nothing renders. Those stay on
# regenerate.
_EDITABLE_BLOCK_TYPES = frozenset({BlockType.TEXT, BlockType.USER_NOTE, BlockType.CALLOUT})


def _body_key(block: Block) -> str:
    """Which payload key holds a block's prose.

    ``TEXT`` blocks are inconsistent by history: the generator writes ``body``
    while the deterministic overview blocks write ``content``. Respect whatever
    the block already uses so an edit lands where the renderer reads.
    """
    if block.type == BlockType.TEXT and "content" in (block.payload or {}):
        return "content"
    return "body"


def _source_quality_summary(
    inputs: BookInputs,
    exploration: ExplorationReport | None,
    *,
    error: str = "",
) -> dict[str, Any]:
    """Compact, persisted source coverage for management views."""

    requested_kbs = list(dict.fromkeys(inputs.knowledge_bases or []))
    covered_kbs = sorted(
        {
            chunk.kb_name
            for chunk in (exploration.chunks if exploration else [])
            if chunk.kb_name
        }
    )
    missing_kbs = [name for name in requested_kbs if name not in covered_kbs]
    requested_non_kb = {
        "notebook": len(inputs.notebook_refs or []),
        "chat": len(inputs.chat_selections or []),
        "questions": len(inputs.question_entries or []) + len(inputs.question_categories or []),
    }
    for source in inputs.source_refs:
        kind = source.get("kind", "")
        if kind not in {"knowledge_base", "file", "goal"} and not is_from_base(source):
            requested_non_kb[kind] = requested_non_kb.get(kind, 0) + 1
    coverage = dict(exploration.coverage) if exploration else {}
    warnings: list[str] = []
    if error:
        warnings.append(f"Source exploration failed: {error[:240]}")
    if missing_kbs:
        warnings.append("No retrieved evidence from: " + ", ".join(missing_kbs))
    requested_any = bool(requested_kbs or any(requested_non_kb.values()))
    chunk_count = len(exploration.chunks) if exploration else 0
    if requested_any and chunk_count == 0 and not error:
        warnings.append("Selected sources produced no reusable evidence chunks.")
    return {
        "status": "failed" if error else ("warning" if warnings else "ready"),
        "requested_kbs": requested_kbs,
        "covered_kbs": covered_kbs,
        "missing_kbs": missing_kbs,
        "requested_non_kb": requested_non_kb,
        "coverage": coverage,
        "chunk_count": chunk_count,
        "warnings": warnings,
    }


def _source_limits(
    inputs: BookInputs | None,
    exploration: ExplorationReport | None,
    copy: dict[str, Any],
    left_out: Sequence[PageNote] = (),
) -> list[str]:
    """What the reader has to know about the materials behind the book."""
    partly, unread = [], []
    for source in inputs.source_refs if inputs else []:
        if source.get("kind") != "workspace_file" or is_from_base(source):
            continue
        name = f"**{source.get('label') or source.get('source_id')}**"
        metadata = source.get("metadata") or {}
        if not source.get("available"):
            unread.append(name)
        elif metadata.get("partial") and not metadata.get("locator"):
            partly.append(name)
    for name in exploration.unread_knowledge_bases if exploration else []:
        unread.append(f"**{library_name(name)}**")
    beside = [f"**{name}**" for base in (inputs.bases if inputs else []) for name in base.others]
    skimmed = [f"**{name}**" for name in (exploration.skimmed if exploration else [])]
    unused = by_material((row.place for row in left_out), copy["comma"])
    pages = [f"**{name}** {there}" for name, there in unused.items()]
    lines = [
        copy[key].format(names=copy["comma"].join(name.strip() for name in names))
        for key, names in (
            ("sources_partly", partly),
            ("sources_unread", unread),
            ("sources_skimmed", skimmed),
            ("sources_left_out", pages),
        )
        if names
    ]
    if beside:
        names = copy["comma"].join(beside[:_MOST_NAMES]) + "…" * (len(beside) > _MOST_NAMES)
        lines.append(copy["sources_beside"].format(count=len(beside), names=names))
    if exploration and exploration.unseen_pictures:
        lines.append(copy["sources_pictures"].format(count=exploration.unseen_pictures))
    return lines


def _generation_error_category(message: str) -> str:
    text = (message or "").lower()
    if any(token in text for token in ("quota", "insufficient", "credit", "billing")):
        return "quota"
    if any(token in text for token in ("unauthorized", "forbidden", "api key", "credential")):
        return "authentication"
    if is_rate_limited(text=text):
        return "rate_limit"
    # A block type whose generator needs an optional extra that is not
    # installed. Distinct from a provider fault: nothing will fix itself on a
    # retry, and the answer is either to install the extra or to leave that
    # block type out of the book — so it must not land in "unknown", which is
    # what the whole animation family was doing.
    if any(
        token in text
        for token in (
            "requires the optional",
            "pip install",
            "modulenotfounderror",
            "no module named",
            "not installed",
        )
    ):
        return "missing_dependency"
    if any(token in text for token in ("timeout", "timed out", "connection", "provider")):
        return "provider"
    if any(token in text for token in ("parse", "invalid json", "validation")):
        return "content"
    return "unknown"


def _is_authored(chapter: Chapter) -> bool:
    """Whether *chapter* is one of the outline, and not a page that came to the book by itself."""
    deep_dive = (chapter.__pydantic_extra__ or {}).get("deep_dive")
    return not deep_dive and not _is_auto_overview(chapter)


def _is_auto_overview(chapter: Chapter) -> bool:
    """Whether *chapter* is the engine-injected overview.

    Checks both markers: ``content_type`` survives a round trip through the
    typed model, while the ``auto_overview`` extra survives a chapter whose
    content type was changed by hand in the spine editor.
    """
    return (
        chapter.content_type == ContentType.OVERVIEW
        or (chapter.__pydantic_extra__ or {}).get("auto_overview") is True
    )


def _coerce_depth(value: str | BookDepth | None) -> BookDepth:
    """Accept anything the API layer might pass; fall back to STANDARD."""
    if isinstance(value, BookDepth):
        return value
    try:
        return BookDepth(str(value or "").strip().lower())
    except ValueError:
        return BookDepth.STANDARD


@dataclass
class _BookRuntime:
    """In-process per-book **scheduling** state.

    Deliberately owns no event stream: streams live in :mod:`.event_hub` and
    outlive any single request, so background compilation keeps broadcasting
    after the call that queued it has returned.
    """

    #: The latest request to write what is missing. The ledger has the order.
    run: str = ""
    # page_id → the task currently compiling it. The single source of truth for
    # "is this page already being built", shared by the foreground
    # ``compile_page`` path and the background worker so they can never race
    # into compiling the same page twice.
    in_flight: dict[str, asyncio.Task[Page]] = field(default_factory=dict)
    in_flight_started_at: dict[str, float] = field(default_factory=dict)
    #: What the model requests of these pages are for, so that a page can become urgent.
    in_flight_work: dict[str, ModelWork | None] = field(default_factory=dict)
    #: Waits for the ledger while a run is under way.
    worker: asyncio.Task[None] | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: Held while the knowledge bases are looked at again: two pages need that once.
    reading: asyncio.Lock = field(default_factory=asyncio.Lock)
    consecutive_page_failures: int = 0
    #: page_id → how often it has waited for the model in this run.
    waits: dict[str, int] = field(default_factory=dict)


# ─────────────────────────────────────────────────────────────────────────────
# Engine
# ─────────────────────────────────────────────────────────────────────────────


def _in_turn(function):
    """Pausing a book and going on with it, one after another.

    The page shows the pause before all of the work has ended. A reader who
    presses *Continue* at that moment started a run that the rest of the pause
    then stopped.
    """

    @wraps(function)
    async def waiting(self, *args, book_id: str, **kwargs):
        async with self._turns.setdefault(book_id, asyncio.Lock()):
            return await function(self, *args, book_id=book_id, **kwargs)

    return waiting


def _with_book_sources(function):
    from inspect import signature

    @wraps(function)
    async def guarded(self, *args, **kwargs):
        from deeptutor.services.workspace.knowledge import learning_source_access

        bound = signature(function).bind(self, *args, **kwargs).arguments
        book_id = bound.get("book_id")
        if book_id and getattr(self.storage, "is_deleting", lambda _id: False)(book_id):
            raise ValueError("Book is being deleted")
        book = self.storage.load_book(book_id) if book_id else None
        refs = book.knowledge_bases if book else bound.get("knowledge_bases") or []
        with learning_source_access(refs):
            if book_id and book is None:
                return await function(self, *args, **kwargs)
            operations = getattr(self, "_model_operations", {})
            self._model_operations = operations
            book_operations = getattr(self, "_book_operations", {})
            self._book_operations = book_operations
            task = asyncio.current_task()
            registered = bool(book_id and task and task not in book_operations.get(book_id, set()))
            if book_id:
                operations[book_id] = operations.get(book_id, 0) + 1
                if registered:
                    book_operations.setdefault(book_id, set()).add(task)
            try:
                requires_model = not (
                    function.__name__ == "insert_block"
                    and (
                        not bound.get("compile_now", True)
                        or bound.get("block_type") == BlockType.USER_NOTE
                    )
                )
                model_scope = (
                    book_model_scope(book, selection=bound.get("llm_selection"))
                    if requires_model
                    else nullcontext(None)
                )
                with model_scope as model_state:
                    if (
                        model_state is not None
                        and book is not None
                        and not book.metadata.get("generation_model")
                    ):
                        apply_book_model_snapshot(book, model_state)
                        self.storage.save_book(book)
                    result = await function(self, *args, **kwargs)
                    if function.__name__ == "create_book":
                        created, _proposal = result
                        apply_book_model_snapshot(created, model_state)
                        self.storage.save_book(created)
                    return result
            finally:
                if book_id:
                    operations[book_id] -= 1
                    if not operations[book_id]:
                        operations.pop(book_id, None)
                if registered:
                    active = book_operations.get(book_id, set())
                    active.discard(task)
                    if not active:
                        book_operations.pop(book_id, None)

    return guarded


class BookEngine:
    """Process-wide orchestrator for the Book Engine."""

    def __init__(
        self,
        *,
        storage: BookStorage | None = None,
        compiler_options: CompilerOptions | None = None,
    ) -> None:
        self.storage = storage or get_book_storage()
        self.compiler = BookCompiler(
            storage=self.storage,
            options=compiler_options or CompilerOptions(phase=2),
        )
        self._runtimes: dict[str, _BookRuntime] = {}
        self._global_lock = asyncio.Lock()
        self._pausing: set[asyncio.Task[None]] = set()
        #: Pausing a book and going on with it, one after another.
        self._turns: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    # ── Discovery / lifecycle ────────────────────────────────────────────

    def list_books(self) -> list[Book]:
        books: list[Book] = []
        for book_id in self.storage.list_book_ids():
            book = self.storage.load_book(book_id)
            if book is not None:
                books.append(book)
        books.sort(key=lambda b: b.updated_at, reverse=True)
        return books

    def load_book(self, book_id: str) -> Book | None:
        return self.storage.load_book(book_id)

    def _require_generation_allowed(self, book_id: str, book: Book | None = None) -> Book:
        current = book or self.storage.load_book(book_id)
        if current is None:
            raise ValueError(f"Book {book_id} not found")
        if current.status == BookStatus.PAUSED:
            raise BookPausedError(
                "Book generation is paused. Resume it explicitly before generating content."
            )
        return current

    def reading_summary(self, book: Book) -> dict[str, Any]:
        """How far the reader has got, cheap enough to compute for a whole shelf.

        Reads only ``progress.json`` and the page count already on the manifest
        — deliberately no ``list_pages``, which would turn drawing the library
        into one directory scan per book.
        """
        progress = self.storage.load_progress(book.id)
        total = max(0, book.page_count)
        if progress is None:
            return {
                "current_page_id": "",
                "visited_pages": 0,
                "total_pages": total,
                "percent": 0,
            }
        return {
            "current_page_id": progress.current_page_id,
            "visited_pages": len(set(progress.visited_page_ids)),
            "total_pages": total,
            "percent": round(progress_ops.completion_ratio(progress, total) * 100),
        }

    def load_spine(self, book_id: str) -> Spine | None:
        return self.storage.load_spine(book_id)

    def list_pages(self, book_id: str) -> list[Page]:
        return self.storage.list_pages(book_id)

    def load_page(self, book_id: str, page_id: str) -> Page | None:
        return self.storage.load_page(book_id, page_id)

    def load_progress(self, book_id: str) -> Progress:
        progress = self.storage.load_progress(book_id)
        if progress is None:
            progress = Progress(book_id=book_id)
            self.storage.save_progress(progress)
        return progress

    def prepare_model_selection(self, book_id: str, selection: dict[str, Any] | None) -> Book:
        """Validate a future choice without advancing revisions or writing state."""
        book = self.storage.load_book(book_id)
        if book is None:
            raise ValueError("Book not found")
        book = book.model_copy(deep=True)
        runtime = self._runtimes.get(book_id)
        # A book whose chapters are written as they are opened has no run that
        # could be paused. Only a chapter at work holds its model.
        whole_run = book.status == BookStatus.COMPILING and not (book.metadata or {}).get(
            "lazy_compile"
        )
        if (
            getattr(self, "_model_operations", {}).get(book_id)
            or whole_run
            or runtime
            and (
                (runtime.worker and not runtime.worker.done())
                or any(not task.done() for task in runtime.in_flight.values())
            )
        ):
            raise BookPausedError("Pause book generation before changing its model.")
        book.llm_selection = normalize_book_selection(selection)
        book.metadata = {
            key: value
            for key, value in book.metadata.items()
            if key not in {"generation_model", "generation_model_selection"}
        }
        with book_model_scope(book) as state:
            apply_book_model_snapshot(book, state)
        book.updated_at = time.time()
        return book

    def set_model_selection(self, book_id: str, selection: dict[str, Any] | None) -> Book:
        """Change future generation after the current task has settled or paused."""
        book = self.prepare_model_selection(book_id, selection)
        self.storage.save_book(book)
        return book

    def delete_book(self, book_id: str) -> bool:
        self.storage.begin_delete(book_id)
        runtime = self._runtimes.pop(book_id, None)
        if runtime is not None:
            if runtime.worker and not runtime.worker.done():
                runtime.worker.cancel()
            for task in runtime.in_flight.values():
                if not task.done():
                    task.cancel()
        # The book's event stream is the one thing that outlives its requests,
        # so deletion is the only place allowed to close it.
        close_book_bus(book_id)
        return self.storage.delete_book(book_id)

    async def delete_book_and_wait(self, book_id: str) -> bool:
        """Fence all storage writes before stopping producers; retain marker on failure."""
        self.storage.begin_delete(book_id)
        current = asyncio.current_task()
        operations = [task for task in getattr(self, '_book_operations', {}).get(book_id, set())
                      if task is not current and not task.done()]
        for task in operations:
            task.cancel()
        stop_worker = asyncio.create_task(self._halt_for_good(book_id))
        pending = [*operations, stop_worker]
        _, unfinished = await asyncio.wait(pending, timeout=20)
        if unfinished:
            raise RuntimeError('Book generation is stopping; retry deletion shortly')
        # Observe failures from cancellation finalizers, whose stale writes are
        # deliberately rejected. The storage purge is the authoritative outcome.
        await asyncio.gather(*pending, return_exceptions=True)
        close_book_bus(book_id)
        return self.storage.delete_book(book_id)

    def set_page_chat_session(self, *, book_id: str, page_id: str, session_id: str) -> Book | None:
        """Persist the chat session associated with a specific book page."""
        book = self.storage.load_book(book_id)
        page = self.storage.load_page(book_id, page_id)
        clean_session_id = (session_id or "").strip()
        if book is None or page is None or not clean_session_id:
            return None

        metadata = dict(book.metadata or {})
        mapping = metadata.get("page_chat_sessions")
        if not isinstance(mapping, dict):
            mapping = {}
        mapping[str(page_id)] = clean_session_id
        metadata["page_chat_sessions"] = mapping
        book.metadata = metadata
        book.updated_at = time.time()
        self.storage.save_book(book)
        self.storage.append_log(
            book_id,
            f"page chat session mapped ({page_id} → {clean_session_id})",
            op="page_chat",
        )
        return book

    @staticmethod
    def _reset_page_for_force_compile(page: Page) -> None:
        """Reset generated block outputs while preserving anything user-authored.

        Notes and hand-edited prose survive a forced regenerate. A reader who
        corrected a sentence and then hit "regenerate page" should not silently
        lose their correction — the two actions have nothing to do with each
        other from their point of view.
        """
        for block in page.blocks:
            if block.type == BlockType.USER_NOTE:
                continue
            if (block.metadata or {}).get("edited_by_user"):
                continue
            preserved_metadata = {
                key: value
                for key, value in (block.metadata or {}).items()
                if key
                in {"transition_in", "deep_dive_page_id", "deep_dive_pages", "added_by_reader"}
            }
            keep_version(block)
            kept = (block.metadata or {}).get("kept_version")
            if kept:
                preserved_metadata["kept_version"] = kept
            block.status = BlockStatus.PENDING
            block.payload = {}
            block.error = ""
            block.source_anchors = []
            block.metadata = preserved_metadata
            block.updated_at = time.time()
        page.status = PageStatus.PENDING
        page.error = ""
        page.updated_at = time.time()

    # ── Stage 1: Ideation ────────────────────────────────────────────────

    @workspace_writer
    @_with_book_sources
    async def create_book(
        self,
        *,
        user_intent: str,
        source_refs: list[dict[str, Any]] | None = None,
        source_mode: str | None = None,
        chat_session_id: str = "",
        chat_selections: list[dict[str, Any]] | None = None,
        notebook_refs: list[dict[str, Any]] | None = None,
        knowledge_bases: list[str] | None = None,
        question_categories: list[int] | None = None,
        question_entries: list[int] | None = None,
        language: str = "en",
        fallback_language: str = "en",
        depth: str = BookDepth.STANDARD.value,
        llm_selection: dict[str, Any] | None = None,
        stream: StreamBus | None = None,
    ) -> tuple[Book, BookProposal]:
        """Capture inputs, run IdeationAgent, persist DRAFT book + proposal."""
        bus = stream or StreamBus()
        bstream = BookStream(bus)
        language = resolve_book_language(
            user_intent=user_intent,
            requested_language=language,
            fallback_language=fallback_language,
        )

        async with bstream.stage(STAGE_IDEATION):
            await bstream.progress("Capturing inputs…", stage=STAGE_IDEATION)
            book_inputs, ideation_ctx = await build_book_inputs(
                user_intent=user_intent,
                source_refs=source_refs,
                source_mode=source_mode,
                chat_session_id=chat_session_id,
                chat_selections=chat_selections,
                notebook_refs=notebook_refs,
                knowledge_bases=knowledge_bases,
                question_categories=question_categories,
                question_entries=question_entries,
                language=language,
            )

            await bstream.progress(
                "Generating book proposal…",
                stage=STAGE_IDEATION,
            )
            proposal = await self._run_ideation(ideation_ctx, language)

            book = Book(
                title=proposal.title,
                description=proposal.description,
                status=BookStatus.DRAFT,
                proposal=proposal,
                knowledge_bases=book_inputs.knowledge_bases,
                language=language,
                depth=_coerce_depth(depth),
                llm_selection=normalize_book_selection(llm_selection),
                chapter_count=proposal.estimated_chapters,
            )
            # Capture baseline KB fingerprints immediately so subsequent drift
            # checks have something to compare against. Without this the very
            # first health-check run treats every selected KB as "newly added"
            # and surfaces a spurious drift warning.
            try:
                from .kb_health import fingerprint_kbs

                if book.knowledge_bases:
                    book.kb_fingerprints = fingerprint_kbs(book.knowledge_bases)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"baseline fingerprint capture skipped: {exc}")
            self.storage.save_book(book)
            self.storage.save_inputs(book.id, book_inputs)
            self.storage.save_progress(Progress(book_id=book.id))
            self.storage.append_log(
                book.id, f"created (status=draft, title='{book.title}')", op="create"
            )

            self._read_ahead(book.id, book_inputs, language)

            await bstream.book_event(
                "proposal_ready",
                {
                    "book_id": book.id,
                    "title": book.title,
                    "proposal": proposal.model_dump(),
                },
                stage=STAGE_IDEATION,
            )

        return book, proposal

    def _read_ahead(self, book_id: str, inputs: BookInputs, language: str) -> None:
        """Have the materials read while the learner looks at the proposal.

        The outline waits for what is left of it. Deleting the draft ends it.
        """

        async def read() -> None:
            try:
                materials = await asyncio.to_thread(BookMaterials, inputs, language=language)
                await materials.begin()
                await materials.wait()
            except Exception:  # The outline tries it again, and says so when it fails.
                logger.warning("The materials of %s were not read ahead", book_id, exc_info=True)

        reading = asyncio.create_task(read(), name=f"deeptutor-book-reading-{book_id}")
        operations = self._book_operations.setdefault(book_id, set())
        operations.add(reading)
        reading.add_done_callback(operations.discard)

    async def _run_ideation(self, ctx: IdeationContext, language: str) -> BookProposal:
        agent = IdeationAgent(language=language)
        return await agent.process(ideation_context=ctx)

    # ── Stage 2: Spine ───────────────────────────────────────────────────

    @workspace_writer
    @_with_book_sources
    async def confirm_proposal(
        self,
        *,
        book_id: str,
        edited_proposal: BookProposal | None = None,
        stream: StreamBus | None = None,
    ) -> tuple[Book, Spine]:
        """User confirms (and optionally edits) the proposal → run SpineAgent."""
        book = self.storage.load_book(book_id)
        if book is None:
            raise ValueError(f"Book {book_id} not found")

        if edited_proposal is not None:
            book.proposal = edited_proposal
            book.title = edited_proposal.title or book.title
            book.description = edited_proposal.description or book.description
            # Before the model is asked: when it does not answer, what the learner
            # wrote is still there, also after a visit to the settings.
            self.storage.save_book(book)

        bus = stream or get_book_bus(book_id)
        bstream = BookStream(bus)

        proposal = book.proposal or BookProposal(title=book.title)
        inputs = self.storage.load_inputs(book.id) or BookInputs(
            user_intent=book.title or "",
            knowledge_bases=list(book.knowledge_bases),
            language=book.language,
        )

        async with bstream.stage(STAGE_SPINE):
            exploration, materials = await self._explore_sources(book, proposal, inputs, bstream)

            # ── Sub-stage 2: Synthesise spine + concept graph ────────
            synthesizer = SpineSynthesizer(language=book.language)

            async def _on_round(label: str, payload: dict[str, Any]) -> None:
                stage = STAGE_CRITIQUE if label.startswith("critique") else STAGE_SYNTHESIS
                # Don't push the full payload; just enough to drive the timeline.
                summary = {
                    "round": label,
                    "chapter_count": len(payload.get("chapters") or [])
                    if isinstance(payload.get("chapters"), list)
                    else 0,
                    "issue_count": len(payload.get("issues") or [])
                    if isinstance(payload.get("issues"), list)
                    else 0,
                    "verdict": payload.get("verdict") or "",
                }
                await bstream.book_event(
                    "spine_round", {"book_id": book.id, **summary}, stage=stage
                )

            async with bstream.stage(STAGE_SYNTHESIS):
                await bstream.progress("Synthesising spine + concept graph…", stage=STAGE_SYNTHESIS)
                spine = await synthesizer.synthesize(
                    book_id=book.id,
                    proposal=proposal,
                    exploration=exploration,
                    materials=materials,
                    request=inputs.user_intent,
                    on_round=_on_round,
                )

            book.chapter_count = len(spine.chapters)
            book.status = BookStatus.SPINE_READY
            self.storage.save_book(book)
            self.storage.save_spine(spine)
            self.storage.append_log(
                book.id,
                f"spine generated ({len(spine.chapters)} chapters, "
                f"{len(spine.concept_graph.nodes)} concepts)",
                op="spine",
            )

            await bstream.book_event(
                "spine_ready",
                {
                    "book_id": book.id,
                    "chapter_count": len(spine.chapters),
                    "concept_node_count": len(spine.concept_graph.nodes),
                    "concept_edge_count": len(spine.concept_graph.edges),
                    "spine": spine.model_dump(),
                },
                stage=STAGE_SPINE,
            )
        return book, spine

    async def _explore_sources(
        self, book: Book, proposal: BookProposal, inputs: BookInputs, bstream: BookStream
    ) -> tuple[ExplorationReport | None, BookMaterials | None]:
        """Read the sources of *book* once and keep what every chapter uses.

        A failure is kept on the book, where the reader is told that it was
        written without its sources. A book made from materials stops instead.
        """

        async def tell(read: int | None, count: int | None) -> None:
            await bstream.book_event(
                "materials_reading",
                {"book_id": book.id, "pages_read": read, "page_count": count},
                stage=STAGE_EXPLORATION,
            )

        metadata = {
            key: value
            for key, value in (book.metadata or {}).items()
            if key not in ("exploration_failed", "exploration_error")
        }
        try:
            async with bstream.stage(STAGE_EXPLORATION):
                await bstream.progress(
                    "Exploring your sources in parallel…",
                    stage=STAGE_EXPLORATION,
                )
                materials = await asyncio.to_thread(BookMaterials, inputs, language=book.language)
                exploration = await SourceExplorer(language=book.language).explore(
                    book_id=book.id,
                    proposal=proposal,
                    inputs=inputs,
                    materials=materials,
                    stream=bstream.bus,
                    tell=tell,
                )
                if inputs.source_mode == "materials" and not any(
                    chunk.text.strip() for chunk in exploration.chunks
                ):
                    raise ValueError("The selected materials yielded no readable evidence.")
                self.storage.save_exploration(book.id, exploration)
                book.metadata = {
                    **metadata,
                    "source_quality": _source_quality_summary(inputs, exploration),
                }
                await bstream.book_event(
                    "exploration_ready",
                    {
                        "book_id": book.id,
                        "queries": exploration.queries,
                        "coverage": exploration.coverage,
                        "candidate_concepts": exploration.candidate_concepts,
                        "summary": exploration.summary,
                    },
                    stage=STAGE_EXPLORATION,
                )
                return exploration, materials
        except Exception as exc:
            logger.warning(f"SourceExplorer failed for {book.id}: {exc}")
            book.metadata = {
                **metadata,
                "exploration_failed": True,
                "exploration_error": str(exc)[:400],
                "source_quality": _source_quality_summary(inputs, None, error=str(exc)),
            }
            self.storage.save_book(book)
            self.storage.append_log(
                book.id,
                (
                    f"source exploration failed, material-based generation stopped: {exc}"
                    if inputs.source_mode == "materials"
                    else f"source exploration failed, spine built from the proposal alone: {exc}"
                ),
                op="exploration_failed",
            )
            await bstream.book_event(
                "exploration_failed",
                {"book_id": book.id, "reason": str(exc)[:400]},
                stage=STAGE_EXPLORATION,
            )
            if inputs.source_mode == "materials":
                raise ValueError(
                    "Source exploration failed. Retry reading the selected materials before generating the book outline."
                ) from exc
            return None, None

    @_with_book_sources
    async def _explore_sources_again(self, *, book_id: str) -> None:
        """What "rebuild" promises for a book written without its sources."""
        book = self.storage.load_book(book_id)
        inputs = self.storage.load_inputs(book_id)
        if book is None or inputs is None:
            return
        await self._explore_sources(
            book,
            book.proposal or BookProposal(title=book.title),
            inputs,
            BookStream(get_book_bus(book_id)),
        )
        self.storage.save_book(book)

    # ── Stage 2.5: Overview chapter injection ───────────────────────────

    async def _ensure_overview_chapter(
        self,
        spine: Spine,
        book: Book,
        *,
        stream: StreamBus | None,
    ) -> Spine:
        """Ensure exactly one Overview chapter, first in the spine (idempotent).

        Identity, not position, decides whether one already exists. Keying the
        guard on ``chapters[0]`` meant any caller that handed the spine back
        with the overview elsewhere in the list — the spine editor re-appends
        hidden chapters after the user's own — silently got a second one on
        every re-confirm, each with its own page.
        """
        existing = [c for c in spine.chapters if _is_auto_overview(c)]
        if existing:
            keep, *duplicates = existing
            if duplicates:
                logger.warning(
                    f"book {book.id}: dropping {len(duplicates)} duplicate overview chapter(s)"
                )
                dropped = {id(c) for c in duplicates}
                spine.chapters = [c for c in spine.chapters if id(c) not in dropped]
            # Re-seat it at the front and renumber, so a spine that came back
            # out of order still reads correctly.
            spine.chapters = [keep, *[c for c in spine.chapters if c is not keep]]
            for index, chapter in enumerate(spine.chapters):
                chapter.order = index
            return spine

        copy = overview_copy(book.language)
        overview = Chapter(
            title=copy["chapter_title"],
            learning_objectives=list(copy["objectives"]),
            content_type=ContentType.OVERVIEW,
            summary=copy["chapter_summary"],
            order=0,
        )
        # Mark for idempotency on subsequent runs.
        overview.__pydantic_extra__ = overview.__pydantic_extra__ or {}
        overview.__pydantic_extra__["auto_overview"] = True

        spine.chapters = [overview, *spine.chapters]
        for index, chapter in enumerate(spine.chapters):
            chapter.order = index
        return spine

    async def _materialize_overview_page(
        self,
        spine: Spine,
        pages: list[Page],
        book: Book,
        *,
        stream: StreamBus | None,
    ) -> None:
        """Build the Overview page's blocks deterministically."""
        if not spine.chapters:
            return
        overview_chapter = spine.chapters[0]
        if overview_chapter.content_type != ContentType.OVERVIEW:
            return

        overview_page = next((p for p in pages if p.chapter_id == overview_chapter.id), None)
        if overview_page is None or overview_page.status == PageStatus.READY:
            return

        copy = overview_copy(book.language)
        chapter_index = [
            {
                "id": ch.id,
                "title": ch.title,
                "summary": ch.summary,
                "objectives": list(ch.learning_objectives),
                "order": ch.order,
                "content_type": ch.content_type.value,
                "page_id": (ch.page_ids[0] if ch.page_ids else ""),
            }
            for ch in spine.chapters
            if ch.content_type != ContentType.OVERVIEW
        ]

        # 1) Intro text block (pre-rendered, status=READY)
        description = (book.proposal.description if book.proposal else "") or ""
        intro_md = f"# {book.title or copy['untitled_book']}\n\n{description}\n\n" + copy[
            "intro_body"
        ].format(
            concepts=len(spine.concept_graph.nodes),
            chapters=len(chapter_index),
        )
        limits = _source_limits(
            self.storage.load_inputs(book.id),
            self.storage.load_exploration(book.id),
            copy,
            spine.left_out,
        )
        if limits:
            intro_md += "\n\n" + "\n>\n".join(f"> {line}" for line in limits)
        intro_block = Block(
            type=BlockType.TEXT,
            status=BlockStatus.READY,
            title=copy["intro_title"],
            params={"role": "overview_intro"},
            payload={"content": intro_md, "format": "markdown"},
        )

        # 2) Concept graph block — render deterministically
        from .blocks.concept_graph import render_mermaid

        graph_block = Block(
            type=BlockType.CONCEPT_GRAPH,
            status=BlockStatus.READY,
            title=copy["concept_map_title"],
            params={
                "concept_graph": spine.concept_graph.model_dump(),
                "chapter_index": chapter_index,
            },
            payload={
                "render_type": "concept_graph",
                "code": {
                    "language": "mermaid",
                    "content": render_mermaid(spine.concept_graph),
                },
                "graph": spine.concept_graph.model_dump(),
                "index": {
                    "chapters": chapter_index,
                    "node_to_chapter": {
                        n.id: n.chapter_id for n in spine.concept_graph.nodes if n.chapter_id
                    },
                },
            },
            metadata={
                "node_count": len(spine.concept_graph.nodes),
                "edge_count": len(spine.concept_graph.edges),
            },
        )

        # 3) Chapter index callout — also rendered deterministically
        index_lines = []
        for entry in chapter_index:
            line = f"- **{entry['title']}**"
            if entry.get("summary"):
                line += f" — {entry['summary']}"
            index_lines.append(line)
        index_md = copy["chapter_index_heading"] + "\n\n" + "\n".join(index_lines)
        index_block = Block(
            type=BlockType.TEXT,
            status=BlockStatus.READY,
            title=copy["chapter_index_title"],
            params={"role": "chapter_index"},
            payload={"content": index_md, "format": "markdown"},
        )

        # This page is rebuilt from scratch every time the spine changes, which
        # is the one place ``edited_by_user`` protection cannot reach — the
        # blocks are replaced wholesale rather than reset. Carry the reader's
        # own content across: a hand-edited deterministic block wins over its
        # freshly rendered replacement, and notes are appended.
        edited_by_role: dict[str, Block] = {}
        notes: list[Block] = []
        for existing in overview_page.blocks:
            if existing.type == BlockType.USER_NOTE:
                notes.append(existing)
            elif (existing.metadata or {}).get("edited_by_user"):
                role = str((existing.params or {}).get("role") or existing.type.value)
                edited_by_role[role] = existing

        def _keep(block: Block, role: str) -> Block:
            return edited_by_role.get(role, block)

        overview_page.blocks = [
            _keep(intro_block, "overview_intro"),
            _keep(graph_block, BlockType.CONCEPT_GRAPH.value),
            _keep(index_block, "chapter_index"),
            *notes,
        ]
        overview_page.status = PageStatus.READY
        overview_page.content_type = ContentType.OVERVIEW
        self.storage.save_page(overview_page)

        # Publish to the book's own stream. Guarding on ``stream is not None``
        # silently dropped this event once callers stopped passing a bus.
        await BookStream(stream or get_book_bus(book.id)).book_event(
            "overview_ready",
            {
                "book_id": book.id,
                "page_id": overview_page.id,
                "node_count": len(spine.concept_graph.nodes),
                "chapter_count": len(chapter_index),
            },
            stage=STAGE_OVERVIEW,
        )

    # ── Stage 3: confirm spine + create page shells ─────────────────────

    @workspace_writer
    @_with_book_sources
    async def confirm_spine(
        self,
        *,
        book_id: str,
        edited_spine: Spine | None = None,
        stream: StreamBus | None = None,
        auto_compile: bool = True,
    ) -> list[Page]:
        """User confirms (or edits) the spine → create pending page shells.

        BookEngine v2: automatically injects an **Overview** chapter at order 0
        whose page is fully pre-built (deterministic concept-graph render +
        intro text + chapter index). The rest of the chapters are queued for
        normal compilation.
        """
        book = self.storage.load_book(book_id)
        if book is None:
            raise ValueError(f"Book {book_id} not found")

        spine = edited_spine or self.storage.load_spine(book_id)
        if spine is None:
            raise ValueError(f"No spine for book {book_id}")
        if edited_spine is not None:
            spine.book_id = book_id
        # The learner may have removed a chapter, or made one of pages that had none.
        spine.left_out = await asyncio.to_thread(self._left_out, book, spine.chapters)

        written = [chapter for chapter in spine.chapters if _is_authored(chapter)]
        spine.concept_graph = after_edits(spine.concept_graph, written, book.title)
        book.chapter_count = len(written)

        # ── Inject Overview chapter (idempotent) ─────────────────────
        spine = await self._ensure_overview_chapter(spine, book, stream=stream)

        existing = {p.chapter_id: p for p in self.storage.list_pages(book_id)}
        pages: list[Page] = []
        for chapter in spine.chapters:
            page = existing.get(chapter.id)
            if page is None:
                page = Page(
                    book_id=book_id,
                    chapter_id=chapter.id,
                    title=chapter.title,
                    learning_objectives=list(chapter.learning_objectives),
                    content_type=chapter.content_type,
                    order=chapter.order,
                    status=PageStatus.PENDING,
                )
                self.storage.save_page(page)
                chapter.page_ids = [page.id]
            elif (
                page.order != chapter.order
                or page.title != chapter.title
                or page.content_type != chapter.content_type
            ):
                # A re-confirm after editing the spine has to carry the edits
                # onto pages that already exist, or reordering and renaming
                # chapters changes nothing the reader can see: pages are sorted
                # by ``order`` (storage.list_pages) and titled from the page.
                page.order = chapter.order
                page.title = chapter.title
                page.content_type = chapter.content_type
                page.learning_objectives = list(chapter.learning_objectives)
                page.updated_at = time.time()
                self.storage.save_page(page)
            pages.append(page)
        pages.sort(key=lambda p: (p.order, p.created_at))
        # Persist assigned page ids once. Previously the growing spine was
        # rewritten after every new chapter shell.
        self.storage.save_spine(spine)

        # Build the Overview page eagerly (no LLM, no queue).
        await self._materialize_overview_page(spine, pages, book, stream=stream)

        book.page_count = len(pages)
        book.status = BookStatus.COMPILING
        metadata = {
            k: v
            for k, v in (book.metadata or {}).items()
            if k not in _RUN_KEYS
        }
        metadata["lazy_compile"] = not auto_compile
        # When this run started, durably. The reader's clock used to count
        # from the first event *their tab* happened to see, so reloading
        # mid-compile restarted it at zero — a number that measured how long
        # the page had been open and claimed to measure the run.
        metadata["compile_started_at"] = time.time()
        book.metadata = metadata
        self.storage.save_book(book)
        self.storage.append_log(
            book_id,
            f"spine confirmed ({len(pages)} page shells, auto_compile={auto_compile})",
            op="confirm_spine",
        )

        if auto_compile:
            await self._write_unfinished_pages(book_id)
        return pages

    def _left_out(self, book: Book, chapters: list[Chapter]) -> list[PageNote]:
        inputs = self.storage.load_inputs(book.id)
        return BookMaterials(inputs, language=book.language).left_out(chapters) if inputs else []

    async def _halt_compilation(self, book_id: str) -> None:
        """Stop writing this book, here and in the ledger, leaving disk untouched."""
        await book_work.stop(book_id)
        runtime = self._runtimes.get(book_id)
        if runtime is None:
            return
        current = asyncio.current_task()
        cancelled: list[asyncio.Task[Any]] = []
        async with runtime.lock:
            if (
                runtime.worker is not None
                and runtime.worker is not current
                and not runtime.worker.done()
            ):
                runtime.worker.cancel()
                cancelled.append(runtime.worker)
            runtime.worker = None
            for task in runtime.in_flight.values():
                if task is not current and not task.done():
                    task.cancel()
                    cancelled.append(task)
            runtime.in_flight.clear()
            runtime.in_flight_started_at.clear()
            runtime.in_flight_work.clear()
            runtime.consecutive_page_failures = 0
        if cancelled:
            await asyncio.gather(*cancelled, return_exceptions=True)
        async with self._global_lock:
            if self._runtimes.get(book_id) is runtime:
                self._runtimes.pop(book_id, None)

    async def _halt_for_good(self, book_id: str) -> None:
        await self._halt_compilation(book_id)
        await book_work.forget(book_id)

    @_in_turn
    async def pause_book(
        self,
        *,
        book_id: str,
        reason: str = "Paused by user.",
    ) -> list[Page]:
        """Durably pause generation and cancel all work already in flight.

        The manifest is written first, so even a process termination during
        cancellation cannot make the next ``deeptutor start`` auto-resume the
        book. Generated blocks remain intact; only pages stranded in transient
        in-flight states are reset to ``PENDING`` for an explicit resume.
        """
        book = self.storage.load_book(book_id)
        if book is None:
            raise ValueError(f"Book {book_id} not found")
        if self.storage.load_spine(book_id) is None:
            raise ValueError(f"No spine for book {book_id}")

        book.status = BookStatus.PAUSED
        book.metadata = {
            **(book.metadata or {}),
            "pause_reason": reason,
            "pause_kind": "user",
            "stopped_pages": self._stopped_pages(book),
        }
        book.updated_at = time.time()
        self.storage.save_book(book)

        await self._halt_compilation(book_id)

        pages = self.storage.list_pages(book_id)
        for page in pages:
            if page.status in (PageStatus.PLANNING, PageStatus.GENERATING):
                page.status = PageStatus.PENDING
                page.error = ""
                page.updated_at = time.time()
                self.storage.save_page(page)

        self.storage.append_log(book_id, "compilation paused by user", op="paused")
        await BookStream(get_book_bus(book_id)).book_event(
            "compilation_paused",
            {"book_id": book_id, "reason": reason, "manual": True},
            stage=STAGE_COMPILATION,
        )
        return self.storage.list_pages(book_id)

    @_in_turn
    async def resume_book(
        self,
        *,
        book_id: str,
        stream: StreamBus | None = None,
    ) -> list[Page]:
        """Re-queue every page that never finished, keeping what already exists.

        The non-destructive counterpart to :meth:`rebuild_book`. Three things
        need it and previously had only "delete everything and start over":

        - a process restart (per-book runtimes live in memory only),
        - a paused book once the user has topped up their quota, with the parts
          that are missing in the chapter where it ran out,
        - a page stranded in ``PLANNING``/``GENERATING`` by a crash.

        Pages that are already ``READY`` are left exactly as they are, so
        resuming costs only the work that is genuinely missing.

        A paused book whose chapters are written when they are opened goes on
        with the chapters that the pause interrupted, and with no others: going
        on after a pause used to write, and charge for, the whole book.
        """
        book = self.storage.load_book(book_id)
        if book is None:
            raise ValueError(f"Book {book_id} not found")
        if self.storage.load_spine(book_id) is None:
            raise ValueError(f"No spine for book {book_id}")

        # A page left mid-flight by a crash would otherwise be skipped by the
        # queue's "already generating" checks forever.
        pages = self.storage.list_pages(book_id)
        for page in pages:
            if page.status in (PageStatus.PLANNING, PageStatus.GENERATING):
                page.status = PageStatus.PENDING
                page.updated_at = time.time()
                self.storage.save_page(page)

        pending = self.unfinished_pages(book_id)
        if not pending:
            await self._maybe_finalize_book(book_id)
            return pages

        metadata = book.metadata or {}
        on_demand = book.status == BookStatus.PAUSED and bool(metadata.get("lazy_compile"))
        if on_demand:
            stopped = set(metadata.get("stopped_pages") or [])
            pending = [
                page
                for page in pending
                if page.blocks or page.status != PageStatus.PENDING or page.id in stopped
            ]
        book.status = BookStatus.COMPILING
        book.metadata = {
            k: v
            for k, v in metadata.items()
            if k not in _RUN_KEYS
        }
        # Resuming starts a new run: the clock counts this stretch of work,
        # not the wall time since the book was first confirmed.
        book.metadata["compile_started_at"] = time.time()
        book.updated_at = time.time()
        # Asked for while the book rests between two chapters, the rest of the
        # book is written in one go. Persist that choice so a new process can
        # recover this background run.
        book.metadata["lazy_compile"] = on_demand
        if on_demand:
            book.metadata["run_pages"] = [page.id for page in pending]
        self.storage.save_book(book)
        self.storage.append_log(
            book_id, f"resume requested ({len(pending)} unfinished pages)", op="resume"
        )

        if pending:
            await self._write_unfinished_pages(book_id)
        return self.storage.list_pages(book_id)

    async def maybe_resume_on_open(self, book_id: str) -> bool:
        """Restart stalled compilation when the reader opens a book.

        ``PathService`` resolves per current user, so a process-wide sweep at
        startup cannot even enumerate other users' books. Opening a book is the
        natural, correctly-scoped trigger instead: it runs as that user and
        only touches the book they actually care about.

        Deliberately does *not* resume a ``PAUSED`` book — that one stopped for
        a reason the user has to clear first, and silently retrying would burn
        the quota they just ran out of. Returns whether work was queued.
        """
        book = self.storage.load_book(book_id)
        if book is None or book.status != BookStatus.COMPILING:
            return False

        runtime = self._runtimes.get(book_id)
        if runtime is not None:
            # Liveness, not queue depth. A queue with items in it and no worker
            # draining them is exactly the state that needs rescuing — reading
            # ``queued`` as proof of progress left such a book wedged at
            # COMPILING for the life of the process.
            if runtime.in_flight:
                return False
            if runtime.worker is not None and not runtime.worker.done():
                return False
        try:
            if (book.metadata or {}).get("lazy_compile"):
                # The reader asked for chapters to be built as they open them.
                # Resuming would queue the whole book and defeat that choice.
                return await self._go_on_with_opened_pages(book)
            await self.resume_book(book_id=book_id)
        except ValueError:
            return False
        except Exception:  # noqa: BLE001
            logger.warning(f"auto-resume failed for {book_id}", exc_info=True)
            return False
        return True

    async def _go_on_with_opened_pages(self, book: Book) -> bool:
        """Write to their end the chapters in whose middle the app was closed.

        Their pages say that they are being written, so opening them asks for
        nothing, and the reader would wait for ever.
        """
        cut_off = [
            page
            for page in self.storage.list_pages(book.id)
            if page.status in (PageStatus.PLANNING, PageStatus.GENERATING)
        ]
        if not cut_off:
            return False
        for page in cut_off:
            page.status = PageStatus.PENDING
            page.updated_at = time.time()
            self.storage.save_page(page)
        asked_for = [*(book.metadata.get("run_pages") or []), *(page.id for page in cut_off)]
        book.metadata = {**book.metadata, "run_pages": list(dict.fromkeys(asked_for))}
        self.storage.save_book(book)
        await self._write_unfinished_pages(book.id)
        return True

    async def rebuild_book(
        self,
        *,
        book_id: str,
        stream: StreamBus | None = None,
        auto_compile: bool = True,
    ) -> list[Page]:
        """Regenerate all pages while preserving the confirmed proposal/spine."""
        book = self.storage.load_book(book_id)
        spine = self.storage.load_spine(book_id)
        if book is None or spine is None:
            raise ValueError(f"Cannot rebuild book – missing book/spine ({book_id})")

        await self._halt_compilation(book_id)
        if (book.metadata or {}).get("exploration_failed"):
            await self._explore_sources_again(book_id=book_id)
            book = self.storage.load_book(book_id) or book
        else:
            await self._read_bases_again(book_id=book_id)

        for page in self.storage.list_pages(book_id):
            self.storage.delete_page(book_id, page.id)
        for chapter in spine.chapters:
            chapter.page_ids = []
        self.storage.save_spine(spine)
        self.storage.save_progress(Progress(book_id=book_id))

        book.status = BookStatus.SPINE_READY
        book.page_count = 0
        book.updated_at = time.time()
        self.storage.save_book(book)
        self.storage.append_log(
            book_id,
            f"rebuild requested (preserve_spine=true, auto_compile={auto_compile})",
            op="rebuild",
        )

        return await self.confirm_spine(
            book_id=book_id,
            edited_spine=spine,
            stream=stream,
            auto_compile=auto_compile,
        )

    @_with_book_sources
    async def _read_bases_again(self, *, book_id: str) -> None:
        """Have what is new in the knowledge bases for the pages that are written next.

        The book keeps their documents as it has read them. Whoever asks for a
        page once more has often changed one of these.
        """
        runtime = await self._get_or_create_runtime(book_id)
        async with runtime.reading:
            book, spine = self.storage.load_book(book_id), self.storage.load_spine(book_id)
            inputs = await asyncio.to_thread(self.storage.load_inputs, book_id)
            report = await asyncio.to_thread(self.storage.load_exploration, book_id)
            if book is None or spine is None or inputs is None or report is None:
                return
            taught = {place.name for chapter in spine.chapters for place in chapter.places}
            fresh = await read_again(inputs, taught=taught)
            if fresh is None:
                return
            materials = await asyncio.to_thread(BookMaterials, fresh, language=book.language)
            await materials.begin()
            await materials.wait(seconds=_NOTES_SECONDS)
            looked_at = {chunk.chunk_id for chunk in report.chunks}
            pages = [
                chunk
                for chunk in materials.chunks
                if source_text(chunk) != PICTURE_ONLY or chunk.chunk_id in looked_at
            ]
            report.chunks = [*(chunk for chunk in report.chunks if chunk.source == "kb"), *pages]
            report.page_notes, report.skimmed = materials.page_notes, materials.skimmed
            report.whole_bases = fresh.whole_bases
            await asyncio.to_thread(self.storage.save_inputs, book_id, fresh)
            await asyncio.to_thread(self.storage.save_exploration, book_id, report)
            self.storage.append_log(book_id, "read its knowledge bases again", op="sources")

    # ── Stage 3-4: compile a single page (current page) ──────────────────

    async def compile_page(
        self,
        *,
        book_id: str,
        page_id: str,
        stream: StreamBus | None = None,
        force: bool = False,
        can_wait: bool = False,
    ) -> Page:
        """Compile one page, coalescing concurrent requests for the same page.

        Three call sites can ask for the same page at once — the user opening
        it, the background worker reaching it, and a forced regenerate. Without
        coalescing they each run a full plan-and-generate pass, pay for it, and
        then race to persist, so the loser's output is silently discarded.

        A plain request *joins* the run already in flight. A forced one waits
        for that run to finish and then starts a clean pass, so a regenerate
        never interleaves with the generation it is meant to replace.

        ``can_wait``: whoever asks has the rest written later when the model
        does not answer.
        """
        self._require_generation_allowed(book_id)
        runtime = await self._get_or_create_runtime(book_id)

        while True:
            async with runtime.lock:
                running = runtime.in_flight.get(page_id)
                behind = runtime.in_flight_work.get(page_id)
                if behind is not None and work_here() is None:
                    behind.priority = "now"  # The reader has opened what was written in the background.
                if running is None or running.done():
                    task = asyncio.create_task(
                        self._compile_page_now(
                            book_id=book_id,
                            page_id=page_id,
                            stream=stream,
                            force=force,
                            can_wait=can_wait,
                        )
                    )
                    runtime.in_flight[page_id] = task
                    runtime.in_flight_started_at[page_id] = time.time()
                    runtime.in_flight_work[page_id] = work_here()
                    task.add_done_callback(partial(self._release_in_flight, runtime, page_id))
                    break
                if not force:
                    task = running
                    break
                joined = running
            # Outside the lock: let the in-flight pass finish, then loop round
            # and claim the slot for the forced rebuild. ``asyncio.wait`` never
            # re-raises, which is what we want — we only care that it ended.
            await asyncio.wait({joined})

        # Shielded: awaiting a task propagates the awaiter's cancellation *into*
        # that task, so one caller going away — a closed WebSocket, a client
        # that navigated on — would otherwise kill a run that other awaiters and
        # the background worker are relying on. Compilation persists its own
        # output, so it is always right to let it finish; the ways to genuinely
        # stop it (``_halt_compilation``, ``delete_book``) cancel the task
        # directly.
        return await asyncio.shield(task)

    @staticmethod
    def _release_in_flight(runtime: _BookRuntime, page_id: str, task: asyncio.Task[Page]) -> None:
        """Drop *page_id* from the in-flight table once *task* settles.

        Keyed on identity so a task that has already been replaced by a forced
        rebuild cannot evict its successor.
        """
        if runtime.in_flight.get(page_id) is task:
            runtime.in_flight.pop(page_id, None)
            runtime.in_flight_started_at.pop(page_id, None)
            runtime.in_flight_work.pop(page_id, None)

    @workspace_writer
    @_with_book_sources
    async def _compile_page_now(
        self,
        *,
        book_id: str,
        page_id: str,
        stream: StreamBus | None = None,
        force: bool = False,
        can_wait: bool = False,
    ) -> Page:
        """Drive the compiler for one page. Always run via :meth:`compile_page`."""
        book = self.storage.load_book(book_id)
        spine = self.storage.load_spine(book_id)
        page = self.storage.load_page(book_id, page_id)
        if book is None or spine is None or page is None:
            raise ValueError(f"Cannot compile page – missing book/spine/page ({book_id}/{page_id})")
        self._require_generation_allowed(book_id, book)
        if page.status == PageStatus.READY and not force:
            return page

        # Overview pages are built deterministically from the spine (intro,
        # concept graph, chapter index). Never run the generic LLM compiler over
        # their hand-built blocks — that would overwrite the deterministic
        # "How to read this book" intro and chapter index with hallucinated
        # prose. Reaching here means force=True or the page is not yet READY, so
        # rebuild deterministically (this also refreshes a changed spine).
        if page.content_type == ContentType.OVERVIEW:
            page.status = PageStatus.PENDING
            self.storage.save_page(page)
            await self._materialize_overview_page(spine, [page], book, stream=stream)
            page = self.storage.load_page(book_id, page_id) or page
            await self._maybe_finalize_book(book_id)
            return page

        if force:
            self._reset_page_for_force_compile(page)
            self.storage.save_page(page)
            await self._read_bases_again(book_id=book_id)

        chapter = spine.chapter_by_id(page.chapter_id)
        if chapter is None:
            raise ValueError(f"Page {page_id} references unknown chapter {page.chapter_id}")

        bus = stream or get_book_bus(book_id)
        bstream = BookStream(bus)

        try:
            async with bstream.stage(STAGE_COMPILATION):
                page = await self.compiler.compile_page(
                    book_id=book_id,
                    chapter=chapter,
                    page=page,
                    stream=bstream,
                    knowledge_bases=book.knowledge_bases,
                    language=book.language,
                    depth=book.depth.value,
                    can_wait=can_wait,
                )
        except Exception as exc:
            self._mark_page_error(page, exc, prefix="Compilation failed")
            raise

        # Refresh KB fingerprints once we successfully ship a READY page.
        # We capture them lazily so a brand-new book gets its baseline as
        # soon as the very first page is compiled.
        if page.status == PageStatus.READY:
            try:
                from .kb_health import refresh_book_fingerprints

                refreshed = self.storage.load_book(book_id)
                if refreshed is not None and not refreshed.kb_fingerprints:
                    refresh_book_fingerprints(book_id, storage=self.storage)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"fingerprint refresh skipped: {exc}")

        await self._maybe_finalize_book(book_id)
        return page

    # ── Writing in the background ────────────────────────────────────────

    def unfinished_pages(self, book_id: str) -> list[Page]:
        """The chapters that are still to be written, in the order of the book."""
        return [
            page
            for page in self.storage.list_pages(book_id)
            if page.status in _UNFINISHED_PAGE_STATUSES or waits_for_the_model(page)
        ]

    def pages_of_the_run(self, book_id: str) -> list[Page]:
        """The unfinished chapters that are written without being opened."""
        book = self.storage.load_book(book_id)
        metadata = (book.metadata if book else None) or {}
        pages = self.unfinished_pages(book_id)
        if not metadata.get("lazy_compile"):
            return pages
        asked_for = metadata.get("run_pages") or []
        return [page for page in pages if page.id in asked_for]

    def _stopped_pages(self, book: Book) -> list[str]:
        """The chapters that a pause interrupts, also those whose turn has not come."""
        asked_for = set((book.metadata or {}).get("run_pages") or [])
        if runtime := self._runtimes.get(book.id):
            asked_for.update(runtime.in_flight)  # Not yet marked as begun, perhaps.
        return [
            page.id
            for page in self.unfinished_pages(book.id)
            if page.status in (PageStatus.PLANNING, PageStatus.GENERATING) or page.id in asked_for
        ]

    async def _write_unfinished_pages(self, book_id: str) -> None:
        while True:
            runtime = await self._get_or_create_runtime(book_id)
            async with runtime.lock:
                # A worker that has ended retires its runtime under the same two
                # locks in the same order. Then this one would belong to nobody.
                async with self._global_lock:
                    if self._runtimes.get(book_id) is not runtime:
                        continue
                runtime.consecutive_page_failures = 0
                runtime.run = uuid.uuid4().hex
                self._ensure_worker(book_id)
                return

    async def _get_or_create_runtime(self, book_id: str) -> _BookRuntime:
        if getattr(self.storage, 'is_deleting', lambda _id: False)(book_id):
            raise RuntimeError('Book is being deleted')
        async with self._global_lock:
            runtime = self._runtimes.get(book_id)
            if runtime is None:
                runtime = _BookRuntime()
                self._runtimes[book_id] = runtime
            return runtime

    def _mark_page_error(self, page: Page | None, exc: Exception, *, prefix: str) -> None:
        """Flip a page stranded in an in-flight state to ``ERROR``.

        The compiler persists ``page.status = PLANNING`` before the LLM
        planning call and ``GENERATING`` before running block generators;
        when either throws, nothing resets the status, so without this the
        page spins forever and is neither retried on resume nor
        force-regenerable in the UI. Saving is best-effort — this runs
        inside exception handlers (including the background worker loop,
        which must survive), so a failing save must not mask the original
        error or kill the worker.
        """
        if page is None or page.status not in (PageStatus.GENERATING, PageStatus.PLANNING):
            return
        page.status = PageStatus.ERROR
        page.error = f"{prefix}: {exc}"
        try:
            self.storage.refresh_page(page)
            page.updated_at = time.time()
            self.storage.save_page(page)
        except Exception:
            logger.warning(f"Failed to persist ERROR status for page {page.id}", exc_info=True)

    def _ensure_worker(self, book_id: str) -> None:
        runtime = self._runtimes.get(book_id)
        if runtime is None:
            return
        if runtime.worker is not None and not runtime.worker.done():
            return
        from deeptutor.services.workspace.activity import acquire_activity

        activity = acquire_activity()
        try:
            runtime.worker = asyncio.create_task(self._worker_loop(book_id))
        except BaseException:
            activity.close()
            raise
        runtime.worker.add_done_callback(lambda _done: activity.close())

    async def _worker_loop(self, book_id: str) -> None:
        from deeptutor.services.workspace.activity import data_activity

        with data_activity():
            await self._worker_loop_active(book_id)

    async def _worker_loop_active(self, book_id: str) -> None:
        runtime = self._runtimes.get(book_id)
        if runtime is None:
            return

        # A task inherits the context it was created in, and this one is created
        # inside whichever request happened to enqueue first. That request may
        # have installed a scoped LLM config (a per-run model pick); without
        # clearing it, every chapter this worker compiles for the rest of its
        # life would silently use that one request's model. DeepSteam restores
        # the book's durable choice in _compile_page_now's generation scope.
        from deeptutor.services.llm.config import set_scoped_llm_config

        set_scoped_llm_config(None)
        while True:
            run = runtime.run
            book = self.storage.load_book(book_id)
            try:
                await book_work.write(book_id, book.title if book else "", run)
            except book_work.HostAway:
                await self._write_without_the_ledger(book_id)
            except Exception as exc:  # noqa: BLE001
                # Paused, stopped, or refused. What is on disk says how far it is.
                logger.info("Writing %s has ended early: %s", book_id, exc)
            async with runtime.lock:
                if runtime.run != run:
                    continue  # Asked for once more in the meantime.
                runtime.worker = None
                async with self._global_lock:
                    if not runtime.in_flight and self._runtimes.get(book_id) is runtime:
                        self._runtimes.pop(book_id, None)
            from deeptutor.runtime.memory_reclaim import schedule_memory_reclaim

            schedule_memory_reclaim()
            return

    async def _write_without_the_ledger(self, book_id: str) -> None:
        for page in self.pages_of_the_run(book_id):
            try:
                await self.write_in_turn(book_id, page.id)
            except BookPausedError:
                return

    async def write_in_turn(
        self, book_id: str, page_id: str, run: str = "", *, can_wait: bool = False
    ) -> str:
        """Write one chapter whose turn it is, and return how it has ended.

        Raises :class:`BookPausedError` when no other chapter is to follow, and
        with ``can_wait`` :class:`ModelAway` when it is to be called again later.
        """
        runtime = await self._get_or_create_runtime(book_id)
        if run and (runtime.worker is None or runtime.worker.done()):
            # A run from before the app was closed. Now the screens see it, too.
            runtime.run = run
            self._ensure_worker(book_id)
        page = None
        try:
            page = self.storage.load_page(book_id, page_id)
            if page is None:
                return "gone"
            if page.status == PageStatus.READY:
                return page.status.value
            # Go through the coalescing entry point rather than straight to
            # the compiler: if the reader just opened this very page, both
            # requests must land on one run instead of two.
            can_wait = can_wait and runtime.waits.get(page_id, 0) < _MOST_WAITS
            compiled = await self.compile_page(
                book_id=book_id, page_id=page_id, can_wait=can_wait
            )
            if can_wait and (gap := passing_failure(compiled)):
                await self._leave_for_later(runtime, compiled)
                raise ModelAway(str(gap.get("reason") or ""), str(gap["code"]))
            status = compiled.status.value
            tripped = await self._record_page_outcome(runtime, book_id, compiled)
        except BookPausedError:
            if page is not None and page.status in (PageStatus.PLANNING, PageStatus.GENERATING):
                page.status = PageStatus.PENDING
                page.error = ""
                self.storage.refresh_page(page)
                page.updated_at = time.time()
                self.storage.save_page(page)
            raise
        except ModelAway:
            raise
        except Exception as exc:
            failure = model_failure(exc)
            if can_wait and page is not None and failure and failure.retryable:
                await self._leave_for_later(runtime, self.storage.load_page(book_id, page_id) or page)
                raise ModelAway(failure.message, failure.code) from exc
            logger.warning(
                f"Background compilation failed for {book_id}/{page_id}: {exc}",
                exc_info=True,
            )
            # Reset page status so it can be retried on next resume.
            self._mark_page_error(page, exc, prefix="Background compile failed")
            try:
                self.storage.append_log(
                    book_id,
                    f"background compile failed for page {page_id}: {exc}",
                    op="compile_error",
                )
            except Exception:
                logger.warning(f"Failed to append compile-error log for {book_id}", exc_info=True)
            status = PageStatus.ERROR.value
            tripped = await self._record_page_failure(
                runtime,
                book_id,
                str(exc),
                reason=failure.message if failure else "",
                lasting=bool(failure and failure.lasting),
            )
        if tripped:
            raise BookPausedError("The provider does not answer.")
        return status

    async def _leave_for_later(self, runtime: _BookRuntime, page: Page) -> None:
        """The model does not answer just now: *page* is unfinished, not failed."""
        runtime.waits[page.id] = runtime.waits.get(page.id, 0) + 1
        self.storage.refresh_page(page)
        take_back_failures(page)
        page.updated_at = time.time()
        self.storage.save_page(page)
        self.storage.append_log(page.book_id, f"page {page.id} waits for the model", op="wait")
        await BookStream(get_book_bus(page.book_id)).book_event(
            "page_compiled",
            {"page_id": page.id, "chapter_id": page.chapter_id, "status": page.status.value},
            stage=STAGE_COMPILATION,
        )

    # ── Compilation breaker ─────────────────────────────────────────────

    async def _record_page_outcome(self, runtime: _BookRuntime, book_id: str, page: Page) -> bool:
        """Feed a finished background page into the breaker.

        Returns ``True`` when the breaker tripped and the queue was drained.
        """
        failure = systemic_failure(page)
        if not failure:
            # Any page that produced *something* proves the provider is alive.
            runtime.consecutive_page_failures = 0
            return False
        return await self._record_page_failure(
            runtime,
            book_id,
            str(failure["message"]),
            reason=str(failure.get("reason") or ""),
            lasting=bool(failure.get("lasting")),
        )

    async def _record_page_failure(
        self,
        runtime: _BookRuntime,
        book_id: str,
        error: str,
        *,
        reason: str = "",
        lasting: bool = False,
    ) -> bool:
        runtime.consecutive_page_failures += 1
        # An empty account or a refused key needs no second chapter as a proof.
        if not lasting and runtime.consecutive_page_failures < CONSECUTIVE_PAGE_FAILURE_LIMIT:
            return False
        # Pausing ends the step that has found it out. The rest of it still has to happen.
        pausing = asyncio.create_task(
            self._pause_compilation(runtime, book_id=book_id, error=error, reason=reason)
        )
        self._pausing.add(pausing)
        pausing.add_done_callback(self._pausing.discard)
        await asyncio.shield(pausing)
        return True

    @_in_turn
    async def _pause_compilation(
        self, runtime: _BookRuntime, *, book_id: str, error: str, reason: str
    ) -> None:
        """Stop compiling this book and tell the reader why.

        *reason* is a sentence that the page translates; *error* is what the
        provider said, for the log. Whatever is already on disk is kept: pausing
        leaves untouched pages ``PENDING`` so ``resume_book`` can pick them up
        verbatim once the user has fixed their quota or credentials.
        """
        failure_count = runtime.consecutive_page_failures
        book = self.storage.load_book(book_id)
        if book is not None:
            book.status = BookStatus.PAUSED
            book.metadata = {
                **(book.metadata or {}),
                "pause_reason": reason,
                "pause_kind": "provider",
                "stopped_pages": self._stopped_pages(book),
            }
            book.updated_at = time.time()
            self.storage.save_book(book)
        await self._halt_compilation(book_id)
        self.storage.append_log(
            book_id,
            f"compilation paused after {failure_count} consecutive provider failures: {error}",
            op="paused",
        )
        await BookStream(get_book_bus(book_id)).book_event(
            "compilation_paused",
            {"book_id": book_id, "reason": reason},
            stage=STAGE_COMPILATION,
        )

    async def _maybe_finalize_book(self, book_id: str) -> None:
        book = self.storage.load_book(book_id)
        if book is None:
            return
        pages = self.storage.list_pages(book_id)
        if not pages:
            return
        if not any(p.status in _UNFINISHED_PAGE_STATUSES for p in pages):
            # Every page has settled — READY, or PARTIAL with blocks that will
            # not come back. The book is as done as it is going to get.
            if book.status != BookStatus.READY:
                book.status = BookStatus.READY
                book.metadata = {
                    k: v
                    for k, v in (book.metadata or {}).items()
                    if k not in _RUN_KEYS
                }
                self.storage.save_book(book)
                self.storage.append_log(book_id, "all pages ready → status=READY", op="finalize")
                # Without this the reader never learns the book finished:
                # the last page event fires while the book is still COMPILING.
                await BookStream(get_book_bus(book_id)).book_event(
                    "book_ready",
                    {"book_id": book_id, "page_count": len(pages)},
                    stage=STAGE_COMPILATION,
                )

    # ── Block-level controls (Phase 1: regenerate single block) ─────────

    @_with_book_sources
    async def regenerate_block(
        self,
        *,
        book_id: str,
        page_id: str,
        block_id: str,
        params_override: dict[str, Any] | None = None,
        stream: StreamBus | None = None,
    ) -> Block | None:
        """Re-run a single block generator (e.g. user clicked 'regenerate')."""
        book = self.storage.load_book(book_id)
        spine = self.storage.load_spine(book_id)
        page = self.storage.load_page(book_id, page_id)
        if book is None or spine is None or page is None:
            return None
        self._require_generation_allowed(book_id, book)
        chapter = spine.chapter_by_id(page.chapter_id)
        if chapter is None:
            return None
        block = page.block_by_id(block_id)
        if block is None:
            return None
        if params_override:
            block.params = {**block.params, **params_override}
        keep_version(block)
        block.type, block.params = runnable_block(block.type, block.params)

        if self.compiler.registry.get(block.type) is None:
            block.error = f"No generator for {block.type.value}"
            self.storage.save_page(page)
            return block

        await self._read_bases_again(book_id=book_id)
        async with BookStream(stream or get_book_bus(book_id)).stage(STAGE_COMPILATION):
            await self.compiler.write_block(book=book, chapter=chapter, page=page, block=block)
            await self._maybe_finalize_book(book_id)
        return block

    # ── Maintenance / health (Phase 4) ─────────────────────────────────

    def kb_drift_report(self, book_id: str) -> dict[str, Any]:
        """Compute and persist the current KB drift report for *book_id*."""
        from .kb_health import mark_drift_on_book

        report = mark_drift_on_book(book_id, storage=self.storage)
        if report is None:
            return {"book_id": book_id, "has_drift": False, "missing": True}
        return report.to_dict()

    def check_refresh_kb_fingerprints(self, book_id: str, *, force: bool = False) -> bool:
        """Raise ``ValueError`` when ``refresh_kb_fingerprints`` would refuse.

        Read-only preflight: the API layer must reject a "mark as seen"
        *before* claiming the book's canonical revision, or the refused call
        bumps the revision and the client's ``expected_revision`` loses a
        race its own failed attempt created. Returns ``False`` when the book
        does not exist.
        """
        from .kb_health import ensure_can_refresh_fingerprints

        book = ensure_can_refresh_fingerprints(book_id, storage=self.storage, force=force)
        return book is not None

    def refresh_kb_fingerprints(
        self, book_id: str, *, force: bool = False
    ) -> dict[str, Any] | None:
        from .kb_health import refresh_book_fingerprints

        book = refresh_book_fingerprints(book_id, storage=self.storage, force=force)
        if book is None:
            return None
        return {
            "book_id": book.id,
            "kb_fingerprints": book.kb_fingerprints,
            "stale_page_ids": book.stale_page_ids,
        }

    def log_health(self, book_id: str) -> dict[str, Any]:
        from .kb_health import scan_log_health

        return scan_log_health(book_id, storage=self.storage).to_dict()

    def is_worker_live(self, book_id: str) -> bool:
        """Is something in *this process* actually compiling *book_id* right now?

        ``status == COMPILING`` is a stored fact and outlives the process that
        set it: restart the backend mid-compile and the manifest still claims
        the book is being written while no queue, worker or task exists. The
        runtime table is the only honest answer, so callers that want to tell
        "working" from "abandoned" have to ask it rather than the manifest.
        """

        # `getattr`: embedders and focused tests build the engine with
        # ``__new__`` and only wire ``storage``, and a diagnostics read must
        # not be the thing that raises on them.
        runtime = (getattr(self, "_runtimes", None) or {}).get(book_id)
        if runtime is None:
            return False
        worker = runtime.worker
        if worker is not None and not worker.done():
            return True
        return any(not task.done() for task in runtime.in_flight.values())

    def generation_overview(self, book: Book) -> dict[str, Any]:
        """Manifest-only generation state, cheap enough for the library."""

        source_quality = (book.metadata or {}).get("source_quality")
        compiling = book.status == BookStatus.COMPILING
        working = compiling and self.is_worker_live(book.id)
        started_at = float((book.metadata or {}).get("compile_started_at") or 0.0)
        runtime = (getattr(self, "_runtimes", None) or {}).get(book.id)
        if (
            runtime is not None
            and book.status != BookStatus.PAUSED
            and (not compiling or runtime.worker is None or runtime.worker.done())
        ):
            # Without a whole-book worker, the clock belongs to the active chapters.
            chapter_start = min(
                (
                    runtime.in_flight_started_at[page_id]
                    for page_id, task in runtime.in_flight.items()
                    if not task.done() and page_id in runtime.in_flight_started_at
                ),
                default=0.0,
            )
            if chapter_start:
                working = True
                started_at = chapter_start
        # Chapters that are written when they are opened leave the book resting
        # between two of them. Nothing was cut off then.
        on_demand = (
            compiling and not working and bool((book.metadata or {}).get("lazy_compile"))
        )
        return {
            "status": book.status.value,
            "can_resume": book.status
            in {BookStatus.COMPILING, BookStatus.PAUSED, BookStatus.ERROR},
            "pause_reason": str((book.metadata or {}).get("pause_reason") or ""),
            "source_quality": source_quality if isinstance(source_quality, dict) else None,
            # Live now, versus "says compiling but nobody is compiling it".
            "working": working,
            "interrupted": compiling and not working and not on_demand,
            "on_demand": on_demand,
            "started_at": started_at,
        }

    def generation_summary(
        self,
        book_id: str,
        *,
        book: Book | None = None,
        pages: list[Page] | None = None,
    ) -> dict[str, Any]:
        """Actionable generation, retry, source, and failure diagnostics."""

        book = book or self.storage.load_book(book_id)
        if book is None:
            return {"book_id": book_id, "status": "missing"}
        pages = pages if pages is not None else self.storage.list_pages(book_id)
        page_counts = {status.value: 0 for status in PageStatus}
        failed_blocks = 0
        categories: dict[str, int] = {}
        for page in pages:
            page_counts[page.status.value] += 1
            errors = [page.error] if page.error else []
            for block in page.blocks:
                if block.status == BlockStatus.ERROR:
                    failed_blocks += 1
                    if block.error:
                        errors.append(block.error)
            for error in errors:
                category = _generation_error_category(error)
                categories[category] = categories.get(category, 0) + 1

        overview = self.generation_overview(book)
        # Chapters still owed work. Queued is not the same as broken: while a
        # worker is running these are simply the tail of its queue, and
        # counting them as "retryable" is what made a healthy book announce
        # "3 chapters can be retried" the moment it started — a failure
        # warning on zero failures.
        queued = sum(
            page_counts[status.value]
            for status in (PageStatus.PENDING, PageStatus.PLANNING, PageStatus.GENERATING)
        )
        failed = page_counts[PageStatus.ERROR.value]
        # Owed chapters become the reader's problem only when nothing is going
        # to pick them up: paused, errored, or a compile the process lost.
        stalled = 0 if overview["working"] else queued
        retryable = failed + stalled
        return {
            "book_id": book.id,
            **overview,
            "pages": {"total": len(pages), **page_counts},
            "failed_blocks": failed_blocks,
            "retryable_pages": retryable,
            # Kept apart so the UI can say "2 queued" without an alarm and
            # "1 failed" with one.
            "queued_pages": queued,
            "failed_pages": failed,
            "can_resume": bool(retryable) and bool(overview["can_resume"]),
            "failure_categories": categories,
        }

    # ── Block CRUD operations (Phase 3) ────────────────────────────────

    @_with_book_sources
    async def insert_block(
        self,
        *,
        book_id: str,
        page_id: str,
        block_type: BlockType,
        params: dict[str, Any] | None = None,
        position: int | None = None,
        stream: StreamBus | None = None,
        compile_now: bool = True,
    ) -> Block | None:
        """Insert a fresh PENDING block at *position* (default: end)."""
        spine = self.storage.load_spine(book_id)
        page = self.storage.load_page(book_id, page_id)
        book = self.storage.load_book(book_id)
        if spine is None or page is None or book is None:
            return None
        if compile_now and block_type != BlockType.USER_NOTE:
            self._require_generation_allowed(book_id, book)
        chapter = spine.chapter_by_id(page.chapter_id)
        if chapter is None:
            return None

        merged_params: dict[str, Any] = {
            "chapter_title": chapter.title,
            "chapter_summary": chapter.summary,
            "objectives": chapter.learning_objectives,
            **(params or {}),
        }
        block_type, merged_params = runnable_block(block_type, merged_params)
        block = Block(
            type=block_type,
            status=BlockStatus.PENDING,
            params=merged_params,
            metadata={"added_by_reader": True},
        )
        if position is None or position >= len(page.blocks) or position < 0:
            page.blocks.append(block)
        else:
            page.blocks.insert(position, block)
        self.storage.save_page(page)

        if compile_now and block_type != BlockType.USER_NOTE:
            if self.compiler.registry.get(block_type) is not None:
                async with BookStream(stream or get_book_bus(book_id)).stage(STAGE_COMPILATION):
                    await self.compiler.write_block(
                        book=book, chapter=chapter, page=page, block=block
                    )
        elif block_type == BlockType.USER_NOTE:
            block.status = BlockStatus.READY
            block.payload = {
                "format": "markdown",
                "body": str(merged_params.get("body") or ""),
                "author": "user",
            }
            self.storage.save_page(page)
        self.storage.append_log(
            book_id,
            f"inserted {block_type.value} block on page {page_id} (pos={position})",
            op="insert_block",
        )
        return block

    async def update_block(
        self,
        *,
        book_id: str,
        page_id: str,
        block_id: str,
        title: str | None = None,
        body: str | None = None,
    ) -> Block | None:
        """Edit a block's prose in place, marking it as the reader's own.

        Deliberately limited to title and body. The point is to let someone fix
        a wrong sentence or write a margin note without gambling on a whole
        regeneration — not to turn the reader into a block-payload editor.

        The ``edited_by_user`` mark matters: :meth:`_reset_page_for_force_compile`
        honours it, so a later "regenerate this page" cannot quietly delete
        something the reader wrote.
        """
        page = self.storage.load_page(book_id, page_id)
        if page is None:
            return None
        block = page.block_by_id(block_id)
        if block is None or block.type not in _EDITABLE_BLOCK_TYPES:
            return None

        if title is not None:
            block.title = title
        if body is not None:
            block.payload = {
                **block.payload,
                _body_key(block): body,
                "format": "markdown",
            }
        block.status = BlockStatus.READY
        block.error = ""
        block.metadata = {**(block.metadata or {}), "edited_by_user": True}
        block.updated_at = time.time()

        self.compiler._finalize_page_status(page)
        self.storage.save_page(page)
        self.storage.append_log(
            book_id, f"edited {block.type.value} block {block_id}", op="edit_block"
        )
        return block

    async def delete_block(self, *, book_id: str, page_id: str, block_id: str) -> bool:
        page = self.storage.load_page(book_id, page_id)
        if page is None:
            return False
        before = len(page.blocks)
        page.blocks = [b for b in page.blocks if b.id != block_id]
        if len(page.blocks) == before:
            return False
        self.compiler._finalize_page_status(page)
        self.storage.save_page(page)
        self.storage.append_log(
            book_id, f"deleted block {block_id} from page {page_id}", op="delete_block"
        )
        return True

    async def move_block(
        self, *, book_id: str, page_id: str, block_id: str, new_position: int
    ) -> bool:
        page = self.storage.load_page(book_id, page_id)
        if page is None:
            return False
        idx = next((i for i, b in enumerate(page.blocks) if b.id == block_id), -1)
        if idx < 0:
            return False
        new_position = max(0, min(len(page.blocks) - 1, new_position))
        block = page.blocks.pop(idx)
        page.blocks.insert(new_position, block)
        self.storage.save_page(page)
        self.storage.append_log(
            book_id,
            f"moved block {block_id} on page {page_id} → pos {new_position}",
            op="move_block",
        )
        return True

    async def change_block_type(
        self,
        *,
        book_id: str,
        page_id: str,
        block_id: str,
        new_type: BlockType,
        params_override: dict[str, Any] | None = None,
        stream: StreamBus | None = None,
    ) -> Block | None:
        self._require_generation_allowed(book_id)
        spine = self.storage.load_spine(book_id)
        page = self.storage.load_page(book_id, page_id)
        if spine is None or page is None:
            return None
        chapter = spine.chapter_by_id(page.chapter_id)
        if chapter is None:
            return None
        block = page.block_by_id(block_id)
        if block is None:
            return None
        keep_version(block)
        block.type = new_type
        block.status = BlockStatus.PENDING
        block.payload = {}
        block.error = ""
        if params_override:
            block.params = {**block.params, **params_override}
        self.storage.save_page(page)
        # Re-run generator immediately
        return await self.regenerate_block(
            book_id=book_id, page_id=page_id, block_id=block_id, stream=stream
        )

    # ── Deep-dive sub-page (Phase 3) ──────────────────────────────────

    async def create_deep_dive_subpage(
        self,
        *,
        book_id: str,
        parent_page_id: str,
        topic: str,
        block_id: str | None = None,
        content_type: ContentType = ContentType.CONCEPT,
        stream: StreamBus | None = None,
    ) -> Page | None:
        """Spawn a child Page that deepens *topic* and link it from the parent."""
        book = self.storage.load_book(book_id)
        spine = self.storage.load_spine(book_id)
        parent = self.storage.load_page(book_id, parent_page_id)
        if book is None or spine is None or parent is None:
            return None
        self._require_generation_allowed(book_id, book)

        # Add a synthetic chapter so the planner has a target
        copy = overview_copy(book.language)
        owner = spine.chapter_by_id(parent.chapter_id)
        chapter = Chapter(
            title=copy["deep_dive_title"].format(topic=topic),
            learning_objectives=[copy["deep_dive_objective"].format(topic=topic)],
            content_type=content_type,
            summary=copy["deep_dive_summary"].format(parent=parent.title),
            order=len(spine.chapters),
            # Its topic stands on the pages of the chapter that it goes deeper into.
            places=list(owner.places) if owner else [],
        )
        # The compiler needs a chapter to plan against, but this one is not part
        # of the book's structure: the spine editor hides it and a rebuild must
        # not resurrect it as a top-level chapter. Same marker pattern as
        # ``auto_overview``.
        chapter.__pydantic_extra__ = chapter.__pydantic_extra__ or {}
        chapter.__pydantic_extra__["deep_dive"] = True
        spine.chapters.append(chapter)
        self.storage.save_spine(spine)

        sub = Page(
            book_id=book_id,
            chapter_id=chapter.id,
            title=topic,
            learning_objectives=list(chapter.learning_objectives),
            content_type=content_type,
            status=PageStatus.PENDING,
            order=len(self.storage.list_pages(book_id)),
            parent_page_id=parent.id,
        )
        self.storage.save_page(sub)
        chapter.page_ids = [sub.id]
        self.storage.save_spine(spine)

        # Add link from parent → sub
        book.page_count = len(self.storage.list_pages(book_id))
        book.updated_at = time.time()
        self.storage.save_book(book)

        parent.links.append(PageLink(target_page_id=sub.id, relation="deepens", label=topic))
        if block_id:
            block = parent.block_by_id(block_id)
            if block is not None:
                # Keyed by topic: one card offers several, and each can be
                # expanded independently. The old scalar recorded only the
                # first and disabled the others.
                pages_by_topic = dict(block.metadata.get("deep_dive_pages") or {})
                pages_by_topic[topic] = sub.id
                block.metadata = {
                    **block.metadata,
                    "deep_dive_pages": pages_by_topic,
                    # Kept for books written before this change.
                    "deep_dive_page_id": block.metadata.get("deep_dive_page_id") or sub.id,
                }
        self.storage.save_page(parent)

        # Compile the new page now (blocking, so caller gets ready content)
        await self.compile_page(book_id=book_id, page_id=sub.id, stream=stream)
        self.storage.append_log(
            book_id,
            f"deep-dive page {sub.id} spawned from {parent_page_id}: {topic}",
            op="deep_dive",
        )
        return self.storage.load_page(book_id, sub.id)

    # ── Quiz attempts (Phase 3) ────────────────────────────────────────

    def _page_to_chapter(self, book_id: str) -> dict[str, str]:
        return {p.id: p.chapter_id for p in self.storage.list_pages(book_id) if p.chapter_id}

    async def record_quiz_attempt(
        self,
        *,
        book_id: str,
        page_id: str,
        block_id: str,
        question_id: str,
        user_answer: str,
        is_correct: bool | None,
    ) -> Progress:
        progress = progress_ops.record_attempt(
            self.load_progress(book_id),
            page_id=page_id,
            block_id=block_id,
            question_id=question_id,
            user_answer=user_answer,
            is_correct=is_correct,
            page_to_chapter=self._page_to_chapter(book_id),
        )
        self.storage.save_progress(progress)
        return progress

    # ── Reading position / bookmarks ────────────────────────────────────

    def mark_page_visited(self, *, book_id: str, page_id: str) -> Progress:
        """Remember where the reader is, so they can pick the book back up."""
        progress = self.load_progress(book_id)
        if progress_ops.mark_visited(progress, page_id):
            self.storage.save_progress(progress)
        return progress

    def toggle_page_bookmark(self, *, book_id: str, page_id: str) -> Progress:
        progress = self.load_progress(book_id)
        progress_ops.toggle_bookmark(progress, page_id)
        self.storage.save_progress(progress)
        return progress

    async def supplement_for_weakness(
        self,
        *,
        book_id: str,
        page_id: str,
        topic: str,
        block_id: str | None = None,
        stream: StreamBus | None = None,
    ) -> Block | None:
        """Add a pitfall callout + worked explanation + an easier quiz.

        About the questions the reader got wrong, below the quiz they belong to.

        Idempotent per mistake: asking twice returns the existing remediation
        rather than stacking a second copy onto the page. Three generated
        blocks per request is expensive enough that a double-click, a retry, or
        a second reader hitting the same wall must not pay for it twice.
        """
        self._require_generation_allowed(book_id)
        page = self.storage.load_page(book_id, page_id)
        if page is None:
            return None

        clean_topic = (topic or "").strip()
        missed = self._missed_questions(book_id, page, block_id)
        missed_ids = sorted(missed)
        existing = next(
            (
                block
                for block in page.blocks
                if block.params.get("role") == "remediation"
                and str(block.params.get("topic") or "").strip() == clean_topic
                and list(block.params.get("missed_ids") or []) == missed_ids
            ),
            None,
        )
        if existing is not None:
            return existing

        about = {
            "topic": clean_topic,
            "missed_ids": missed_ids,
            "missed_questions": [missed[key] for key in missed_ids],
        }
        # The marker block the idempotency check above looks for is the text.
        additions = (
            (BlockType.CALLOUT, {"variant": "common_pitfall"}),
            (BlockType.TEXT, {"role": "remediation"}),
            (BlockType.QUIZ, {"num_questions": 2, "difficulty": "easy"}),
        )
        explanation: Block | None = None
        before = block_id
        for block_type, params in additions:
            current = self.storage.load_page(book_id, page_id)
            ids = [block.id for block in current.blocks] if current is not None else []
            added = await self.insert_block(
                book_id=book_id,
                page_id=page_id,
                block_type=block_type,
                params={**params, **about},
                position=ids.index(before) + 1 if before in ids else None,
                stream=stream,
            )
            if added is None:
                return explanation
            before = added.id if block_id else None
            if block_type == BlockType.TEXT:
                explanation = added
        return explanation

    def _missed_questions(
        self, book_id: str, page: Page, block_id: str | None = None
    ) -> dict[str, str]:
        """The questions of *page* whose latest answer is wrong, by id."""
        latest = {
            (attempt.block_id, attempt.question_id): attempt.is_correct
            for attempt in self.load_progress(book_id).quiz_attempts
            if attempt.page_id == page.id and block_id in (None, attempt.block_id)
        }
        missed: dict[str, str] = {}
        for block in page.blocks:
            for index, row in enumerate(block.payload.get("questions") or [], 1):
                key = str(row.get("question_id") or f"{block.id}:{index}")
                if latest.get((block.id, key)) is False:
                    answer = str(row.get("correct_answer") or "").strip()
                    text = str(row.get("question") or "").strip()
                    missed[f"{block.id}/{key}"] = f"{text} → {answer}" if answer else text
        return missed


# ─────────────────────────────────────────────────────────────────────────────
# Singleton accessor
# ─────────────────────────────────────────────────────────────────────────────


_engines: dict[str, BookEngine] = {}


def get_book_engine() -> BookEngine:
    from deeptutor.services.path_service import get_path_service

    key = str(get_path_service().workspace_root.resolve())
    if key not in _engines:
        _engines[key] = BookEngine()
    return _engines[key]


__all__ = ["BookEngine", "get_book_engine"]
