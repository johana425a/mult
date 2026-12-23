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
    NO_WORDS,
    READING_NOTE,
    FileText,
    read_files,
    readable_pdf,
)
from deeptutor.services.storage import AttachmentStore
from deeptutor.utils.document_extractor import SCAN_NOTICE, TOGETHER_NOTICE, within_quota
from deeptutor.utils.extracted_text import own_text, pictures_by_page, with_pictures

logger = logging.getLogger(__name__)

#: The attachment, the phase it is in, a word for the log, and how far it has been read.
OnProgress = Callable[[str, str, str, Progress | None], None]
# The parse cache holds these pictures; nothing in a chat turn can open them.
_PARSER_IMAGE_LINE = re.compile(r"^!\[[^\]]*\]\(images/[^)\s]+\)[ \t]*\n?", re.MULTILINE)
_NO_CONTENT = "configured parser produced no content"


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
    # The places in ``contexts`` that hold a parsed text by now.
    parsed: set[int] = set()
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
        room = max(0, limits.max_chars_total - total_chars)
        if attachment_id in read:
            found = read[attachment_id]
        elif not room:
            found = FileText(error="total extracted-text quota exceeded")
        else:
            path = attachment_store.resolve_path(
                session_id=session_id, attachment_id=attachment_id, filename=filename
            )
            found = await _parsed(record, path, tell)
        quick_text = str(record.get("extracted_text") or "").strip()
        quick_notice = str(record.get("reading_notice") or "")
        text, notice = _within(found.text, quick_text, min(limits.max_chars_per_doc, room))
        notice = notice if room else notice and TOGETHER_NOTICE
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
            notice = quick_notice
            phase = "fallback"
            detail = f"Configured parser failed; using local PDF text: {error}"
        else:
            record["extraction_error"] = error
            # Only this reader can recognize a scan, so its reason counts.
            knows_more = quick_notice == SCAN_NOTICE and error not in {_NO_CONTENT, NO_WORDS}
            notice = error if knows_more else quick_notice
            phase = "failed"
        record["reading_notice"] = notice
        record["extracted_text"] = text
        record["extracted_chars"] = len(text)
        total_chars += len(text)
        failure = error if phase == "failed" else ""
        parsed.add(_replace_context(contexts, parsed, filename, text, failure, note))
        if phase != "failed":
            # ``reading_state`` tells the learner, as for every other file.
            tell(attachment_id, phase, detail, progress.get(attachment_id))
    return updated, contexts


def reading_state(record: dict[str, Any], *, reads_on: bool = False) -> tuple[str, str] | None:
    """What the learner is told about a file that was not read, or not to its end.

    Returns the phase and a sentence that the page translates. Without it only
    the model knew, and an answer without the file looked like any other answer.
    A turn that *reads_on* opens the part that its message had no room for.
    """
    if record.get("extraction_error"):
        return "failed", str(record.get("reading_notice") or record["extraction_error"])
    if record.get("reading_notice") and not reads_on:
        # Of a file that had no room beside the others, nothing was read.
        some = own_text(str(record.get("extracted_text") or ""))
        return "partial" if some else "failed", str(record["reading_notice"])
    return None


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
    return FileText(text, error="" if text else _NO_CONTENT)


def _within(text: str, quick_text: str, limit: int) -> tuple[str, str]:
    """*text* in *limit* characters, with the places of the pictures that came with the message.

    A text without page lines cannot have their marks where they belong. They are
    listed below it then, in room that is kept for them. The second value is the
    notice about a text that did not fit.
    """
    if not text:
        return "", ""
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
    return within_quota(text, limit, note + listed if listed else "")


def _replace_context(
    contexts: list[str], parsed: set[int], filename: str, text: str, error: str, note: str
) -> int:
    """Put the text where the first reading of the same file stands; returns the place.

    Two files may have the same name. They stand in the order in which they
    were attached, so a place that is taken belongs to an earlier one.
    """
    replacement = f"[File: {filename}]\n" + (f"({note})\n" if note else "") + text
    if error:
        replacement = f"[File: {filename} - could not be read: {error}]"
    # The first reading may have left a note instead of text. Kept beside the
    # parsed text, it told the model that a scan it can read is unreadable.
    earlier = (f"[File: {filename}]", f"[File: {filename} — ", f"[File: {filename} - ")
    for index, context in enumerate(contexts):
        if index not in parsed and context.startswith(earlier):
            contexts[index] = replacement
            return index
    contexts.append(replacement)
    return len(contexts) - 1
