"""A file that somebody is looking at can still be replaced, moved and deleted.

Windows refuses that while a file is open, and refuses to move a folder that holds one. The
same tests run there with its own rules, and elsewhere with an imitation of them.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
from pathlib import Path
import sys
import threading
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
for place in (ROOT, ROOT / "upstream/DeepTutor"):
    if str(place) not in sys.path:
        sys.path.insert(0, str(place))

from starlette.background import BackgroundTask  # noqa: E402

from deeptutor.api.utils.file_for_page import FileForPage  # noqa: E402
from deeptutor.api.utils.in_use import told_if_in_use  # noqa: E402
from deeptutor.services import file_io, shown_files  # noqa: E402
from deeptutor.services.file_io import _atomic_replace, remove_file, remove_folder  # noqa: E402
from deeptutor.services.shown_files import ShownFile, given_way  # noqa: E402

WEB = ROOT / "upstream/DeepTutor/web"


def _open_files() -> set[str]:
    found = set()
    for number in os.listdir("/proc/self/fd"):
        with contextlib.suppress(OSError):
            found.add(os.readlink(f"/proc/self/fd/{number}"))
    return {path for path in found if os.path.isfile(path)}


def _as_on_windows(name: str):
    really = getattr(os, name)

    def call(path, *target, dir_fd=None, **options):
        where = path if dir_fd is None else f"/proc/self/fd/{dir_fd}/{path}"
        for one in (where, *target):
            place = os.path.realpath(one)
            for held in _open_files():
                if held == place or held.startswith(place + os.sep):
                    error = PermissionError(13, "The process cannot access the file", str(path))
                    error.winerror = 32 if held == place else 5
                    raise error
        if dir_fd is not None:
            options["dir_fd"] = dir_fd
        return really(path, *target, **options)

    return call


@pytest.fixture(autouse=True)
def rules_of_windows():
    if sys.platform == "win32":
        yield
        return
    names = ("replace", "rename", "unlink", "remove", "rmdir")
    with mock.patch.multiple(os, **{name: _as_on_windows(name) for name in names}):
        yield


@pytest.fixture(autouse=True)
def nothing_stays_open():
    yield
    assert not list(shown_files._on_show)
    assert not shown_files._moving


@pytest.fixture
def on_show():
    """Begins to send a file to the page, and stops there."""
    under_way = []

    def begin(path: Path) -> None:
        under_way.append(ShownFile(path))
        assert len(under_way[-1].read(0, 1)) == 1

    yield begin
    for shown in under_way:
        # Each of them had to give way to what the test did.
        assert shown.read(0, 1) == b""


@pytest.fixture
def lecture(tmp_path):
    folder = tmp_path / "讲座"
    folder.mkdir()
    path = folder / "录像.mp4"
    path.write_bytes(bytes(range(256)) * 8192)  # Two megabytes.
    return path


# --- a file on its way to the page gives way ---------------------------------


@pytest.mark.parametrize(
    "change", ["replace", "move", "move the folder", "delete", "delete the folder"]
)
def test_a_file_on_show_can_be_changed(lecture, tmp_path, change):
    shown = ShownFile(lecture)
    assert shown.read(0, 4) == b"\0\1\2\3"
    if change == "replace":
        new = lecture.with_name("new")
        new.write_bytes(b"new")
        _atomic_replace(new, lecture)
        assert lecture.read_bytes() == b"new"
    elif change == "move":
        _atomic_replace(lecture, tmp_path / "moved.mp4")
        assert [path.name for path in tmp_path.rglob("*.mp4")] == ["moved.mp4"]
    elif change == "move the folder":
        _atomic_replace(lecture.parent, tmp_path / "moved")
        assert [path.parent.name for path in tmp_path.rglob("*.mp4")] == ["moved"]
    elif change == "delete":
        remove_file(lecture)
        assert not lecture.exists()
    else:
        assert remove_folder(lecture.parent) == []
        assert not lecture.parent.exists()
    # The answer that was under way has ended, and it does not go on in another file.
    assert shown.read(4, 4) == b""


def test_a_short_transfer_ends_by_itself(lecture, monkeypatch):
    monkeypatch.setattr(shown_files, "_SHORT_TRANSFER_SECONDS", 60)
    shown = ShownFile(lecture)
    reached = threading.Event()

    def move():
        with given_way(lecture):
            reached.set()

    mover = threading.Thread(target=move)
    mover.start()
    assert not reached.wait(0.1)
    assert len(shown.read(0, 100)) == 100
    shown.close()
    mover.join(30)
    assert reached.is_set()


def test_a_request_waits_until_the_file_has_its_new_content(lecture):
    answers = []
    with given_way(lecture.parent):
        page = threading.Thread(
            target=lambda: answers.append(_ask(FileForPage(lecture))), daemon=True
        )
        page.start()
        lecture.unlink()  # Nobody finds it now.
        page.join(0.2)
        assert answers == []
        lecture.write_bytes(b"with its transcript")
    page.join(30)
    assert answers[0]["status"] == 200
    assert answers[0]["body"] == b"with its transcript"


def test_other_files_are_not_disturbed(lecture, tmp_path):
    beside = tmp_path / "讲座 2"
    beside.mkdir()
    (beside / "录像.mp4").write_bytes(b"another one")
    shown = ShownFile(beside / "录像.mp4")
    assert remove_folder(lecture.parent) == []
    assert shown.read(0, 7) == b"another"
    shown.close()


def test_a_file_that_is_missing_or_cannot_be_opened_holds_nothing(tmp_path):
    with pytest.raises(OSError):
        ShownFile(tmp_path / "missing.mp4")
    with pytest.raises(OSError):
        ShownFile(tmp_path)


# --- a file that another program has open --------------------------------------


def test_everything_else_in_the_folder_goes(lecture):
    (lecture.parent / "pages").mkdir()
    (lecture.parent / "pages" / "1.txt").write_text("x")
    read_only = lecture.parent / "read-only.txt"
    read_only.write_text("x")
    read_only.chmod(0o444)
    with lecture.open("rb"):
        assert remove_folder(lecture.parent, patience=0) == [lecture]
    assert remove_folder(lecture.parent) == []
    assert remove_folder(lecture.parent) == []  # Nothing there any more.


def test_the_learner_is_told_which_file_is_open(lecture):
    with lecture.open("rb"), pytest.raises(PermissionError) as refused:
        remove_file(lecture, max_retries=1)
    assert file_io.file_in_use(refused.value) == file_io.opened_elsewhere()
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as told, told_if_in_use(lecture.name):
        raise refused.value
    assert told.value.status_code == 409
    assert told.value.detail == file_io.opened_elsewhere("录像.mp4")
    # A refusal of another kind is not blamed on another program.
    for other in (PermissionError(13, "No access"), FileNotFoundError(2, "Missing")):
        assert file_io.file_in_use(other) is None
        with pytest.raises(type(other)), told_if_in_use(lecture.name):
            raise other


def test_both_sentences_are_translated():
    named = file_io.opened_elsewhere("{{title}}")
    for language in ("en", "zh"):
        words = json.loads((WEB / f"locales/{language}/standalone.json").read_text("utf-8"))
        assert words[named] and words[file_io.opened_elsewhere()]
    assert named in (WEB / "lib/service-message.ts").read_text("utf-8").replace("\\", "")


# --- what the page receives ------------------------------------------------------


def _ask(response, method="GET", on_part=None, **headers):
    """Send *response* as the server does, and collect what arrives."""
    answer = {"body": b"", "parts": 0, "whole": False}

    async def run():
        gone = asyncio.Event()
        asked = iter([{"type": "http.request", "body": b"", "more_body": False}])

        async def receive():
            if first := next(asked, None):
                return first
            await gone.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                answer["status"] = message["status"]
                answer["headers"] = {
                    name.decode(): value.decode() for name, value in message["headers"]
                }
                return
            answer["body"] += message.get("body", b"")
            answer["parts"] += 1
            answer["whole"] = not message.get("more_body", False)
            if on_part:
                await on_part(answer, gone)

        scope = {
            "type": "http",
            "method": method,
            "path": "/",
            "headers": [
                (name.replace("_", "-").encode(), value.encode())
                for name, value in headers.items()
            ],
        }
        await response(scope, receive, send)

    asyncio.run(run())
    return answer


@pytest.mark.parametrize(
    "asked, status, start, end",
    [
        ("", 200, 0, None),
        ("bytes=0-99", 206, 0, 100),
        ("bytes=1000-", 206, 1000, None),
        ("bytes=-10", 206, -10, None),
        ("bytes=0-99999999999", 206, 0, None),
        ("bytes=0-1,5-6", 200, 0, None),
        ("bytes=-", 200, 0, None),
        ("pages=1-2", 200, 0, None),
    ],
)
def test_the_page_gets_the_part_it_asked_for(lecture, asked, status, start, end):
    content = lecture.read_bytes()
    wanted = {"range": asked} if asked else {}
    answer = _ask(FileForPage(lecture, media_type="video/mp4"), **wanted)
    assert answer["status"] == status and answer["whole"]
    assert answer["body"] == content[start:end]
    assert answer["headers"]["content-length"] == str(len(answer["body"]))
    assert answer["headers"]["accept-ranges"] == "bytes"
    if status == 206:
        first = len(content) + start if start < 0 else start
        assert answer["headers"]["content-range"] == (
            f"bytes {first}-{first + len(answer['body']) - 1}/{len(content)}"
        )


def test_a_part_behind_the_end_is_refused(lecture):
    size = lecture.stat().st_size
    answer = _ask(FileForPage(lecture), range=f"bytes={size}-")
    assert (answer["status"], answer["body"]) == (416, b"")
    assert answer["headers"]["content-range"] == f"bytes */{size}"


def test_a_part_of_an_older_file_is_answered_with_the_new_one(lecture):
    tag = _ask(FileForPage(lecture), method="HEAD")
    assert (tag["body"], tag["headers"]["content-length"]) == (b"", str(lecture.stat().st_size))
    known = {"range": "bytes=5-9", "if_range": tag["headers"]["etag"]}
    assert _ask(FileForPage(lecture), **known)["status"] == 206
    lecture.write_bytes(b"0123456789 new")
    answer = _ask(FileForPage(lecture), **known)
    assert (answer["status"], answer["body"]) == (200, b"0123456789 new")


def test_nothing_is_read_for_a_page_that_is_gone(lecture):
    async def leave(answer, gone):
        gone.set()

    answer = _ask(FileForPage(lecture), on_part=leave)
    assert not answer["whole"]
    assert answer["parts"] <= 3
    assert len(answer["body"]) < lecture.stat().st_size / 2


def test_an_answer_ends_early_when_its_file_moves(lecture):
    new = lecture.with_name("new")
    new.write_bytes(b"new")

    async def replace(answer, gone):
        if answer["parts"] == 1:
            await asyncio.to_thread(_atomic_replace, new, lecture)

    answer = _ask(FileForPage(lecture), on_part=replace)
    # The browser notices that a part is missing, and asks again.
    assert (answer["parts"], answer["whole"]) == (1, False)
    assert _ask(FileForPage(lecture))["body"] == b"new"


def test_a_missing_file_and_work_afterwards(lecture):
    done = []
    answer = _ask(FileForPage(lecture, background=BackgroundTask(done.append, "done")))
    assert answer["whole"] and done == ["done"]
    lecture.unlink()
    assert _ask(FileForPage(lecture))["status"] == 404


# --- knowledge bases -------------------------------------------------------------


class Clock:
    """Time that passes only where the program waits."""

    now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    """The routes of the knowledge bases, with one base of two documents."""
    with mock.patch("deeptutor.services.config.load_config_with_main", return_value={}):
        from deeptutor.api.routers import knowledge
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    raw = tmp_path / "bases" / "生化" / "raw"
    raw.mkdir(parents=True)
    (raw / "讲义.pdf").write_bytes(b"%PDF-1.4 slides")
    (raw / "笔记.txt").write_text("notes", "utf-8")
    entry = {"path": "生化", "rag_provider": "llamaindex", "status": "ready"}
    (tmp_path / "bases" / "kb_config.json").write_text(
        json.dumps({"knowledge_bases": {"生化": entry}}), "utf-8"
    )
    monkeypatch.setattr(
        knowledge, "kb_manager", KnowledgeBaseManager(base_dir=str(tmp_path / "bases"))
    )
    monkeypatch.setattr(file_io, "time", Clock())
    return knowledge


def _move(shelf, name: str, folder: str):
    payload = shelf.MoveFilePayload(source=name, dest_folder=folder)
    return asyncio.run(shelf.move_kb_file("生化", payload))


def _documents(shelf) -> list[str]:
    raw = Path(shelf.kb_manager.base_dir) / "生化" / "raw"
    return sorted(path.relative_to(raw).as_posix() for path in raw.rglob("*") if path.is_file())


def test_a_document_on_show_is_moved_and_deleted(shelf, on_show):
    raw = Path(shelf.kb_manager.base_dir) / "生化" / "raw"
    on_show(raw / "讲义.pdf")
    assert _move(shelf, "讲义.pdf", "第一章")["path"] == "第一章/讲义.pdf"
    assert _documents(shelf) == ["笔记.txt", "第一章/讲义.pdf"]
    on_show(raw / "第一章" / "讲义.pdf")
    asyncio.run(shelf.delete_kb_file("生化", "第一章/讲义.pdf"))
    assert _documents(shelf) == ["笔记.txt"]


def test_a_document_that_another_program_has_open_stays_where_it_is(shelf):
    from fastapi import HTTPException

    raw = Path(shelf.kb_manager.base_dir) / "生化" / "raw"
    with (raw / "讲义.pdf").open("rb"):
        for change in (
            lambda: _move(shelf, "讲义.pdf", "第一章"),
            lambda: asyncio.run(shelf.delete_kb_file("生化", "讲义.pdf")),
        ):
            with pytest.raises(HTTPException) as told:
                change()
            assert told.value.status_code == 409
            assert told.value.detail == file_io.opened_elsewhere("讲义.pdf")
            assert _documents(shelf) == ["笔记.txt", "讲义.pdf"]
    _move(shelf, "讲义.pdf", "第一章")
    assert _documents(shelf) == ["笔记.txt", "第一章/讲义.pdf"]


def test_a_deleted_base_does_not_come_back(shelf):
    from fastapi import BackgroundTasks, HTTPException

    manager = shelf.kb_manager
    folder = Path(manager.base_dir) / "生化"

    def create():
        nothing = ("llamaindex", "", "", None, "", "")
        return asyncio.run(
            shelf._create_knowledge_base_owned(BackgroundTasks(), "生化", [], *nothing)
        )

    with (folder / "raw" / "讲义.pdf").open("rb"):
        asyncio.run(shelf.delete_knowledge_base("生化"))
        assert manager.list_knowledge_bases() == []
        assert _documents(shelf) == ["讲义.pdf"]
        with pytest.raises(HTTPException) as told:
            create()
        assert told.value.status_code == 409
        assert told.value.detail == file_io.opened_elsewhere("讲义.pdf")
        # A new start of the program does not take the folder for a base either.
        again = type(manager)(base_dir=manager.base_dir)
        assert again.list_knowledge_bases() == []
    assert manager.left_of_deleted("生化") is None
    assert not folder.exists()


def test_what_is_left_of_a_deleted_base_goes_later(shelf):
    from deeptutor.knowledge import manager as bases

    manager = shelf.kb_manager
    folder = Path(manager.base_dir) / "生化"
    with (folder / "raw" / "讲义.pdf").open("rb"):
        asyncio.run(shelf.delete_knowledge_base("生化"))
    for tried, stays in ((0, True), (2 * bases._DELETED_AGAIN_SECONDS, False)):
        mark = folder / bases._DELETED
        before = mark.stat().st_mtime - tried
        os.utime(mark, (before, before))
        assert type(manager)(base_dir=manager.base_dir).list_knowledge_bases() == []
        assert folder.exists() == stays


# --- readings --------------------------------------------------------------------


@pytest.fixture
def library(tmp_path, monkeypatch):
    """Readings with a lecture that waits for its words."""
    from deeptutor.reading import ingestion
    from deeptutor.reading.catalog_store import ReadingCatalogStore
    from deeptutor.reading.store import ReadingStore

    async def measure(_path):
        return 2.0, b""

    async def pieces(_path):
        return [(0.0, 2.0, b"sound")]

    async def listen(_sound, **_more):
        return "酶降低反应的活化能。"

    monkeypatch.setattr(ingestion, "_probe_media", measure)
    root = tmp_path / "reading"
    service = ingestion.ReadingIngestionService(
        ReadingStore(root), ReadingCatalogStore(root), media_chunker=pieces, transcriber=listen
    )
    source = tmp_path / "lecture.mp4"
    source.write_bytes(b"\0" * 300_000)
    service.lecture = asyncio.run(service.queue_media(source, filename="讲座.mp4")).material_id
    monkeypatch.setattr(file_io, "time", Clock())
    return service


def test_a_transcript_is_stored_while_the_lecture_is_on_show(library):
    shown = ShownFile(library.reading_store.raw_path(library.lecture))
    record = asyncio.run(library.process_media(library.lecture))
    assert (record.status, record.error_code) == ("ready", "")
    assert "活化能" in library.reading_store.unit_text(library.lecture, 1)
    assert shown.read(0, 1) == b""
    assert library.reading_store.raw_path(library.lecture).stat().st_size == 300_000


def test_a_transcript_that_cannot_be_stored_is_a_failure_and_can_be_repeated(library):
    with library.reading_store.raw_path(library.lecture).open("rb"):
        record = asyncio.run(library.process_media(library.lecture))
        assert (record.status, record.error_code) == ("failed", "media_transcription_failed")
    record = asyncio.run(library.process_media(library.lecture))
    assert record.status == "ready"
    assert "活化能" in library.reading_store.unit_text(library.lecture, 1)


def test_a_reading_on_show_is_deleted(library, monkeypatch, on_show):
    with mock.patch("deeptutor.services.config.load_config_with_main", return_value={}):
        from deeptutor.api.routers import reading
    from fastapi import HTTPException

    monkeypatch.setattr(reading, "_store", lambda: library.reading_store)
    monkeypatch.setattr(reading, "_catalog", lambda: library.catalog)
    monkeypatch.setattr(reading, "assert_learning_material_mutation", lambda _material: None)
    raw = library.reading_store.raw_path(library.lecture)
    with raw.open("rb"), pytest.raises(HTTPException) as told:
        asyncio.run(reading.delete_material(library.lecture))
    assert (told.value.status_code, told.value.detail) == (409, file_io.opened_elsewhere())
    assert raw.is_file() and library.catalog.get_material(library.lecture)

    on_show(raw)
    assert asyncio.run(reading.delete_material(library.lecture))["deleted"]
    assert library.catalog.get_material(library.lecture) is None
    assert not list(library.reading_store.root.glob("*" + library.lecture + "*"))


# --- files of a conversation, and the file library -------------------------------------


def test_the_files_of_a_conversation_are_deleted_while_they_are_on_show(tmp_path, on_show):
    from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore

    store = LocalDiskAttachmentStore(tmp_path / "attachments")
    for attachment in ("a1", "a2", "a3"):
        picture = {"session_id": "s", "attachment_id": attachment, "filename": "图.png"}
        asyncio.run(store.put(**picture, data=b"picture"))
        on_show(store.resolve_path(**picture))
    asyncio.run(store.delete_attachment("s", "a1"))
    left = sorted(path.name for path in store.root.rglob("*.png"))
    assert left == ["a2_图.png", "a3_图.png"]
    asyncio.run(store.delete_session("s"))
    assert not list(store.root.iterdir())


def test_one_open_file_does_not_keep_the_others_of_a_conversation(tmp_path, monkeypatch):
    from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore

    monkeypatch.setattr(file_io, "time", Clock())
    store = LocalDiskAttachmentStore(tmp_path / "attachments")
    for attachment in ("a1", "a2"):
        name = {"session_id": "s", "attachment_id": attachment, "filename": "报告.docx"}
        asyncio.run(store.put(**name, data=b"report"))
    held = store.resolve_path(session_id="s", attachment_id="a1", filename="报告.docx")
    with held.open("rb"):
        asyncio.run(store.delete_attachment("s", "a1"))
        assert held.exists()
        asyncio.run(store.delete_session("s"))
        assert [path.name for path in store.root.rglob("*") if path.is_file()] == [held.name]
    asyncio.run(store.delete_session("s"))
    assert not list(store.root.iterdir())


def test_a_file_of_the_library_is_deleted_while_it_is_on_show(tmp_path, on_show):
    from deeptutor.services.storage.file_library import FileLibraryStore

    store = FileLibraryStore(tmp_path / "library.db", tmp_path / "files")
    entry = asyncio.run(store.add_file(data=b"%PDF-1.4", filename="讲义.pdf"))
    (stored,) = store._root.iterdir()
    on_show(stored)
    assert asyncio.run(store.delete_file(entry["id"]))
    assert asyncio.run(store.hard_delete_file(entry["id"]))
    assert not list(store._root.iterdir())
