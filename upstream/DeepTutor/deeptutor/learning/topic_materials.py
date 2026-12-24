"""Expose a mastery topic's selected materials to the tutoring turn.

A topic's sources are chosen once, in the create-topic wizard, and were until
now consumed exactly once — to ground the outline generation. Nothing carried
them into tutoring, so the tutor taught a learner's own book from parametric
memory alone while its system prompt claimed to be teaching *from* it.

This module closes that gap by expressing topic materials as an *Attached
Sources* manifest plus a ``{source_id: full_text}`` index — the same shape
chat uses. Unlike chat, that index is never fed into
``context.metadata["source_index"]``: that key wakes
:class:`~deeptutor.capabilities.explore_context.ExploreContextCapability`'s
forced pre-pass, which reads everything relevant *before* the model's first
token. Tutoring wants the opposite posture — the tutor decides for itself,
knowledge point by knowledge point, whether a material is worth reading this
turn. The manifest (announced every turn) and the index (read on demand
through ``read_source``, mounted directly by
:class:`~deeptutor.capabilities.mastery.loop.MasteryLoopCapability`) are wired
up in :mod:`deeptutor.services.session.turn_runtime`.

Granularity is per **chapter**, not per book: a whole book cannot be read into
one tool result, and a chapter is the unit a tutor actually needs for one
knowledge point. Notebooks stay whole — they are already record-sized.

Knowledge bases are listed but carry no ``source_id``: they are searched with
``rag``, not read. Listing them anyway is the point — the tutor must be able to
tell what it has from what it merely knows the name of. DeepSteam: the documents
in them are read like files, each with a row of its own (ADR 0099).
"""

from __future__ import annotations

import ast
import asyncio
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
import logging
import re
from typing import Any, Iterable

from deeptutor.learning.whole_documents import NOTE_SECONDS, TURN_SECONDS

logger = logging.getLogger(__name__)

# One written chapter of a DeepTutor book. In English a long one has 75,000.
MAX_CHAPTER_CHARS = 120_000
# A file of which only parts have been read, or that comes after the library.
MAX_BOOK_CHARS = 240_000
# Everything that is not a file, together: books, notebooks, conversations. It is
# searched and read in passages (the manifest itself lists identities, never full
# text), so this bounds the index and not a prompt.
MAX_TOTAL_CHARS = 2_000_000
# The fourth textbook of a course is still a textbook: it gets a small part, not
# the message that it cannot be read.
MIN_FILE_CHARS = 16_000
# Textbooks read to their end behind an earlier turn. They are only searched;
# past this, the next ones come in parts again, and share a smaller room.
MAX_LIBRARY_TOTAL_CHARS = 12_000_000
MAX_PARTS_TOTAL_CHARS = 480_000
# A book with hundreds of chapters would otherwise bury the manifest.
MAX_CHAPTERS_PER_BOOK = 40
# What a row says about a file whose text is still on its way. A tutor that knows
# it does not call the file unreadable, and looks into it again later.
STILL_BEING_READ = "still being read on this computer"
# Of the documents in a base that have no row of their own.
MAX_OTHER_NAMES = 12
# Per-row hint length. Long enough to choose a chapter, short enough that a
# 40-chapter book stays readable.
MAX_OUTLINE_CHARS = 220
_ROW_RE = re.compile(r"^- id=(\S+)  type=\S+  name=('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")", re.M)


@dataclass(frozen=True)
class TopicMaterial:
    """One row of the topic-materials manifest.

    ``sid`` is empty for materials that are searched rather than read (a
    knowledge base), and for materials that could not be loaded. Only rows with
    a ``sid`` reach ``source_index``.
    """

    sid: str
    kind: str
    name: str
    outline: str = ""
    full_text: str = ""
    available: bool = True
    note: str = ""
    #: The source of the goal that it belongs to.
    source: str = ""
    #: Of a file with pages or slides: how many have been read, and how many it has.
    pages: tuple[int, int] = (0, 0)
    #: Of a file in the folder of the workspace: where it is there.
    path: str = ""

    @property
    def readable(self) -> bool:
        return bool(self.sid and self.full_text.strip())

    @property
    def growing(self) -> bool:
        return self.note.startswith(STILL_BEING_READ)


