"""Configured parser integration for chat PDF attachments."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
import logging
import re
from typing import Any

from deeptutor.learning.whole_documents import Progress
from deeptutor.services.config.runtime_settings import get_chat_attachment_limits
from deeptutor.services.parsing import get_parse_service
from deeptutor.services.session.attachment_reading import (
    READING_NOTE,
    FileText,
    cut_to,
    read_files,
    readable_pdf,
)
from deeptutor.services.storage import AttachmentStore
from deeptutor.utils.extracted_text import own_text, pictures_by_page, with_pictures

logger = logging.getLogger(__name__)

#: The attachment, the phase it is in, a word for the log, and how far it has been read.
OnProgress = Callable[[str, str, str, Progress | None], None]
# The parse cache holds these pictures; nothing in a chat turn can open them.
_PARSER_IMAGE_LINE = re.compile(r"^!\[[^\]]*\]\(images/[^)\s]+\)[ \t]*\n?", re.MULTILINE)


async def parse_chat_pdf_attachments(
    records: Iterable[dict[str, Any]],
    *,
    attachment_store: AttachmentStore,
    session_id: str,
    document_texts: Iterable[str],
    on_progress: OnProgress | None = None,
    request: str = "",
    first_pages_do: bool = True,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse every chat PDF with the active engine and update model context.

    The document reader of this computer reads behind the turn, and a long scan
    is not waited for (see :mod:`~deeptutor.services.session.attachment_reading`).
    *request* and *first_pages_do* say how much of it this turn needs.
    """
    updated = [dict(record) for record in records]
    contexts = list(document_texts)
    pdfs = [record for record in updated if _filename(record).lower().endswith(".pdf")]
    if not pdfs:
        return updated, contexts
    tell = on_progress or (lambda *_: None)
    limits = get_chat_attachment_limits()
    total_chars = sum(
        int(record.get("extracted_chars") or 0) for record in updated if record not in pdfs
    )
    progress: dict[str, Progress] = {}
    last_page = _last_page_in(request)

    def read_on(attachment_id: str, row: Progress) -> None:
        progress[attachment_id] = row
        tell(attachment_id, "parsing", "Reading the document on this computer", row)

    read = await read_files(
        {
            str(record["id"]): file
            for record in pdfs
            if record.get("id") and (file := readable_pdf(session_id, record))
        },
        session_id=session_id,
        last_page=last_page,
        first_pages_do=first_pages_do,
        tell=read_on,
    )

    for record in pdfs:
        filename, attachment_id = _filename(record), str(record.get("id") or "")
        room = limits.max_chars_total - total_chars
        if room <= 0:
            found = FileText(error="total extracted-text quota exceeded")
        elif attachment_id in read:
            found = read[attachment_id]
        else:
            path = attachment_store.resolve_path(
                session_id=session_id, attachment_id=attachment_id, filename=filename
            )
            found = await _parsed(record, path, tell)
        quick_text = str(record.get("extracted_text") or "").strip()
        text = _within(found.text, quick_text, min(limits.max_chars_per_doc, max(room, 0)))
        error, note = found.error, found.note
        for key in ("extraction_error", "parser_error", READING_NOTE):
            record.pop(key, None)
        if note:
            record[READING_NOTE] = note
        if text or note:
            row = progress.get(attachment_id)
            asked_for = bool(last_page and row and row.units_read >= last_page)
            phase = "partial" if note and not asked_for else "completed"
            detail = note or "Document parsing completed"
        elif own_text(quick_text):
            # A configured cloud/local engine can be temporarily unavailable.
            # Preserve usable native text rather than turning a readable PDF
            # into a failed attachment; the parser error remains observable.
            text, record["parser_error"] = quick_text, error
            phase = "fallback"
            detail = f"Configured parser failed; using local PDF text: {error}"
        else:
            record["extraction_error"] = error
            phase = "failed"
            detail = f"Document parsing failed: {error}"
        record["extracted_text"] = text
        record["extracted_chars"] = len(text)
        total_chars += len(text)
        _replace_context(contexts, filename, text, error if phase == "failed" else "", note)
        tell(attachment_id, phase, detail, progress.get(attachment_id))
    return updated, contexts


def _filename(record: dict[str, Any]) -> str:
    return str(record.get("filename") or "")


def _last_page_in(request: str) -> int | None:
    from deeptutor.agents._shared.turn_sources import last_page_in

    return last_page_in(request)


async def _parsed(record: dict[str, Any], path: Any, tell: OnProgress) -> FileText:
    """What the configured engine makes of a PDF that the reading behind the turn cannot open."""
    attachment_id = str(record.get("id") or "")
    tell(attachment_id, "submitting", "Submitting to the configured document parser", None)
    if path is None:
        reason = "stored attachment could not be found for configured parsing"
        return FileText(error=str(record.get("extraction_error") or "") or reason)
    try:
        parsed = await asyncio.to_thread(
            get_parse_service().parse,
            path,
            pictures=False,
            on_output=lambda message: tell(attachment_id, "parsing", message, None),
        )
    except Exception as exc:
        logger.info("Configured parser failed for chat PDF %s: %s", _filename(record), exc)
        return FileText(error=str(exc))
    tell(attachment_id, "retrieving", "Retrieving parsed document result", None)
    text = _PARSER_IMAGE_LINE.sub("", str(parsed.markdown or "")).strip()
    return FileText(text, error="" if text else "configured parser produced no content")


def _within(text: str, quick_text: str, limit: int) -> str:
    """*text* in *limit* characters, with the places of the pictures that came with the message.

    A text without page lines cannot have their marks where they belong. They are
    listed below it then, in room that is kept for them.
    """
    if not text:
        return ""
    text = with_pictures(text, quick_text)
    places = [
        f"\n--- Page {page} ---\n{mark}"
        for page, marks in pictures_by_page(quick_text).items()
        for mark in marks
        if mark not in text
    ]
    note = "\n\n[Embedded image locations in original PDF]"
    listed = ""
    for place in places:
        if len(note) + len(listed) + len(place) > limit:
            break
        listed += place
    return cut_to(text, limit - len(note + listed)) + note + listed if listed else cut_to(text, limit)


def _replace_context(
    contexts: list[str], filename: str, text: str, error: str, note: str = ""
) -> None:
    replacement = f"[File: {filename}]\n" + (f"({note})\n" if note else "") + text
    if error:
        replacement = f"[File: {filename} - could not be read: {error}]"
    # The first reading may have left a note instead of text. Kept beside the
    # parsed text, it told the model that a scan it can read is unreadable.
    earlier = (f"[File: {filename}]", f"[File: {filename} — ", f"[File: {filename} - ")
    for index, context in enumerate(contexts):
        if context.startswith(earlier):
            contexts[index] = replacement
            return
    contexts.append(replacement)
