"""The pages of a PDF that a message brings along, read together and behind it.

The library keeps a PDF as it came and reads a page when somebody opens it, each
in a process of its own. That is right for the page on the screen. A message with
24 chosen pages waited 26 seconds for them, and two minutes when they were
scanned. They were read on the event loop, so nothing else in the app answered.

Now a thread reads the chosen pages with as few requests as it can. A page goes
to where the library keeps its text: it is read once, whoever chooses it. What
was recognized of the same file for another purpose is taken over (ADR 0089).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
import contextvars
from dataclasses import dataclass
import logging
from pathlib import Path
import threading

from deeptutor.learning.whole_documents import Progress
from deeptutor.learning.workspace_sources import (
    failure_code,
    pages_read_before,
    read_pages,
    reading_source,
)
from deeptutor.reading.models import MaterialManifest
from deeptutor.reading.page_words import without_pictures
from deeptutor.reading.pdf_on_demand import EXTRACTOR, content_lock
from deeptutor.reading.store import ReadingStore
from deeptutor.services.file_io import atomic_write_text

logger = logging.getLogger(__name__)


@dataclass
class _Reading:
    """What a thread is reading of one PDF."""

    #: More may join while it goes on.
    wanted: set[int]
    recognized: bool = False
    #: Seconds for one page.
    pace: float | None = None
    #: Why it ended before all of them were read.
    error: str = ""
    thread: threading.Thread | None = None


_guard = threading.Lock()
#: By the folder of the PDF. One that has read everything is gone from here.
_readings: dict[Path, _Reading] = {}


class ChosenPages:
    """Some pages of one PDF of the library."""

    def __init__(
        self, store: ReadingStore, manifest: MaterialManifest, pages: Iterable[int]
    ) -> None:
        self.material_id = manifest.material_id
        self.title = (manifest.title or manifest.filename or manifest.material_id).strip()
        self.pages = sorted({page for page in pages if 1 <= page <= manifest.unit_count})
        self._folder = store._dir(manifest.material_id)

    def text(self, page: int) -> str | None:
        """The words of a page, or None when it has not been read."""
        try:
            return without_pictures(self._file(page).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def missing(self) -> list[int]:
        return self._not_there(self.pages)

    def read(self, *, again: bool = True) -> None:
        """Have the missing ones read, behind whatever comes next.

        Without *again* nothing is tried that has failed before.
        """
        if not self.missing():
            return
        with _guard:
            reading = _readings.get(self._folder)
            if reading and not reading.error:
                reading.wanted.update(self.pages)
                return
            if reading and not again:
                return
            reading = _readings[self._folder] = _Reading(set(self.pages))
            reading.thread = threading.Thread(
                target=contextvars.copy_context().run,
                args=(self._read_all, reading),
                name="deeptutor-chosen-pages",
                daemon=True,
            )
            reading.thread.start()

    def progress(self) -> Progress:
        """How many of them are there. For the learner these are all that matter."""
        with _guard:
            reading = _readings.get(self._folder)
        missing = self.missing()  # Asked last: a page is there before its reading is gone.
        read = len(self.pages) - len(missing)
        about = {"units_read": read, "unit_count": len(self.pages), "format": "pdf"}
        if not missing:
            empty = not any(self.text(page) for page in self.pages)
            return Progress("ready", **about, empty=empty)
        if reading is None or reading.error:
            return Progress("failed", **about, error=reading.error if reading else failure_code(""))
        left = None if reading.pace is None else reading.pace * len(missing)
        return Progress("reading", **about, recognized=reading.recognized, seconds_left=left)

    # -- in the thread -----------------------------------------------------------

    def _read_all(self, reading: _Reading) -> None:
        def left() -> list[int]:
            with _guard:
                pages = self._not_there(sorted(reading.wanted))
                if not pages and _readings.get(self._folder) is reading:
                    del _readings[self._folder]  # Whoever comes now begins a new one.
                return pages

        async def follow() -> None:
            source = reading_source(self.material_id)
            for page, text in (await pages_read_before(source)).items():
                if page in reading.wanted:
                    self._keep(page, text)
            async for found, known in read_pages(source, left):
                for page, text in found.items():
                    self._keep(page, text)
                reading.recognized = reading.recognized or known["to_recognize"] > 0
                reading.pace = known["pace"]

        try:
            asyncio.run(follow())
        except Exception as error:
            logger.warning("The chosen pages of a PDF were not all read: %s", error)
            with _guard:
                reading.error = failure_code(str(error))

    def _keep(self, page: int, text: str) -> None:
        with content_lock(str(self._folder)):
            # The reader may have opened it meanwhile. It adds the pictures.
            if self._not_there([page]):
                atomic_write_text(self._file(page), text)

    def _file(self, page: int) -> Path:
        return ReadingStore._unit_file(self._folder, page)

    def _not_there(self, pages: Iterable[int]) -> list[int]:
        return [page for page in pages if not self._file(page).is_file()]


def is_read_by_page(manifest: MaterialManifest) -> bool:
    """Whether the pages of a document have no text before somebody wants it."""
    return manifest.extractor == EXTRACTOR


def wait_until_read(timeout: float = 30.0) -> None:
    """For tests: until nothing is being read any more."""
    with _guard:
        threads = [reading.thread for reading in _readings.values() if reading.thread]
    for thread in threads:
        thread.join(timeout)


__all__ = ["ChosenPages", "is_read_by_page", "wait_until_read"]