@dataclass
class TopicMaterials:
    materials: list[TopicMaterial] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: What the learner wants to be able to do, in their own words.
    goal: str = ""

    def is_empty(self) -> bool:
        return not self.materials

    def source_index(self) -> dict[str, str]:
        return {m.sid: m.full_text for m in self.materials if m.readable}


def _clip(text: str, limit: int) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit].rstrip() + "…"


def _format_size(char_count: int) -> str:
    if char_count >= 1024:
        return f"~{round(char_count / 1024)} KB"
    return f"~{char_count} chars"


def _load_book_materials(source_id: str, label: str, budget: int) -> list[TopicMaterial]:
    """One material per chapter, so the tutor can read the part it needs.

    A chapter with no generated pages yet is still listed — as unreadable, with
    the reason — because "this chapter exists but has not been written" is
    something the tutor must be able to say instead of inventing its contents.
    """
    from deeptutor.book.context import build_book_context
    from deeptutor.book.storage import get_book_storage

    storage = get_book_storage()
    book = storage.load_book(source_id)
    spine = storage.load_spine(source_id)
    if book is None or spine is None or not spine.chapters:
        return [
            TopicMaterial(
                sid="",
                kind="book",
                name=label,
                available=False,
                note="book has no generated chapters yet",
            )
        ]

    title = str(getattr(book, "title", "") or label).strip() or label
    materials: list[TopicMaterial] = []
    spent = 0
    chapters = sorted(spine.chapters, key=lambda chapter: chapter.order)
    for index, chapter in enumerate(chapters[:MAX_CHAPTERS_PER_BOOK], start=1):
        chapter_name = f"{title} · {index}. {_clean_name(chapter.title) or chapter.id}"
        outline = _clip(
            chapter.summary or "; ".join(chapter.learning_objectives),
            MAX_OUTLINE_CHARS,
        )
        if not chapter.page_ids:
            materials.append(
                TopicMaterial(
                    sid="",
                    kind="book",
                    name=chapter_name,
                    outline=outline,
                    available=False,
                    note="not written yet",
                )
            )
            continue
        if spent >= budget:
            materials.append(
                TopicMaterial(
                    sid="",
                    kind="book",
                    name=chapter_name,
                    outline=outline,
                    available=False,
                    note="beyond this turn's material budget",
                )
            )
            continue
        result = build_book_context(
            [{"book_id": source_id, "page_ids": list(chapter.page_ids)}],
            storage=storage,
            max_chars=min(MAX_CHAPTER_CHARS, budget - spent),
            page_char_limit=0,
            block_char_limit=0,
        )
        text = result.text.strip()
        if not text:
            materials.append(
                TopicMaterial(
                    sid="",
                    kind="book",
                    name=chapter_name,
                    outline=outline,
                    available=False,
                    note="no readable content",
                )
            )
            continue
        spent += len(text)
        materials.append(
            TopicMaterial(
                sid=f"bk-{source_id}-{chapter.id}",
                kind="book",
                name=chapter_name,
                outline=outline,
                full_text=text,
            )
        )
    if len(chapters) > MAX_CHAPTERS_PER_BOOK:
        materials.append(
            TopicMaterial(
                sid="",
                kind="book",
                name=f"{title} · +{len(chapters) - MAX_CHAPTERS_PER_BOOK} more chapters",
                available=False,
                note="not listed this turn",
            )
        )
    return materials


