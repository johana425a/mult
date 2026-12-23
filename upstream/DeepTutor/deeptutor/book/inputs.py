"""
BookInputs Fusion
=================

Merges the four input sources (user intent, chat history, notebook references,
knowledge bases) into a structured ``IdeationContext`` text block consumed by
``IdeationAgent``.

Reuses:
- ``deeptutor.services.session.get_sqlite_session_store`` for chat history
- ``deeptutor.services.notebook.notebook_manager`` for notebook records
- ``deeptutor.agents.notebook.NotebookAnalysisAgent`` for context distillation
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from functools import partial
import logging
import time
from typing import Any

from deeptutor.core.assessment import RESULT_MARKS, result_of
from deeptutor.services.workspace.context import current_workspace_id

from .models import (
    BookInputs,
    ChatMessageSnapshot,
    ChatSelection,
    NotebookRef,
    SelectedText,
)

logger = logging.getLogger(__name__)

#: All selected files of a book together, as for a goal. Of what is longer, the
#: book has evenly spread parts.
_MAX_WORKSPACE_CHARS = 12_000_000
#: One file in the prompt that proposes the book.
_MAX_BRIEF_CHARS = 6_000
#: For callers that did not have the files read before they ask for the book.
_READ_SECONDS = 90.0


def _brief_text(text: str) -> str:
    """One extracted file, cut down to what a proposal needs."""
    if len(text) <= _MAX_BRIEF_CHARS:
        return text
    from deeptutor.learning.document_pieces import overview, text_pieces

    shown = overview(text_pieces(text), limit=_MAX_BRIEF_CHARS)
    return "\n".join(str(piece["text"]).strip() for piece in shown)


# ─────────────────────────────────────────────────────────────────────────────
# Output container
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class IdeationContext:
    """Structured text+metadata bundle consumed by Stage 1 (Ideation)."""

    source_context: str = ""
    user_intent: str = ""
    chat_history_text: str = ""
    notebook_context: str = ""
    question_notebook_text: str = ""
    knowledge_bases: list[str] = field(default_factory=list)
    notebook_record_count: int = 0
    chat_message_count: int = 0
    question_entry_count: int = 0

    def render(self) -> str:
        """Render as a single multi-section prompt block."""
        sections: list[str] = []
        sections.append(f"[User Intent]\n{(self.user_intent or '(empty)').strip()}")

        if self.source_context:
            sections.append("[Selected materials]\n" + self.source_context)

        if self.notebook_context.strip():
            sections.append(f"[Notebook Context]\n{self.notebook_context.strip()}")
        elif self.notebook_record_count == 0:
            sections.append("[Notebook Context]\n(no notebook records selected)")

        if self.question_notebook_text.strip():
            sections.append(f"[Question Notebook]\n{self.question_notebook_text.strip()}")
        elif self.question_entry_count == 0:
            sections.append("[Question Notebook]\n(no quiz entries selected)")

        if self.chat_history_text.strip():
            sections.append(f"[Past Conversations]\n{self.chat_history_text.strip()}")
        elif self.chat_message_count == 0:
            sections.append("[Past Conversations]\n(none)")

        if self.knowledge_bases:
            sections.append(
                "[Knowledge Sources]\n" + "\n".join(f"- {name}" for name in self.knowledge_bases)
            )
        else:
            sections.append("[Knowledge Sources]\n(no knowledge bases attached)")

        return "\n\n".join(sections)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────


def _clip_text(value: str, limit: int) -> str:
    text = (value or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


async def _resolve_chat_selections(
    selections: list[ChatSelection],
    *,
    limit_per_session: int = 60,
) -> list[ChatMessageSnapshot]:
    """Pull messages for one or more sessions, optionally filtered by id."""
    if not selections:
        return []
    try:
        from deeptutor.services.session import get_sqlite_session_store

        store = get_sqlite_session_store()
    except Exception as exc:
        logger.warning(f"Chat session store unavailable: {exc}")
        return []

    snapshots: list[ChatMessageSnapshot] = []
    for sel in selections:
        sid = (sel.session_id or "").strip()
        if not sid:
            continue
        try:
            messages = await store.get_messages(sid)
        except Exception as exc:
            logger.warning(f"Failed to fetch chat history for {sid}: {exc}")
            continue

        wanted_ids = {int(mid) for mid in sel.message_ids if mid is not None}
        candidates: list[dict[str, Any]]
        if wanted_ids:
            candidates = [
                m for m in messages if isinstance(m, dict) and int(m.get("id") or -1) in wanted_ids
            ]
        else:
            candidates = list(messages[-limit_per_session:])

        for msg in candidates:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "").strip()
            if role not in {"user", "assistant", "system"}:
                continue
            content = str(msg.get("content") or "").strip()
            if not content:
                continue
            snapshots.append(
                ChatMessageSnapshot(
                    role=role,
                    content=content,
                    capability=str(msg.get("capability") or ""),
                    created_at=float(msg.get("created_at") or 0.0),
                )
            )

    snapshots.sort(key=lambda m: m.created_at)
    return snapshots


def _format_chat_history(messages: list[ChatMessageSnapshot]) -> str:
    if not messages:
        return ""
    lines = []
    for msg in messages:
        snippet = _clip_text(msg.content, 600)
        prefix = msg.role.capitalize()
        if msg.capability:
            prefix = f"{prefix}/{msg.capability}"
        lines.append(f"- {prefix}: {snippet}")
    return "\n".join(lines)


def _normalize_notebook_refs(raw: list[dict[str, Any]] | None) -> list[NotebookRef]:
    refs: list[NotebookRef] = []
    if not raw:
        return refs
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            refs.append(NotebookRef.model_validate(item))
        except Exception as exc:
            logger.warning(f"Invalid notebook reference {item}: {exc}")
    return refs


async def _resolve_notebook_context(
    user_intent: str,
    notebook_refs: list[NotebookRef],
    *,
    language: str,
) -> tuple[str, int]:
    """Return (context_text, record_count). 0 records → empty context."""
    if not notebook_refs:
        return "", 0
    try:
        from deeptutor.services.notebook import notebook_manager

        records = notebook_manager.get_records_by_references(
            [ref.model_dump() for ref in notebook_refs]
        )
    except Exception as exc:
        logger.warning(f"Failed to resolve notebook records: {exc}")
        return "", 0

    if not records:
        return "", 0

    from deeptutor.agents.notebook import NotebookAnalysisAgent

    agent = NotebookAnalysisAgent(language=language)
    context = await agent.analyze(user_question=user_intent, records=records)
    return context, len(records)


def _format_quiz_entry(item: dict[str, Any]) -> str:
    q = _clip_text(str(item.get("question") or ""), 240)
    ans = _clip_text(str(item.get("correct_answer") or ""), 80)
    user_ans = _clip_text(str(item.get("user_answer") or ""), 80)
    mark = RESULT_MARKS[result_of(item)]
    return f"- [{mark}] Q: {q}\n  A: {ans}\n  User: {user_ans or '(no attempt)'}"


async def _resolve_question_notebook(
    category_ids: list[int] | None,
    entry_ids: list[int] | None,
    *,
    limit_per_category: int = 50,
) -> tuple[str, int]:
    """Pull quiz entries by category and/or by entry id, render a digest."""
    if not category_ids and not entry_ids:
        return "", 0
    try:
        from deeptutor.services.session import get_sqlite_session_store

        store = get_sqlite_session_store()
    except Exception as exc:
        logger.warning(f"Question notebook unavailable: {exc}")
        return "", 0

    blocks: list[str] = []
    seen: set[int] = set()

    for cat_id in category_ids or []:
        try:
            result = await store.list_notebook_entries(
                category_id=int(cat_id), limit=limit_per_category
            )
        except Exception as exc:
            logger.warning(f"list_notebook_entries({cat_id}) failed: {exc}")
            continue
        items = result.get("items") or []
        if not items:
            continue
        lines = [f"## Category {cat_id}"]
        for item in items[:limit_per_category]:
            eid = int(item.get("id") or 0)
            if eid in seen:
                continue
            seen.add(eid)
            lines.append(_format_quiz_entry(item))
        blocks.append("\n".join(lines))

    if entry_ids:
        loose: list[str] = []
        for eid in entry_ids:
            if int(eid) in seen:
                continue
            try:
                item = await store.get_notebook_entry(int(eid))
            except Exception as exc:
                logger.warning(f"get_notebook_entry({eid}) failed: {exc}")
                continue
            if not item:
                continue
            seen.add(int(eid))
            loose.append(_format_quiz_entry(item))
        if loose:
            blocks.append("## Picked entries\n" + "\n".join(loose))

    return "\n\n".join(blocks), len(seen)


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────


def _normalize_chat_selections(
    raw: list[dict[str, Any]] | None,
    legacy_session_id: str = "",
) -> list[ChatSelection]:
    sels: list[ChatSelection] = []
    if raw:
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                sels.append(ChatSelection.model_validate(item))
            except Exception as exc:
                logger.warning(f"Invalid chat selection {item}: {exc}")
    if not sels and legacy_session_id:
        sels.append(ChatSelection(session_id=legacy_session_id, message_ids=[]))
    return sels


async def _read_to_the_end(files: list[Any]) -> None:
    """Have the chosen files read, all of them side by side.

    The page that asks for a book waits for them and shows how far they are. For
    other callers there is a limit, and never a book from the first pages of a
    scanned textbook. What has been read is kept for the next try.
    """
    from deeptutor.learning.workspace_sources import reading_progress

    until = time.monotonic() + _READ_SECONDS
    while files:
        rows = await asyncio.gather(*(reading_progress(source, whole=True) for source in files))
        unread = [
            (source, row)
            for source, row in zip(files, rows, strict=True)
            if row.state == "reading"
        ]
        if not unread:
            return
        if time.monotonic() > until:
            source, row = unread[0]
            count = f" ({row.units_read} of {row.unit_count} pages are done)" if row.unit_count else ""
            raise ValueError(
                f"“{source.label}” is still being read{count}. Create the book again when it is ready."
            )
        await asyncio.sleep(1.0)


def _without_copy(source: Any) -> dict[str, Any]:
    """A source for storage. The text of a file is there with its pages, and not once more."""
    row = source.model_dump(mode="json")
    if row["metadata"].get("units"):
        row["excerpt"] = ""
    return row


async def build_book_inputs(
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
    chat_history_limit: int = 60,
) -> tuple[BookInputs, IdeationContext]:
    """Capture the four-source snapshot and produce the IdeationContext."""

    intent = (user_intent or "").strip()
    refs = _normalize_notebook_refs(notebook_refs)
    kb_list = [kb.strip() for kb in (knowledge_bases or []) if isinstance(kb, str) and kb.strip()]
    cat_ids = [int(c) for c in (question_categories or []) if c is not None]
    entry_ids = [int(e) for e in (question_entries or []) if e is not None]
    sels = _normalize_chat_selections(chat_selections, chat_session_id)

    mode = source_mode or ("materials" if current_workspace_id() else "general")
    if mode not in {"materials", "general"}:
        raise ValueError("Invalid book source mode")
    selected = any((source_refs, sels, refs, kb_list, cat_ids, entry_ids))
    if mode == "materials" and not selected:
        raise ValueError(
            "Select at least one source in this workspace, or explicitly choose general topic creation. No workspace document has been read."
        )

    chat_messages = await _resolve_chat_selections(sels, limit_per_session=chat_history_limit)
    chat_history_text = _format_chat_history(chat_messages)

    notebook_context, record_count = await _resolve_notebook_context(
        intent, refs, language=language
    )
    question_text, question_count = await _resolve_question_notebook(cat_ids, entry_ids)

    source_context = ""
    texts: list[SelectedText] = []
    source_inventory = {}
    captured_source_refs = source_refs or []
    if source_refs:
        from deeptutor.learning.models import TopicSource, TopicSourceKind
        from deeptutor.learning.topic_generation import ground_topic_sources
        from deeptutor.learning.topic_materials import build_topic_materials
        from deeptutor.learning.workspace_sources import (
            MAX_WHOLE_CHARS,
            ground_workspace_source,
            overview_of_source,
        )

        # A reopened draft sends its numbers back, and a material that was chosen
        # beside them would get one of these: they are counted anew.
        sources = [
            TopicSource.model_validate({**row, "id": f"book-source-{i}"})
            for i, row in enumerate(source_refs[:32])
        ]
        # A book is planned from all of a file, and its chapters are written from
        # its pages: the text is kept with their numbers and the version it is of.
        await _read_to_the_end([s for s in sources if s.kind == TopicSourceKind.WORKSPACE_FILE])
        room = _MAX_WORKSPACE_CHARS
        for index, source in enumerate(sources):
            if source.kind != TopicSourceKind.WORKSPACE_FILE:
                continue
            read = partial(ground_workspace_source, source, max_chars=MAX_WHOLE_CHARS, whole=True)
            grounded = await read(library=True)
            if len(grounded.excerpt) > max(room, MAX_WHOLE_CHARS):
                grounded = await read()
            room -= len(grounded.excerpt)
            sources[index] = grounded
        captured_source_refs = [_without_copy(source) for source in sources]
        materials = await asyncio.to_thread(
            build_topic_materials,
            [source for source in sources if source.kind != TopicSourceKind.WORKSPACE_FILE],
        )
        files = await ground_topic_sources(
            name="",
            goal=intent,
            sources=[source for source in sources if source.kind == TopicSourceKind.FILE],
            whole=True,
        )
        brief = [overview_of_source(source, limit=_MAX_BRIEF_CHARS) for source in sources]
        brief_files = [_brief_text(source.excerpt) for source in files]
        usable = (
            any(
                source.available
                for source in sources
                if source.kind == TopicSourceKind.WORKSPACE_FILE
            )
            or any(source.available for source in files)
            or any(material.readable for material in materials.materials)
            or any((chat_history_text, notebook_context, question_text, kb_list))
        )
        if mode == "materials" and not usable:
            raise ValueError(
                "The selected sources could not be read. Select an available source before creating a book from materials."
            )
        texts = [
            SelectedText(id=item.sid, name=item.name, text=item.full_text)
            for item in materials.materials
            if item.readable
        ] + [
            SelectedText(id=source.id, name=source.label, text=source.excerpt)
            for source in files
            if source.available
        ]
        source_context = "\n\n".join(
            f"## {item.name}\n{item.full_text or item.outline or item.note}"
            for item in materials.materials
            if item.kind != "file"
        )[:80_000]
        if files:
            source_context += (
                "\n\n"
                + "\n\n".join(
                    f"## {source.label}\n{text if source.available else 'Selected document is unavailable.'}"
                    for source, text in zip(files, brief_files)
                )[:80_000]
            )
        workspace_context = "\n\n".join(
            f"## {source.label}\n{source.excerpt if source.available else 'Workspace document unavailable: ' + source.metadata.get('read_error', 'not read')}"
            for source in brief
            if source.kind == TopicSourceKind.WORKSPACE_FILE
        )
        if workspace_context:
            source_context += "\n\n" + workspace_context

    if mode == "general" and current_workspace_id() and not selected:
        source_inventory = {
            "workspace_id": current_workspace_id(),
            "document_bodies_read": False,
            "source_mode": "general",
        }
        source_context = "General topic creation was explicitly selected. Workspace documents have not been read; do not present generated content as based on them."

    book_inputs = BookInputs(
        source_refs=captured_source_refs,
        source_mode=mode,
        source_context=source_context,
        texts=texts,
        source_inventory=source_inventory,
        user_intent=intent,
        chat_session_id=chat_session_id,
        chat_selections=sels,
        chat_history=chat_messages,
        notebook_refs=refs,
        knowledge_bases=kb_list,
        question_categories=cat_ids,
        question_entries=entry_ids,
        language=language,
    )
    ideation_ctx = IdeationContext(
        source_context=source_context,
        user_intent=intent,
        chat_history_text=chat_history_text,
        notebook_context=notebook_context,
        question_notebook_text=question_text,
        knowledge_bases=kb_list,
        notebook_record_count=record_count,
        chat_message_count=len(chat_messages),
        question_entry_count=question_count,
    )

    return book_inputs, ideation_ctx


__all__ = ["IdeationContext", "build_book_inputs"]
