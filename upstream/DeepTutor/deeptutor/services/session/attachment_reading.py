"""The text of attached PDFs and of chosen pages, read behind the conversation.

The text of a scan has to be recognized, which takes seconds for every page. A
message that brought one along waited for its last page, for up to an hour, and
nothing moved on the screen. Now the pages count along. A message waits for what
can be read in a few minutes and goes on with the first pages of a longer one.
The learner may end the wait at any time. What is read after that is there for
the messages that follow (ADR 0089).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache, partial
import logging
from pathlib import Path
from typing import Any

from deeptutor.learning.models import TopicSource
from deeptutor.learning.topic_materials import STILL_BEING_READ, file_note
from deeptutor.learning.whole_documents import STILL_READING, Progress
from deeptutor.learning.workspace_sources import (
    MAX_WHOLE_CHARS,
    file_source,
    ground_workspace_source,
    reading_progress,
)
from deeptutor.reading.chosen_pages import ChosenPages
from deeptutor.reading.references import pages_to_read
from deeptutor.services.config.runtime_settings import (
    DOCUMENT_PARSING_ENGINE_TEXT_ONLY,
    get_chat_attachment_limits,
)
from deeptutor.services.parsing import get_parse_service
from deeptutor.services.session.source_inventory import attachment_file
from deeptutor.utils.document_extractor import (
    DocumentExtractionError,
    extract_text_from_bytes,
    within_quota,
)
from deeptutor.utils.extracted_text import CUT, own_text, with_pictures
from integration import awake

logger = logging.getLogger(__name__)

#: Hears how far a file has been read, whenever that changes.
Tell = Callable[[str, Progress], None]

#: In the record of an attachment: what is missing from its text, as long as something is.
READING_NOTE = "reading_note"
#: How long a message waits for its files when they can be read within that time.
WAIT_SECONDS = 300.0
#: How long when they cannot. The first pages are there by then, often with the contents.
FIRST_PAGES_SECONDS = 30.0
_FIRST_PAGES = 3
_ASK_SECONDS = 0.2
NOT_YET = f"{STILL_BEING_READ}; it has no text yet"
NO_WORDS = "it has no text layer, and no text was recognized on its pages"
#: Why a file has no text, in words that a model can pass on.
_REFUSED = {
    "locked": "it is protected with a password; a copy without one can be read",
    "damaged": "the file is damaged",
    "too_large": "it is too large for the document reader",
    "gone": "the file is no longer there",
    "no_readable_text": NO_WORDS,
}


@dataclass(frozen=True)
class FileText:
    """What there is of a file."""

    text: str = ""
    #: What the model has to know about a text that is not all there.
    note: str = ""
    #: Why there is none.
    error: str = ""


#: The conversations that wait, and whether their learner has waited long enough.
_waiting: dict[str, bool] = {}


def answer_now(session_id: str) -> bool:
    """End the wait of a conversation; whether it was waiting at all."""
    if session_id not in _waiting:
        return False
    _waiting[session_id] = True
    return True


def readable_pdf(session_id: str, record: Mapping[str, Any]) -> TopicSource | None:
    """The stored PDF of *record* for the document reader, when that is what reads it.

    A learner may have chosen another engine, and an upload folder outside the
    workspace is closed to the reader.
    """
    name = str(record.get("filename") or "")
    path = attachment_file(session_id, record) if name.lower().endswith(".pdf") else ""
    if not path or get_parse_service().active_engine() != DOCUMENT_PARSING_ENGINE_TEXT_ONLY:
        return None
    return file_source(path, name[:200])


def mark_unread(session_id: str, records: Iterable[dict[str, Any]]) -> None:
    """Whatever ends the turn, the messages after it know that these are not read yet."""
    for record in records:
        if readable_pdf(session_id, record):
            record[READING_NOTE] = NOT_YET


async def read_files(
    files: Mapping[str, TopicSource],
    *,
    session_id: str = "",
    last_page: int | None = None,
    first_pages_do: bool = True,
    tell: Tell | None = None,
) -> dict[str, FileText]:
    """The text of *files* by their keys, as much of it as a message can wait for."""
    rows = await wait_for(
        {key: partial(reading_progress, file, whole=True, wait=0.0) for key, file in files.items()},
        session_id=session_id,
        last_page=last_page,
        first_pages_do=first_pages_do,
        tell=tell,
    )
    return {
        key: FileText(error=_why(row.error))
        if row.state == "failed" and not row.units_read
        else await _text_of(files[key])
        for key, row in rows.items()
    }


async def read_chosen_pages(
    references: Iterable[Mapping[str, Any]],
    *,
    session_id: str = "",
    first_pages_do: bool = True,
    on_progress: Callable[[str, str, str, Progress, str], None],
) -> None:
    """Have the pages read that the learner chose in the reading library.

    The learner sees them like an attached file, below the title of the document.
    Pages that have been read before say nothing.
    """
    waiting = {pages.material_id: pages for pages in await asyncio.to_thread(_unread, references)}
    rows = await wait_for(
        {key: partial(asyncio.to_thread, pages.progress) for key, pages in waiting.items()},
        session_id=session_id,
        first_pages_do=first_pages_do,
        tell=lambda key, row: on_progress(
            key, "parsing", "Reading the chosen pages", row, waiting[key].title
        ),
    )
    for key, row in rows.items():
        nothing = "failed" if row.state == "failed" and not row.units_read else "partial"
        phase = "completed" if row.state == "ready" else nothing
        on_progress(key, phase, row.error, row, waiting[key].title)


def _unread(references: Iterable[Mapping[str, Any]]) -> list[ChosenPages]:
    waiting = pages_to_read(list(references))
    for pages in waiting:
        pages.read()
    return waiting


async def wait_for(
    asked: Mapping[str, Callable[[], Awaitable[Progress]]],
    *,
    session_id: str = "",
    last_page: int | None = None,
    first_pages_do: bool = True,
    tell: Tell | None = None,
) -> dict[str, Progress]:
    """Wait for what a message needs; each of *asked* says how far it has been read.

    *last_page* is the last one that the message asks about: it needs no more.
    Without *first_pages_do* it needs as much as it can get.
    """
    if not asked:
        return {}
    began = awake.seconds()
    rows: dict[str, Progress] = {}
    _waiting[session_id] = False
    try:
        while True:
            now = await asyncio.gather(*(ask() for ask in asked.values()))
            for key, row in zip(asked, now, strict=True):
                if tell and row != rows.get(key):
                    tell(key, row)
                rows[key] = row
            spent = awake.seconds() - began
            if _waiting[session_id] or not _is_worth_waiting(now, spent, last_page, first_pages_do):
                return rows
            await asyncio.sleep(_ASK_SECONDS)
    finally:
        del _waiting[session_id]


def _is_worth_waiting(
    rows: Iterable[Progress], spent: float, last_page: int | None, first_pages_do: bool
) -> bool:
    under_way = [row for row in rows if row.state in {"reading", "waiting"}]
    if not under_way or spent >= WAIT_SECONDS:
        return False
    if last_page and all(row.units_read >= last_page for row in under_way):
        return False
    begun = all(row.units_read >= _FIRST_PAGES for row in under_way)
    if spent < FIRST_PAGES_SECONDS or not (first_pages_do and begun):
        return True
    # They are read one after another.
    left = [row.seconds_left for row in under_way]
    return None not in left and spent + sum(left) <= WAIT_SECONDS


async def text_by_now(session_id: str, record: Mapping[str, Any]) -> FileText:
    """The text of an earlier attachment that was not all there when its message was answered."""
    text = str(record.get("extracted_text") or "")
    note = str(record.get(READING_NOTE) or "")
    file = readable_pdf(session_id, record)
    now = await _text_of(file) if file else FileText()
    if now.text and (not now.note or len(now.text) >= len(text)):
        limit = get_chat_attachment_limits().max_chars_per_doc
        return FileText(within_quota(with_pictures(now.text, text), limit)[0], now.note)
    if own_text(text):
        # With this note the turn ended before the reading, and the text is what the
        # quick look at the upload found.
        return FileText(text, "" if note == NOT_YET else note)
    return now if now.error else FileText("", now.note or note)


def rest_is_readable(session_id: str, record: Mapping[str, Any]) -> bool:
    """Whether :func:`to_the_end` finds what the message had no room for."""
    path = attachment_file(session_id, record)
    return bool(path) and _reads_on(str(record.get("filename") or ""))


def _reads_on(name: str) -> bool:
    """A learner may have chosen another engine for PDF; its text has other pages."""
    return (
        not name.lower().endswith(".pdf")
        or get_parse_service().active_engine() == DOCUMENT_PARSING_ENGINE_TEXT_ONLY
    )


async def to_the_end(kept: str, name: str, path: str) -> str:
    """*kept*, the text of the file at *path*, with what its message had no room for.

    A message keeps 150,000 characters, and a textbook has more. Nothing before
    the cut changes: a position that the model knows from an earlier message
    stays true.
    """
    cut = CUT.search(kept)
    if not (cut and path and _reads_on(name)):
        return kept
    if name.lower().endswith(".pdf"):
        text = with_pictures((await _text_of(file_source(path, name[:200]))).text, kept)
    else:
        text = await asyncio.to_thread(_extracted, path, name) + kept[cut.end() :]
    return _read_on(kept[: cut.start()], text) or kept


def _read_on(before: str, text: str) -> str:
    """*before* and what follows it in *text*, the same file read to its end.

    An update of DeepSteam may read a file a little differently: 10⁶ was 106. The
    two are then joined at the last words that both have. ``""`` without any.
    """
    if text.startswith(before):
        return text
    for end in range(len(before), max(0, len(before) - 5_000), -50):
        words = before[max(0, end - 60) : end]
        if words.strip() and text.count(words) == 1:
            return before[:end] + text[text.index(words) + len(words) :]
    return ""


def _extracted(path: str, name: str) -> str:
    """The text of a file as the message with it had it, up to what a source may have."""
    from deeptutor.services.storage import attachment_workspace_root

    root = attachment_workspace_root()
    try:
        file = Path(str(root)) / path
        seen = file.stat()
        return _text_in(str(file), name, seen.st_mtime_ns, seen.st_size)
    except (OSError, DocumentExtractionError) as exc:
        logger.info("the rest of an attachment cannot be read (%s)", type(exc).__name__)
        return ""


@lru_cache(maxsize=8)
def _text_in(path: str, name: str, _changed: int, _size: int) -> str:
    text = extract_text_from_bytes(
        name, Path(path).read_bytes(), max_bytes=None, max_chars=None, code_of_short_pages=True
    )
    return within_quota(text, MAX_WHOLE_CHARS)[0]


async def _text_of(file: TopicSource) -> FileText:
    """What has been read of *file*, without waiting for more of it."""
    read = await ground_workspace_source(
        file, max_chars=MAX_WHOLE_CHARS, whole=True, library=True, wait=0.0
    )
    error = str(read.metadata.get("read_error") or "")
    if error == STILL_READING:
        return FileText(note=NOT_YET)
    text = _written(read.metadata)
    note = file_note(read.metadata) if "units_read" in read.metadata else ""
    return FileText(text, note, "" if text or note else _why(error))


def _why(code: str) -> str:
    reason = code.removeprefix("workspace_document_")
    return _REFUSED.get(reason, "the document reader could not open it")


def _written(metadata: Mapping[str, Any]) -> str:
    """The pages below the lines that attachments have always had above them."""
    from integration.shared_document_extraction import (
        PICTURE_PENDING,
        locator_label,
        warning_note,
    )

    rows, any_text = [], False
    for unit in metadata.get("units") or []:
        pictures = unit.get("assets") or unit.get("pictures_not_shown")
        text = unit["text"].strip() or (PICTURE_PENDING if pictures else "")
        any_text = any_text or bool(text)
        rows.append(f"{locator_label(unit)}\n{text}")
    return "\n\n".join(rows) + warning_note(metadata.get("warnings") or []) if any_text else ""