def _load_notebook_material(source_id: str, label: str, budget: int) -> TopicMaterial:
    """A notebook stays one material: its records are already record-sized."""
    from deeptutor.services.notebook import get_notebook_manager
    from deeptutor.services.notebook.record_text import records_text

    records = get_notebook_manager().get_records_by_references(
        [{"notebook_id": source_id, "record_ids": []}]
    )
    if not records:
        return TopicMaterial(
            sid="",
            kind="notebook",
            name=label,
            available=False,
            note="notebook is empty or unreadable",
        )
    # One long note used to end the notebook here, and a notebook whose first
    # note was long counted as unreadable. Now they share the room.
    named = [
        {**record, "title": _clean_name(str(record.get("title") or "")), "notebook_name": ""}
        for record in records
    ]
    text, _ = records_text(named, limit=budget)
    if not text:
        return TopicMaterial(
            sid="",
            kind="notebook",
            name=label,
            available=False,
            note="records have no readable content",
        )
    outline = _clip(
        "; ".join(
            _clean_name(str(record.get("title") or ""))
            for record in records[:8]
            if record.get("title")
        ),
        MAX_OUTLINE_CHARS,
    )
    return TopicMaterial(
        sid=f"nb-topic-{source_id}",
        kind="notebook",
        name=f"{label} ({len(records)} records)",
        outline=outline,
        full_text=text,
    )


def _run_sync(coro: Any) -> Any:
    """Await *coro* from this synchronous loader.

    ``build_topic_materials`` is documented as storage-bound and is called off
    the event loop, so a private loop here is safe. If some future caller runs
    it *on* a loop, close the coroutine and report nothing rather than
    deadlocking the turn — a missing material degrades the lesson, a wedged
    turn ends it.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    coro.close()
    logger.warning("Topic material loader called on a running event loop; skipping")
    return None


def _session_store() -> Any:
    from deeptutor.services.session import get_sqlite_session_store

    return get_sqlite_session_store()


def _load_chat_material(source_id: str, label: str, budget: int) -> TopicMaterial:
    """One conversation the learner pointed this goal at.

    Reuses chat's own reader, so a transcript attached to a mastery goal reads
    exactly like one attached to a chat turn — including the ``partner:``
    reference form, which resolves through the partner store.
    """
    from deeptutor.services.session.source_inventory import _load_history_session

    loaded = _run_sync(_load_history_session(_session_store(), source_id))
    transcript, title = loaded if loaded else ("", "")
    if not transcript:
        return TopicMaterial(
            sid="",
            kind="chat",
            name=label,
            available=False,
            note="this conversation could not be read",
        )
    text = _clip(transcript, budget)
    return TopicMaterial(
        sid=f"tc-{source_id}",
        kind="chat",
        name=_clean_name(title) or label,
        full_text=text,
        outline=_clip(text, MAX_OUTLINE_CHARS),
    )


def _load_question_bank_material(source_id: str, label: str, budget: int) -> TopicMaterial:
    """One question the learner has already answered.

    Their own attempts are the sharpest evidence of where they actually stand,
    which is why a question bank entry is worth attaching to a goal at all.
    """
    from deeptutor.services.session.source_inventory import _load_question_entry

    try:
        entry_id = int(str(source_id).strip())
    except (TypeError, ValueError):
        return TopicMaterial(
            sid="",
            kind="question_bank",
            name=label,
            available=False,
            note="this question-bank reference is not a valid entry id",
        )
    loaded = _run_sync(_load_question_entry(_session_store(), entry_id))
    block, stem = loaded if loaded else ("", "")
    if not block:
        return TopicMaterial(
            sid="",
            kind="question_bank",
            name=label,
            available=False,
            note="this question-bank entry no longer exists",
        )
    text = _clip(block, min(MAX_CHAPTER_CHARS, budget))
    return TopicMaterial(
        sid=f"tq-{entry_id}",
        kind="question_bank",
        name=_clean_name(stem) or label,
        full_text=text,
        outline=_clip(text, MAX_OUTLINE_CHARS),
    )


def _load_cowriter_material(source_id: str, label: str, budget: int) -> TopicMaterial:
    """One Co-Writer draft, read as the learner's own writing on the subject."""
    from deeptutor.co_writer.storage import get_co_writer_storage

    document = get_co_writer_storage().load_document(source_id)
    if document is None:
        return TopicMaterial(
            sid="",
            kind="cowriter",
            name=label,
            available=False,
            note="this draft no longer exists",
        )
    content = str(getattr(document, "content", "") or "")
    if not content.strip():
        return TopicMaterial(
            sid="",
            kind="cowriter",
            name=_clean_name(str(getattr(document, "title", "") or "")) or label,
            available=False,
            note="this draft is empty",
        )
    text = _clip(content, budget)
    return TopicMaterial(
        sid=f"tw-{source_id}",
        kind="cowriter",
        name=_clean_name(str(getattr(document, "title", "") or "")) or label,
        full_text=text,
        outline=_clip(text, MAX_OUTLINE_CHARS),
    )


