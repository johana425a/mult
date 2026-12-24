"""The whole text of a document, read behind the turn and kept on disk.

Reading takes time: half a second for each request, and seconds for each page of
a scanned textbook, whose text has to be recognized first. No turn can wait for
that, so a thread of its own reads the document to its end. A turn waits a few
seconds at most and goes on with what has been read so far (ADR 0060, ADR 0069).
What is still to be read is in the ledger of the Host, so that a reading goes on
after the app was closed (:mod:`~deeptutor.learning.document_work`, ADR 0104).

The text is kept for the version of the file it came from. A file that looks as
it did then is not opened again: one look into each of six files took three
seconds of every message.

The same book lies in many places: in the folder, in the reading library, and
once more in every conversation that it is attached to. It is read in one of
them, and the others take over its text.

What is kept is a copy of what the document reader said. It can be deleted at
any time; the next lesson reads the document again.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
import contextvars
import copy
from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any
import uuid

from deeptutor.services.file_io import _atomic_replace
from integration import awake

logger = logging.getLogger(__name__)

Document = dict[str, Any]
#: Goes on from what is kept and yields the whole text so far, again and again.
Read = Callable[[Document | None], AsyncIterator[Document]]

#: About 2,500 dense pages. The text is searched, never sent as a whole.
MAX_LIBRARY_CHARS = 4_000_000
#: A document that is read by then is on no list. Whoever wants it is still there.
FIRST_SECONDS = 3.0
#: How long a message waits for a text that it is the first to ask for.
TURN_SECONDS = 8.0
#: The message that the outline is made from has more use for the first pages.
OUTLINE_SECONDS = 45.0
STILL_READING = "workspace_document_still_being_read"
#: More work than this is not done for a document that is only being looked at.
LOOK_SECONDS = 60.0
_FORMAT = 2
_KEPT_CHARS = 16_000_000
_KEPT_BYTES = 300_000_000
#: A file that names the text of a content, whose own name is that of the place.
_SAME = ".same"
#: What has been read of a long document survives the end of the app.
_SAVE_SECONDS = 30.0
#: A document that fails only after a while is not tried again with every message.
_SLOW_SECONDS = 10.0
_RETRY_SECONDS = 600.0
#: Whoever asks how far a reading is hears of its failure before it is repeated.
_FAILED_SECONDS = 15.0
#: A note is read before the answer is given. Nobody has to ask twice for it.
NOTE_SECONDS = 0.5
_POLL_SECONDS = 0.05
#: How often a reading looks at the one that does its work for it.
_FOLLOW_SECONDS = 0.2
#: What the next reading needs to know and nobody else does.
_PRIVATE = (
    "rest", "looks", "complete", "seconds", "recognized", "to_recognize", "pace", "content",
)  # fmt: skip


@dataclass
class _Reading:
    """One document on its way through a thread."""

    #: How long earlier readings took for the part that this one goes on from.
    before: float = 0.0
    began: float = field(default_factory=awake.seconds)
    ended: float | None = None
    document: Document | None = None
    #: Somebody needs the text. Without that the document is only looked at.
    wanted: bool = True
    #: The goal that needed it is gone. The next request for the text goes before that.
    dropped: bool = False
    error: Exception | None = None
    thread: threading.Thread | None = None
    #: What is in the file, once that is known and nobody else is reading it.
    content: str = ""
    #: What it goes on from, and how the rest is read.
    kept: Document | None = None
    read: Read | None = None
    #: The reading under way. It belongs to the event loop that has begun it.
    source: AsyncIterator[Document] | None = None
    loop: asyncio.AbstractEventLoop | None = None
    #: Held by the thread that reads. The ledger may hand the work out meanwhile.
    busy: threading.Lock = field(default_factory=threading.Lock)

    def seconds(self) -> float:
        """How long it took to read what is there."""
        return awake.seconds() - self.began + (self.before if self.document else 0.0)

    def counts(self) -> bool:
        """Whether another message joins it instead of beginning again."""
        if self.ended is None:
            return True
        slow = self.ended - self.began > _SLOW_SECONDS
        return slow and awake.seconds() - self.ended < _RETRY_SECONDS


@dataclass(frozen=True)
class Progress:
    """How far a document has been read."""

    #: ``ready``, ``reading``, ``waiting`` (it takes long, and nobody has needed
    #: more than a look at it) or ``failed``.
    state: str
    units_read: int = 0
    unit_count: int = 0
    format: str = ""
    #: Its pages are pictures, and their text has to be recognized.
    recognized: bool = False
    #: No text was found on what has been read, and whether it has pictures at least.
    empty: bool = False
    pictures: bool = False
    #: For the rest of it, judged by what has been read.
    seconds_left: float | None = None
    error: str = ""


_guard = threading.Lock()
#: The reading that a thread of this module is at.
_mine: contextvars.ContextVar[_Reading] = contextvars.ContextVar("mine")
_readings: dict[Path, _Reading] = {}
_kept: OrderedDict[Path, Document] = OrderedDict()


def document_key(metadata: dict[str, Any]) -> str:
    """What a document is called within its workspace; no path has a colon."""
    if material_id := metadata.get("material_id"):
        return f"reading:{material_id}"
    base, path = metadata.get("kb_name"), str(metadata["path"])
    return f"knowledge:{base}:{path}" if base else path


async def text_of(
    metadata: dict[str, Any],
    is_current: Callable[[Document], bool],
    read: Read,
    *,
    wait: float = TURN_SECONDS,
) -> Document:
    """The document, or what has been read of it after *wait* seconds of reading.

    ``is_current(kept)`` tells without opening the file whether the text that is
    kept is still its text. ``read(kept)`` goes on from there and yields all of
    the text so far after each request. It runs in a copy of the caller's
    context, which says whose workspace it is.
    """
    place = _place(metadata)
    kept = _recalled(place) or await asyncio.to_thread(_load, place)
    current = kept is not None and is_current(kept)
    if current and kept["complete"]:
        return _handed_out(kept)
    reading = _begin(metadata, kept, read, there=kept if current else None)
    while reading.ended is None and reading.seconds() < wait:
        if reading.document and reading.document["complete"]:
            break  # Read again for another setting; until then the text is what it was.
        await asyncio.sleep(_POLL_SECONDS)
    document = reading.document
    if document is None or not (document["units"] or document["complete"]):
        raise reading.error or ValueError(STILL_READING)
    stopped = reading.error is not None or document.get("stopped", False)
    return {**_handed_out(document), "stopped": stopped}


async def progress_of(
    metadata: dict[str, Any],
    is_current: Callable[[Document], bool],
    read: Read,
    *,
    whole: bool,
    wait: float = NOTE_SECONDS,
) -> Progress:
    """How far a document has been read, without its text. Asking begins the reading.

    With *whole* it is read to its end. Without, a document that takes long is
    only looked at, to tell how long: the learner may still decide against it.
    """
    place = _place(metadata)
    kept = _recalled(place) or await asyncio.to_thread(_load, place)
    current = kept is not None and is_current(kept)
    if current and kept["complete"]:
        return _progress("ready", kept)
    with _guard:
        reading = _readings.get(place)
        running = reading is not None and reading.ended is None
        failed = reading if reading and reading.ended and reading.error else None
    if failed and awake.seconds() - failed.ended < _FAILED_SECONDS:
        return _progress("failed", failed.document, str(failed.error))
    if current and not whole and not running and _takes_long(kept):
        return _progress("waiting", kept)
    reading = _begin(metadata, kept, read, there=kept if current else None, wanted=whole)
    while reading.ended is None and awake.seconds() - reading.began < wait:
        await asyncio.sleep(_POLL_SECONDS)
    if reading.error:
        return _progress("failed", reading.document, str(reading.error))
    if reading.ended is None:
        return _progress("reading", reading.document)
    return _progress("ready" if reading.document["complete"] else "waiting", reading.document)


async def read_elsewhere(content: str) -> AsyncIterator[Document]:
    """What other files with the same *content* have, or are getting just now.

    For a :data:`Read`, which goes on from there when this has ended. As long as
    another reading is at the same content, it is followed, not repeated.
    """
    seen = None
    while (other := _first_at(content)) is not None:
        document = other.document
        if document is not None and document is not seen and document["content"] == content:
            yield (seen := document)
        await asyncio.sleep(_FOLLOW_SECONDS)
    kept = await asyncio.to_thread(kept_for, content)
    if kept is not None:
        yield kept


def _first_at(content: str) -> _Reading | None:
    """Who else reads this *content*. If nobody does, this reading is the one."""
    mine = _mine.get()
    with _guard:
        for reading in _readings.values():
            if reading is not mine and reading.content == content and reading.ended is None:
                return reading
        mine.content = content
        return None


def _progress(state: str, document: Document | None, error: str = "") -> Progress:
    if document is None:
        return Progress(state, error=error)
    count = int(document["document"].get("unit_count") or 0)
    return Progress(
        state,
        units_read=int(document.get("units_read", count)),
        unit_count=count,
        format=str(document.get("format") or ""),
        recognized=bool(document.get("recognized")),
        empty=bool(document["units"] or document["complete"])
        and not any(unit["text"].strip() for unit in document["units"]),
        pictures=any(unit["assets"] for unit in document["units"]),
        seconds_left=_seconds_left(document),
        error=error,
    )


def _seconds_left(document: Document) -> float | None:
    count, pace = document["document"].get("unit_count"), document.get("pace")
    if document["complete"] or not count or pace is None:
        return None
    return pace * (document["to_recognize"] or max(0, count - document["units_read"]))


def _takes_long(document: Document) -> bool:
    """Whether the rest is more than a look. How long it takes has to be known, too."""
    left = _seconds_left(document)
    return left is not None and (bool(document["recognized"]) or left > LOOK_SECONDS)


def _handed_out(document: Document) -> Document:
    """A copy that the caller may change."""
    return copy.deepcopy({key: document[key] for key in document if key not in _PRIVATE})


def _begin(
    metadata: dict[str, Any],
    kept: Document | None,
    read: Read,
    *,
    there: Document | None,
    wanted: bool = True,
) -> _Reading:
    place = _place(metadata)
    with _guard:
        reading = _readings.get(place)
        if reading and reading.counts():
            if wanted and not reading.wanted:
                reading.wanted, reading.dropped = True, False
                _note_that_it_is_wanted(metadata, reading)
            if reading.ended is not None or reading.thread and reading.thread.is_alive():
                return reading
            # The ledger goes on with it since the start of the app. It may be stopped there.
        else:
            reading = _readings[place] = _new_reading(kept, read, there=there, wanted=wanted)
        reading.thread = threading.Thread(
            target=contextvars.copy_context().run,
            args=(_have_it_read, metadata, reading),
            name="deeptutor-whole-document",
            daemon=True,
        )
        reading.thread.start()
        return reading


def _new_reading(
    kept: Document | None, read: Read, *, there: Document | None, wanted: bool
) -> _Reading:
    before = (kept or {}).get("seconds", 0.0)
    return _Reading(before=before, document=there, wanted=wanted, kept=kept, read=read)


def _have_it_read(metadata: dict[str, Any], reading: _Reading) -> None:
    """In a thread: what takes a while as work of the ledger, or here while there is none."""
    place = _place(metadata)
    try:
        awake.run(read_a_while(metadata, reading, FIRST_SECONDS))
        if reading.ended is None:
            _have_the_rest_read(metadata, reading)
    except Exception as error:  # Its own failure is noted already, and says more.
        reading.error = reading.error or error
    finally:
        _over(place, reading)


def _have_the_rest_read(metadata: dict[str, Any], reading: _Reading) -> None:
    from deeptutor.learning import document_work

    try:
        # An earlier request may have been about to end when this one joined it.
        while reading.ended is None:
            awake.run(
                document_work.have_read(_place(metadata).stem, metadata, whole=reading.wanted)
            )
    except document_work.HostAway:
        awake.run(read_a_while(metadata, reading, float("inf")))


def _note_that_it_is_wanted(metadata: dict[str, Any], reading: _Reading) -> None:
    """After a restart too, a document that was only looked at is read to its end."""
    from deeptutor.learning import document_work

    def note() -> None:
        try:
            asyncio.run(document_work.now_wanted(_place(metadata).stem, metadata))
        except Exception as error:
            logger.info("The ledger did not hear that a document is needed: %s", error)

    threading.Thread(target=contextvars.copy_context().run, args=(note,), daemon=True).start()


def reading_of(metadata: dict[str, Any], read: Read, *, wanted: bool) -> _Reading:
    """The reading that is under way, or the one that an earlier run of the app has left."""
    place = _place(metadata)
    kept = _load(place)
    with _guard:
        reading = _readings.get(place)
        if reading is None or reading.ended is not None:
            reading = _readings[place] = _new_reading(kept, read, there=None, wanted=wanted)
        reading.wanted = reading.wanted or wanted and not reading.dropped
        return reading


async def drop(metadata: dict[str, Any]) -> None:
    """The goal that needed the text is gone: end the reading after the pages it is at.

    What is kept stays, and whoever asks for the text later goes on from there.
    """
    from deeptutor.learning import document_work

    place = _place(metadata)
    with _guard:
        reading = _readings.get(place)
        if reading is not None and reading.ended is None:
            reading.wanted, reading.dropped = False, True
    await document_work.not_wanted(place.stem, metadata)


async def read_a_while(metadata: dict[str, Any], reading: _Reading, seconds: float) -> bool:
    """Go on for *seconds*, keep what is there, and tell whether that is the end of it."""
    while not reading.busy.acquire(blocking=False):
        await asyncio.sleep(_POLL_SECONDS)
    try:
        if reading.error:
            raise reading.error
        if reading.ended is not None:
            return True
        return await _read_a_while(_place(metadata), reading, awake.seconds() + seconds)
    finally:
        reading.busy.release()


async def _read_a_while(place: Path, reading: _Reading, ends: float) -> bool:
    _mine.set(reading)
    if reading.loop is not asyncio.get_running_loop():
        # The loop that had begun it has ended, and the reading with it.
        reading.loop = asyncio.get_running_loop()
        reading.source = aiter(reading.read(reading.document or reading.kept))
    saved = awake.seconds()
    try:
        while (document := await anext(reading.source, None)) is not None:
            before = reading.document
            if before and before["complete"] and before["sha256"] == document["sha256"]:
                if not document["complete"]:
                    continue  # The text as it was serves until the new one is whole.
            reading.document = document = {**document, "seconds": reading.seconds()}
            looked = not (document["complete"] or reading.wanted) and (
                reading.dropped or _takes_long(document)
            )
            now = awake.seconds()
            pause = now > ends and not document["complete"]
            if document["complete"] or looked or pause or now - saved > _SAVE_SECONDS:
                _keep(place, document)
                saved = now
            if looked and _let_go(place, reading):
                return True
            if pause:
                return False
    except Exception as error:
        logger.warning("A document was not read to its end: %s", error)
        if reading.document:
            _keep(place, reading.document)
        reading.error = error
        _over(place, reading)
        raise
    _over(place, reading)
    return True


def _over(place: Path, reading: _Reading) -> None:
    with _guard:
        if reading.ended is None:
            reading.ended = awake.seconds()
        if reading.error is None and _readings.get(place) is reading:
            del _readings[place]


def _let_go(place: Path, reading: _Reading) -> bool:
    """End a reading that nobody needs; whoever comes later goes on from what is kept."""
    with _guard:
        if reading.wanted:
            return False
        reading.ended = awake.seconds()
        del _readings[place]
        return True


# -- what is kept ------------------------------------------------------------


def _place(metadata: dict[str, Any]) -> Path:
    key = f"{metadata['workspace_id']}:{document_key(metadata)}"
    return _folder() / f"{_name(key)}.json"


def _folder() -> Path:
    from deeptutor.services.path_service import get_path_service

    return get_path_service().get_runtime_state_dir() / "document-text"


def _name(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:32]


def kept_for(content: str) -> Document | None:
    """The text that was kept last for a file with this *content*, wherever that lies."""
    folder = _folder()
    try:
        place = folder / (folder / f"{_name(content)}{_SAME}").read_text(encoding="utf-8")
    except OSError:
        return None
    kept = _recalled(place) or _load(place)
    return kept if kept and kept["content"] == content else None


def _recalled(place: Path) -> Document | None:
    with _guard:
        if place in _kept:
            _kept.move_to_end(place)
        return _kept.get(place)


def _remember(place: Path, document: Document) -> None:
    with _guard:
        _kept[place] = document
        _kept.move_to_end(place)
        room = _KEPT_CHARS
        for name in reversed(list(_kept)):
            room -= sum(len(unit["text"]) for unit in _kept[name]["units"])
            if room < 0 and name != place:
                del _kept[name]


def _load(place: Path) -> Document | None:
    try:
        kept = json.loads(place.read_text(encoding="utf-8"))
        document = kept["document"]
        if kept["format"] != _FORMAT or not document["units"] or "content" not in document:
            return None
        os.utime(place)  # The ones that nobody opens are the first to go.
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("A kept document text could not be used; it will be read again")
        return None
    _remember(place, document)
    return document


def _keep(place: Path, document: Document) -> None:
    _remember(place, document)
    try:
        place.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"format": _FORMAT, "document": document}, ensure_ascii=False)
        _write(place, text)
        if document["content"]:
            _write(place.with_name(f"{_name(document['content'])}{_SAME}"), place.name)
        _make_room(place)
    except OSError as error:
        logger.warning("The text of a document could not be kept on disk: %s", error)


def _write(file: Path, text: str) -> None:
    temporary = file.with_name(f"{file.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        _atomic_replace(temporary, file)
    finally:
        temporary.unlink(missing_ok=True)


def _make_room(newest: Path) -> None:
    room, gone = _KEPT_BYTES, False
    with _guard:
        # A reading that waits for its turn goes on from its file after a restart.
        needed = {newest, *(place for place, one in _readings.items() if one.ended is None)}
    files = [(file, file.stat()) for file in newest.parent.glob("*.json")]
    for file, stat in sorted(files, key=lambda row: (row[0] not in needed, -row[1].st_mtime)):
        room -= stat.st_size
        if room < 0 and file not in needed:
            file.unlink(missing_ok=True)
            gone = True
    for file in newest.parent.glob(f"*{_SAME}") if gone else ():
        if not (newest.parent / file.read_text(encoding="utf-8")).exists():
            file.unlink(missing_ok=True)


# -- for tests ---------------------------------------------------------------


def wait_until_read(timeout: float = 30.0) -> None:
    """Until nothing is being read any more."""
    with _guard:
        threads = [reading.thread for reading in _readings.values() if reading.thread]
    for thread in threads:
        thread.join(timeout)


def forget_all() -> None:
    """What the memory holds, as if the app had been started again."""
    with _guard:
        _kept.clear()
        _readings.clear()


__all__ = [
    "FIRST_SECONDS",
    "LOOK_SECONDS",
    "MAX_LIBRARY_CHARS",
    "NOTE_SECONDS",
    "OUTLINE_SECONDS",
    "Progress",
    "STILL_READING",
    "TURN_SECONDS",
    "document_key",
    "progress_of",
    "read_a_while",
    "read_elsewhere",
    "reading_of",
    "text_of",
]