def _load_partner_group_material(source_id: str, label: str, budget: int) -> TopicMaterial:
    """One partner-group conversation, addressed as ``{group_id}:{session_key}``."""
    from deeptutor.services.session.source_inventory import _load_partner_group_reference

    group_id, _, session_key = str(source_id).partition(":")
    if not group_id.strip() or not session_key.strip():
        return TopicMaterial(
            sid="",
            kind="partner_group",
            name=label,
            available=False,
            note="this partner-group reference is malformed",
        )
    transcript, title = _load_partner_group_reference(
        {"group_id": group_id.strip(), "session_key": session_key.strip()},
        language="en",
    )
    if not transcript:
        return TopicMaterial(
            sid="",
            kind="partner_group",
            name=label,
            available=False,
            note="this partner-group conversation could not be read",
        )
    text = _clip(transcript, budget)
    return TopicMaterial(
        sid=f"tg-{group_id.strip()}-{session_key.strip()}",
        kind="partner_group",
        name=_clean_name(title) or label,
        full_text=text,
        outline=_clip(text, MAX_OUTLINE_CHARS),
    )


def _clean_name(value: str) -> str:
    return " ".join(str(value or "").split())


def _kind_of(source: Any) -> str:
    kind = getattr(source, "kind", None)
    return str(getattr(kind, "value", None) or kind or "")


def _read_files(sources: Sequence[Any], waits: Sequence[float]) -> list[Any]:
    """The text of each file, as far as it has been read within its *waits* seconds."""
    from deeptutor.learning.workspace_sources import ground_workspace_source

    async def all_of_them() -> list[Any]:
        return await asyncio.gather(
            *(
                ground_workspace_source(
                    source, max_chars=MAX_BOOK_CHARS, whole=True, library=True, wait=wait
                )
                for source, wait in zip(sources, waits, strict=True)
            )
        )

    return (_run_sync(all_of_them()) if sources else None) or [None] * len(sources)


def file_note(metadata: dict[str, Any]) -> str:
    """What the tutor has to know about a file that is not there as a whole."""
    from deeptutor.learning.whole_documents import STILL_READING

    if metadata.get("read_error") == STILL_READING:
        return f"{STILL_BEING_READ}; it has no text yet"
    if "units_read" in metadata:
        count = (metadata.get("document") or {}).get("unit_count")
        parts = {"pdf": "pages", "pptx": "slides"}.get(str(metadata.get("format")), "parts")
        there = f"the first {metadata['units_read']} of {count} {parts}"
        if metadata.get("stopped"):
            return f"partial excerpt; only {there} could be read so far"
        return f"{STILL_BEING_READ}; {there} are there"
    if metadata.get("partial"):
        return "partial excerpt; some of its content has not been read"
    return ""


def _version(document: Any) -> str:
    """The hash of a file, when it has been read."""
    return str((document.metadata or {}).get("document_sha256") or "") if document else ""


def _is_there(document: Any) -> bool:
    """Whether a file has a text, or gets it while the conversation goes on."""
    if document is None:
        return False
    return document.available or file_note(document.metadata).startswith(STILL_BEING_READ)


def _why_not(metadata: Mapping[str, Any]) -> str:
    return str(metadata.get("read_error") or "document could not be read")


def _place_in_workspace(metadata: Mapping[str, Any]) -> str:
    """Where a file is that other tools can open too; the library and bases keep theirs."""
    if metadata.get("material_id") or metadata.get("kb_name"):
        return ""
    return str(metadata.get("path") or "")


def _pages_read(metadata: dict[str, Any]) -> tuple[int, int]:
    if metadata.get("format") not in {"pdf", "pptx"}:
        return 0, 0
    count = int((metadata.get("document") or {}).get("unit_count") or 0)
    return int(metadata.get("units_read", count)), count


@dataclass
class _Files:
    """The room that the files of a goal share, and which files are there already."""

    library: int
    parts: int
    #: By the hash of their content: the same file may lie in two bases, or be
    #: chosen by itself beside its base.
    versions: set[str] = field(default_factory=set)

    def row(self, grounded: Any, name: str, kind: str) -> TopicMaterial:
        """One file, whole, or in parts when the ones before it have used up the room."""
        from deeptutor.learning.workspace_sources import overview_of_source, readable_id

        if grounded is not None and self.library <= 0:
            room = max(MIN_FILE_CHARS, min(MAX_BOOK_CHARS, self.parts))
            grounded = overview_of_source(grounded, limit=room)
            self.parts -= len(grounded.excerpt)
        metadata = grounded.metadata if grounded is not None else {}
        text = grounded.excerpt if grounded is not None and grounded.available else ""
        self.library -= len(text)
        note = file_note(metadata)
        there = bool(text or note.startswith(STILL_BEING_READ))
        return TopicMaterial(
            sid=readable_id(metadata) if text else "",
            kind=kind,
            name=name,
            full_text=text,
            available=there,
            note=note if there else _why_not(metadata),
            pages=_pages_read(metadata),
            path=_place_in_workspace(metadata),
        )

    def rows_of_base(
        self, kb_name: str, name: str, documents: Sequence[Any], others: Sequence[str]
    ) -> list[TopicMaterial]:
        """A knowledge base for the search, then each document of it that has a text."""
        rows, refused = [], []
        for document in documents:
            version = _version(document)
            if version and version in self.versions:
                continue
            self.versions.add(version)
            row = self.row(document, _clean_name(document.label), "file")
            if row.available:
                rows.append(row)
            else:
                refused.append(f"{row.name} ({row.note.removeprefix('workspace_document_')})")
        others = [*refused, *others]
        note = f"search with rag: kb_name={kb_name!r}"
        if rows:
            note += f". {len(rows)} of its documents have rows of their own"
        if rows and others:
            note += f". Only this search reaches {', '.join(others[:MAX_OTHER_NAMES])}"
            if len(others) > MAX_OTHER_NAMES:
                note += f" and {len(others) - MAX_OTHER_NAMES} more"
        return [TopicMaterial(sid="", kind="knowledge_base", name=name, note=note), *rows]

    def row_from_base(self, kb_name: str, name: str, documents: Sequence[Any]) -> TopicMaterial:
        """One document that the learner picked out of a knowledge base.

        When it cannot be opened, its text may still be in the index of the base.
        Saying which base and which document is the point: before this row
        existed, hand-picking a file produced a material the tutor was told it
        could never read.
        """
        row = self.row(documents[0], name, "file") if documents else None
        if row is not None and row.readable:
            return row
        where = f"kb_name={kb_name!r}" if kb_name else "the attached knowledge base"
        note = f"search with rag ({where}); this goal uses only this document"
        if row is not None and row.growing:
            return replace(row, note=f"{row.note}. Until then {note}")
        return TopicMaterial(sid="", kind="file", name=name, note=note)


def build_topic_materials(
    sources: Iterable[Any],
    *,
    wait: float = TURN_SECONDS,
    goal: str = "",
    taught: Collection[str] = (),
) -> TopicMaterials:
    """Resolve a topic's persisted sources into readable / searchable rows.

    Synchronous storage I/O — call it off the event loop. One unloadable source
    degrades to an ``unavailable`` row and never takes the turn down with it:
    tutoring that silently loses a material is worse than tutoring that says so.
    A file that takes longer than *wait* seconds to read is there with the part
    that has been read, and with a note that says so.

    *goal* and the names in *taught* say which documents of a large knowledge
    base are read (:func:`~deeptutor.learning.knowledge_documents.files_of`).
    """
    from deeptutor.learning.knowledge_documents import files_of

    result = TopicMaterials()
    # The files have a room of their own: three textbooks left nothing for the
    # notebook beside them.
    budget = MAX_TOTAL_CHARS
    sources = sorted(sources, key=lambda item: getattr(item, "position", 0))
    # Validated against the topic's trusted current workspace before the legacy
    # cross-source origin switch below can change that context.
    found = files_of(sources, goal=goal, taught=taught)
    waits = [
        # A base has a search until its documents have been read.
        min(wait, NOTE_SECONDS) if _kind_of(source) == "knowledge_base" else wait
        for source, files_there in zip(sources, found, strict=True)
        for _ in files_there.documents
    ]
    texts = iter(_read_files([row for there in found for row in there.documents], waits))
    grounded = [[next(texts) for _ in files_there.documents] for files_there in found]
    files = _Files(MAX_LIBRARY_TOTAL_CHARS, MAX_PARTS_TOTAL_CHARS)
    for source, documents in zip(sources, grounded, strict=True):
        if _kind_of(source) != "knowledge_base":
            files.versions.update(filter(None, map(_version, documents)))

    def add(material: TopicMaterial) -> None:
        result.materials.append(replace(material, source=str(getattr(source, "id", "") or "")))

    for source, files_there, documents in zip(sources, found, grounded, strict=True):
        kind = _kind_of(source)
        label = _clean_name(str(getattr(source, "label", "") or "")) or "Untitled"
        source_id = str(getattr(source, "source_id", "") or "").strip()
        available = bool(getattr(source, "available", True))
        # The goal is already the topic's stated objective; repeating it as a
        # readable material would only invite the tutor to "read" it.
        if kind == "goal":
            continue
        if kind == "workspace_file":
            add(files.row(documents[0], label, kind))
            if not result.materials[-1].available:
                result.warnings.append(f"{kind}:{source_id} ({result.materials[-1].note})")
            continue
        # The files of a base are there also when its index was not.
        if not source_id or not (available or any(map(_is_there, documents))):
            add(
                TopicMaterial(
                    sid="",
                    kind=kind or "unknown",
                    name=label,
                    available=False,
                    note="marked unavailable when the topic was created",
                )
            )
            continue
        if kind == "knowledge_base":
            for row in files.rows_of_base(source_id, label, documents, files_there.others):
                add(row)
            continue
        if kind == "file":
            kb_name = str((getattr(source, "metadata", None) or {}).get("kb_name") or "").strip()
            add(files.row_from_base(kb_name, label, documents))
            continue
        if budget <= 0:
            add(
                TopicMaterial(
                    sid="",
                    kind=kind,
                    name=label,
                    available=False,
                    note="beyond this turn's material budget",
                )
            )
            continue
        try:
            from contextlib import nullcontext

            from deeptutor.services.workspace.context import workspace_context

            metadata = getattr(source, "metadata", None) or {}
            origin = metadata.get("content_workspace_id")
            # Explicit origin is account-validated by workspace_context. Legacy
            # sources without one continue to resolve in the topic's store.
            with workspace_context(origin) if origin is not None else nullcontext():
                if kind == "book":
                    loaded = _load_book_materials(source_id, label, budget)
                elif kind == "notebook":
                    loaded = [_load_notebook_material(source_id, label, budget)]
                elif kind == "chat":
                    loaded = [_load_chat_material(source_id, label, budget)]
                elif kind == "question_bank":
                    loaded = [_load_question_bank_material(source_id, label, budget)]
                elif kind == "cowriter":
                    loaded = [_load_cowriter_material(source_id, label, budget)]
                elif kind == "partner_group":
                    loaded = [_load_partner_group_material(source_id, label, budget)]
                else:
                    loaded = [
                        TopicMaterial(
                            sid="",
                            kind=kind or "unknown",
                            name=label,
                            available=False,
                            note="this material type cannot be read during tutoring",
                        )
                    ]
            if origin is not None:
                import hashlib

                prefix = hashlib.sha256(str(origin).encode()).hexdigest()[:12]
                loaded = [
                    replace(material, sid=f"ws-{prefix}-{material.sid}")
                    if material.sid
                    else material
                    for material in loaded
                ]
        except Exception:
            logger.exception("Failed to load topic material kind=%s id=%s", kind, source_id)
            result.warnings.append(f"{kind}:{source_id}")
            loaded = [
                TopicMaterial(
                    sid="",
                    kind=kind or "unknown",
                    name=label,
                    available=False,
                    note="could not be loaded",
                )
            ]
        for material in loaded:
            budget -= len(material.full_text)
            add(material)
    return result


@dataclass(frozen=True)
class Chosen:
    """What the learner chose for a goal, and what decides about a large base in it."""

    sources: list[Any] = field(default_factory=list)
    name: str = ""
    goal: str = ""
    #: The names of the documents that the outline has pages of.
    taught: frozenset[str] = frozenset()

    def files(self) -> list[Any]:
        """For each source the documents of it that can be opened."""
        from deeptutor.learning.knowledge_documents import files_of

        return files_of(self.sources, goal=self.goal or self.name, taught=self.taught)


def chosen_for(path_id: str, store: Any = None) -> Chosen:
    """The sources of a goal; none when there is no such goal."""
    from deeptutor.learning.storage import LearningStore

    store = store or LearningStore()
    progress = store.load(path_id)
    topic = store.get_topic(path_id, progress=progress) if progress is not None else None
    if topic is None:
        return Chosen()
    points = [point for module in progress.modules for point in module.knowledge_points]
    return Chosen(
        topic.sources,
        name=progress.name,
        goal=topic.metadata.goal,
        taught=frozenset(place.name for point in points for place in point.places),
    )


async def end_unneeded_reading(left: Chosen, store: Any = None) -> None:
    """After materials have *left* a goal, or the goal is deleted. It never fails that."""
    from deeptutor.learning.storage import LearningStore
    from deeptutor.learning.workspace_sources import end_reading

    if not left.sources:
        return
    store = store or LearningStore()
    try:
        others = await asyncio.to_thread(
            lambda: [one for path in store.list_all() for one in chosen_for(path, store).sources]
        )
        await end_reading(
            left.sources, others=others, goal=left.goal or left.name, taught=left.taught
        )
    except Exception:
        logger.warning("A document is read on although no goal needs it", exc_info=True)


def documents_of(path_id: str) -> list[Any]:
    """The documents of a goal that can be opened, those in its knowledge bases too."""
    return [document for files in chosen_for(path_id).files() for document in files.documents]


async def open_document(
    path_id: str, asked: str, texts: Mapping[str, str], *, wait: float = TURN_SECONDS
) -> TopicMaterial | None:
    """The document of a goal that the tutor asks for and that *texts*, those of its turn, lack.

    The state of a lesson names a material by its row in the goal, the list of the turn by the
    version of its text. A file that could not be read while the turn was prepared, or not in
    the time a turn waits for it, has no id in that list at all: it is opened here, when the
    tutor needs it. ``None`` when *asked* names no document of the goal, or more than one, or
    a file that was saved again since the turn began: its old text is still there.
    """
    from deeptutor.learning.corpus_index import material_path
    from deeptutor.learning.workspace_sources import (
        ground_workspace_source,
        readable_id,
        validate_workspace_source,
    )

    documents = await asyncio.to_thread(documents_of, path_id)
    # The row of a knowledge base stands for more than one document.
    found = [row for row in documents if not asked or asked in _names_of(row)]
    if len(found) != 1:
        return None
    [source] = found
    path = validate_workspace_source(source)["path"]
    grounded = await ground_workspace_source(
        source, max_chars=MAX_BOOK_CHARS, whole=True, library=True, wait=wait
    )
    opened = TopicMaterial(
        sid="",
        kind=_kind_of(source),
        name=_clean_name(source.label) or path,
        source=source.id,
        path=_place_in_workspace(source.metadata),
    )
    note = file_note(grounded.metadata)
    if not grounded.available:
        there = _is_there(grounded)
        return replace(opened, available=there, note=note if there else _why_not(grounded.metadata))
    sid = readable_id(validate_workspace_source(grounded))
    if sid in texts:  # As the turn has it: offsets from an earlier call stay true.
        return replace(opened, sid=sid, full_text=texts[sid])
    if path in map(material_path, texts.values()):
        return None
    return replace(opened, sid=sid, full_text=grounded.excerpt, note=note)


def _names_of(document: Any) -> set[str]:
    return {document.id, document.label, document.source_id, document.metadata.get("path")}


def materials_of(path_id: str, *, wait: float = TURN_SECONDS) -> TopicMaterials:
    """The materials of a goal; none when there is no such goal."""
    chosen = chosen_for(path_id)
    if not chosen.sources:
        return TopicMaterials()
    found = build_topic_materials(
        chosen.sources, wait=wait, goal=chosen.goal or chosen.name, taught=chosen.taught
    )
    return replace(found, goal=f"{chosen.name} {chosen.goal}".strip())


def render_topic_manifest(materials: TopicMaterials) -> tuple[str, dict[str, str]]:
    """Render the manifest block and the ``read_source`` index.

    The closing rule is the whole point of the block: an unreadable material
    must be *named* as unreadable, so the tutor answers "I can see the outline
    but not the text" instead of asserting it has read a book it never saw.
    """
    if materials.is_empty():
        return "", {}

    rows: list[str] = []
    for material in materials.materials:
        if material.readable:
            row = (
                f"- id={material.sid}  type={material.kind}  name={material.name!r}"
                f"  size={_format_size(len(material.full_text))}"
            )
            if material.note:
                row += f"  {material.note}"
        elif material.available and material.note:
            row = f"- type={material.kind}  name={material.name!r}  {material.note}"
        else:
            row = (
                f"- type={material.kind}  name={material.name!r}"
                f"  unavailable: {material.note or 'unknown reason'}"
            )
        if not material.readable and material.kind == "workspace_file" and material.source:
            row += f"; read_source({material.source!r}) tries again"
        if material.outline:
            row += f"\n  about: {material.outline!r}"
        rows.append(row)

    waiting = any(material.note.startswith(STILL_BEING_READ) for material in materials.materials)
    header = (
        "[Topic Materials]\n"
        "The materials the learner chose for this mastery topic. They are the "
        "ground truth for this topic — teach from them, not from memory.\n"
        "- Rows with an `id` hold real text: call read_source(id) for the one a "
        "knowledge point actually needs. Do not read them all up front.\n"
        "- Rows marked `search with rag` are knowledge bases: query them with the "
        "rag tool using the kb_name shown.\n"
        "- Rows marked `unavailable` have no text. When you need one that names a "
        "read_source call, make that call once. Never describe or quote what you "
        "have not read. Say plainly that the material is not readable and "
        "offer to teach from what is available."
        + (
            f"\n- Rows marked `{STILL_BEING_READ}` get the rest of their text while the "
            "conversation goes on. They are not unreadable. Teach from what is there, and tell "
            "the learner once that the rest is on its way. Do not describe pages that you have "
            "not seen."
            if waiting
            else ""
        )
    )
    return header + "\n\n" + "\n\n".join(rows), materials.source_index()


def material_names(manifest: str) -> dict[str, str]:
    """What the rows of :func:`render_topic_manifest` call each readable material."""
    names: dict[str, str] = {}
    for sid, name in _ROW_RE.findall(manifest or ""):
        try:
            names[sid] = str(ast.literal_eval(name))
        except (SyntaxError, ValueError):
            continue
    return names


__all__ = [
    "Chosen",
    "TopicMaterial",
    "TopicMaterials",
    "build_topic_materials",
    "chosen_for",
    "documents_of",
    "file_note",
    "material_names",
    "materials_of",
    "render_topic_manifest",
]
