"""A damaged database is replaced by one with everything that can still be read (ADR 0025)."""
from __future__ import annotations

import asyncio
from contextlib import closing, suppress
import json
from pathlib import Path
import sqlite3

import pytest

from deeptutor.learning.storage import LearningStore
from deeptutor.services import database_rescue
from deeptutor.services.session import sqlite_store
from integration import database_rescue as rescue

PAGE = 4096


@pytest.fixture(autouse=True)
def reports(tmp_path, monkeypatch):
    path = tmp_path / "state" / "rescued-files.json"
    monkeypatch.setattr(database_rescue, "_own_reports", lambda: path)
    monkeypatch.delenv("DEEPSTEAM_STATE_ROOT", raising=False)
    monkeypatch.setattr(rescue, "_seen", {})
    monkeypatch.setattr(sqlite_store, "_instances", {})
    return path


@pytest.fixture
def database(tmp_path):
    """Forty conversations of ten messages, as an app that was closed leaves them."""
    path = tmp_path / "用户 数据" / "chat_history.db"

    async def fill():
        store = sqlite_store._store_at(path)
        for number in range(40):
            await store.create_session(f"对话 {number}", session_id=f"s{number:02d}")
            await store.update_session_preferences(f"s{number:02d}", {"workspace_id": "ws_home"})
            before = None
            for turn in range(10):
                before = await store.add_message(
                    f"s{number:02d}", "user" if turn % 2 == 0 else "assistant",
                    f"[{number:02d}-{turn}] " + "线粒体产生 ATP。" * 60, parent_message_id=before)

    asyncio.run(fill())
    sqlite_store._instances.clear()
    return path


def damage(path: Path, needle: str):
    """Make one page unreadable: the one that holds this text."""
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    data = bytearray(path.read_bytes())
    at = data.index(needle.encode())
    data[at // PAGE * PAGE:(at // PAGE + 1) * PAGE] = bytes(PAGE)
    path.write_bytes(data)


def messages(path: Path, session: str) -> list[str]:
    found = asyncio.run(sqlite_store._store_at(path).get_session_with_messages(session))
    return [item["content"][:6] for item in found["messages"]] if found else []


def kept_copies(path: Path) -> list[Path]:
    return [item for item in path.parent.iterdir() if ".damaged-" in item.name]


def test_only_what_lies_on_the_damaged_page_is_lost(database):
    whole = {number: messages(database, f"s{number:02d}") for number in range(40)}
    sqlite_store._instances.clear()
    damage(database, "[20-5]")
    before = database.read_bytes()

    messages(database, "s20")

    after = {number: messages(database, f"s{number:02d}") for number in range(40)}
    lost = sum(len(whole[number]) - len(after[number]) for number in range(40))
    assert 1 <= lost <= 4 and all(after[number] == whole[number] for number in range(40) if number not in (19, 20, 21))
    copy, = kept_copies(database)
    assert len(copy.read_bytes()) == len(before) and bytes(PAGE) in copy.read_bytes()
    report, = database_rescue.rescued_files()
    assert (report["what"], report["kept"], report["saved"]["messages"]) == ("conversations", str(copy), 400 - lost)
    # New messages do not take the numbers of lost ones.
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'messages'").fetchone()[0] == 400


def test_a_conversation_goes_on_behind_the_gap(database):
    """The page follows each message to the one before it."""
    damage(database, "[20-5]")
    messages(database, "s20")
    with closing(sqlite3.connect(database)) as conn:
        rows = dict(conn.execute("SELECT id, parent_message_id FROM messages WHERE session_id = 's20'").fetchall())
    at, path = max(rows), []
    while at is not None:
        path.append(at)
        at = rows[at]
    assert sorted(path) == sorted(rows)


def test_a_conversation_whose_name_is_lost_gets_one_from_its_first_question(database):
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("UPDATE sessions SET title = title || ?", ("长" * 200,))
    damage(database, "对话 39长")
    sessions = asyncio.run(sqlite_store._store_at(database).list_sessions(limit=100))
    assert len(sessions) == 40
    renamed = [item for item in sessions if item["title"].startswith("[")]
    assert 0 < len(renamed) < 20 and all(item["preferences"].get("workspace_id") == "ws_home" for item in sessions)
    assert messages(database, "s39")[0] == "[39-0]"


@pytest.mark.parametrize("how", ["first page", "zeros", "text"])
def test_the_app_starts_also_when_nothing_can_be_read(database, how):
    size = database.stat().st_size
    data = {"first page": bytes(PAGE) + database.read_bytes()[PAGE:], "zeros": bytes(size), "text": b"<html>sign in</html>" * 300}[how]
    database.write_bytes(data)
    store = sqlite_store._store_at(database)
    assert asyncio.run(store.list_sessions()) == []
    asyncio.run(store.create_session("新的对话"))
    assert kept_copies(database)[0].read_bytes() == data
    assert database_rescue.rescued_files()[0]["saved"] == {}


def test_a_file_without_its_end_gives_back_its_beginning(database):
    whole = database.read_bytes()
    database.write_bytes(whole[:len(whole) // 2 // PAGE * PAGE])
    sessions = asyncio.run(sqlite_store._store_at(database).list_sessions(limit=100))
    saved = database_rescue.rescued_files()[0]["saved"]
    assert len(sessions) == 40 and 100 < saved["messages"] < 400


def test_a_running_answer_goes_on(database):
    """It keeps a connection open, which nobody can replace the file under on Windows."""
    async def answer():
        store = sqlite_store._store_at(database)
        async with store.kept_open():
            damage(database, "[20-5]")
            assert len((await store.get_session_with_messages("s20"))["messages"]) >= 6
            await store.add_message("s20", "assistant", "[ende]")
        assert not store._kept_open
    asyncio.run(answer())
    assert messages(database, "s20")[-1] == "[ende]"


def test_a_sound_file_is_not_replaced(database):
    error = sqlite3.DatabaseError("database disk image is malformed")
    error.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
    with pytest.raises(sqlite3.DatabaseError), database_rescue.noticing_damage(database):
        raise error
    assert len(messages(database, "s03")) == 10
    assert not kept_copies(database) and not database_rescue.is_waiting(database)


def test_what_can_be_read_stays_in_use_while_the_file_cannot_be_replaced(database, monkeypatch):
    """On Windows a running answer keeps the file open."""
    damage(database, "[20-5]")
    def held(source, target):
        raise PermissionError(13, "The process cannot access the file")
    with monkeypatch.context() as patch:
        patch.setattr(rescue, "_replace", held)
        with pytest.raises(sqlite3.DatabaseError):
            messages(database, "s20")
        assert len(messages(database, "s03")) == 10
        assert not kept_copies(database), "a copy for every attempt would fill the disk"
        assert not database_rescue.is_waiting(database)
    monkeypatch.setitem(rescue._seen, str(database), 0.0)
    assert len(messages(database, "s20")) >= 6


def test_an_index_costs_nothing(database):
    whole = {number: messages(database, f"s{number:02d}") for number in range(40)}
    sqlite_store._instances.clear()
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        root = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'idx_messages_session_created'").fetchone()[0]
    data = bytearray(database.read_bytes())
    data[(root - 1) * PAGE:root * PAGE] = bytes(PAGE)
    database.write_bytes(data)
    # It is met when something is written, and the message is not lost.
    asyncio.run(sqlite_store._store_at(database).add_message("s01", "user", "[neu ]"))
    whole[1].append("[neu ]")
    assert {number: messages(database, f"s{number:02d}") for number in range(40)} == whole
    assert database_rescue.rescued_files()[0]["gaps"] == 0


def test_the_learning_progress_opens_again(tmp_path):
    from deeptutor.learning.models import LearningProgress
    store = LearningStore(tmp_path / "learning")
    store.save(LearningProgress(book_id="cell"))
    path = store.db_path
    path.write_bytes(bytes(path.stat().st_size))
    for name in ("-wal", "-shm"):
        path.with_name(path.name + name).unlink(missing_ok=True)
    again = LearningStore(tmp_path / "learning")
    assert again.load("cell") is None
    again.save(LearningProgress(book_id="cell"))
    assert again.load("cell") is not None
    assert database_rescue.rescued_files()[0]["what"] == "learning"


def test_the_learner_reads_about_it_once(database, reports):
    database.write_bytes(bytes(PAGE))
    sqlite_store._store_at(database)
    entry, = database_rescue.rescued_files()
    database_rescue.forget_rescued_files([entry["kept"]])
    assert database_rescue.rescued_files() == []
    assert Path(entry["kept"]).exists()
    reports.write_text("{", encoding="utf-8")
    assert database_rescue.rescued_files() == []


def test_a_place_that_the_disk_cannot_read_is_left_out(tmp_path, monkeypatch):
    source = tmp_path / "file"
    source.write_bytes(b"a" * PAGE * 3 + b"b" * 100)
    real = open

    class Faulty:
        def __init__(self, file):
            self.file = file
        def __enter__(self):
            return self
        def __exit__(self, *_):
            self.file.close()
        def seek(self, place):
            self.place = place
            self.file.seek(place)
        def read(self, size):
            if self.place <= PAGE < self.place + size:
                raise OSError(5, "Input/output error")
            return self.file.read(size)

    monkeypatch.setattr(rescue, "open", lambda path, mode, **more: Faulty(real(path, mode, **more)) if mode == "rb" else real(path, mode), raising=False)
    rescue._copy_file(source, tmp_path / "copy")
    assert (tmp_path / "copy").read_bytes() == b"a" * PAGE + bytes(PAGE) + b"a" * PAGE + b"b" * 100


def test_the_reports_are_plain_data(database, reports):
    database.write_bytes(bytes(PAGE))
    sqlite_store._store_at(database)
    assert json.loads(reports.read_text(encoding="utf-8"))["files"][0]["what"] == "conversations"


def wreck(path: Path, table: str | None = None):
    """Nothing can be read any more, or nothing of one table."""
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        root = table and conn.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
    data = bytearray(path.read_bytes())
    start, end = ((root - 1) * PAGE, root * PAGE) if root else (0, len(data))
    data[start:end] = bytes(end - start)
    path.write_bytes(data)


def test_the_gateway_answers_again_after_one_refused_request(tmp_path, monkeypatch):
    """Every question asks it for the model connection."""
    from portal.storage import Store
    store = Store(tmp_path / "data")
    store.save_harness_state({"model": "fixture"}, "current")
    store.insert("lessons", {"id": "lesson_1", "title": "线粒体"})
    wreck(store.path, "lessons")
    with pytest.raises(sqlite3.DatabaseError):
        store.list("lessons")
    assert store.harness_state("current") == {"model": "fixture"}
    store.insert("lessons", {"id": "lesson_2", "title": "叶绿体"})
    assert [item["id"] for item in store.list("lessons")] == ["lesson_2"]

    monkeypatch.setenv("DEEPSTEAM_STATE_ROOT", str(tmp_path))
    entry, = database_rescue.rescued_files()
    assert entry["what"] == "classroom" and entry["saved"]["harness_state"] == 1
    database_rescue.forget_rescued_files([entry["kept"]])
    assert database_rescue.rescued_files() == []


def test_the_gateway_starts_with_a_file_that_cannot_be_read(tmp_path):
    from portal.storage import Store
    wreck(Store(tmp_path / "data").path)
    store = Store(tmp_path / "data")
    assert store.list("lessons") == [] and store.settings()
    assert rescue.reports(tmp_path / "data" / rescue.REPORTS)[0]["what"] == "classroom"


def test_documents_are_read_again_when_their_records_are_lost(tmp_path):
    """Both files hold only what can be made again, so nobody needs to read about it."""
    from integration.document_jobs import DocumentJobs
    from integration.workspace_document_inventory import InventoryStore
    folder = tmp_path / "资料"
    folder.mkdir()
    (folder / "a.txt").write_text("线粒体", encoding="utf-8")
    jobs, lists = DocumentJobs(test_root=tmp_path / "state"), InventoryStore(tmp_path / "state")
    lists.page(folder, {})
    for owner, read in ((jobs, lambda: jobs.submit(folder, {"path": "a.txt"})), (lists, lambda: lists.page(folder, {}))):
        wreck(owner.database)
        with suppress(sqlite3.DatabaseError):
            read()  # One request may be refused.
        assert read()
        assert kept_copies(owner.database)
    assert not list(tmp_path.rglob(rescue.REPORTS))


def test_the_reading_list_and_the_record_of_usage_open_again(tmp_path):
    from deeptutor.reading.catalog_store import ReadingCatalogStore
    from deeptutor.services.llm import usage_ledger
    catalog = ReadingCatalogStore(tmp_path / "reading")
    wreck(catalog.db_path)
    with pytest.raises(sqlite3.DatabaseError):
        catalog.list_materials()
    assert not catalog.list_materials()

    ledger = tmp_path / "usage.sqlite3"
    usage_ledger.record_call(ledger, {"call_id": "a"}, started_at=1.0)
    wreck(ledger)
    usage_ledger.record_call(ledger, {"call_id": "b"}, started_at=2.0)
    with closing(sqlite3.connect(ledger)) as conn:
        assert conn.execute("SELECT call_id FROM llm_calls").fetchall() == [("b",)], "the record that met it is kept"
    assert [entry["what"] for entry in database_rescue.rescued_files()] == ["reading", "usage"]


def test_a_question_goes_on_when_the_tasks_are_damaged(tmp_path):
    """Every question reads the tasks of its conversation."""
    from deeptutor.services.task_board import CreateCard, TaskBoardStore
    board = TaskBoardStore(tmp_path / "tasks.sqlite")
    board.create(CreateCard(title="复习线粒体"))
    wreck(board.path, "cards")
    assert board.context_text("", "s1") == ""
    board.create(CreateCard(title="复习叶绿体"))
    assert [card.title for card in board.read().cards] == ["复习叶绿体"]
    assert database_rescue.rescued_files()[0]["what"] == "tasks"


def test_a_picture_is_taken_when_the_record_of_picture_checks_is_lost(tmp_path):
    from types import SimpleNamespace
    from integration.model_image_verification import ImageVerificationRegistry
    registry = ImageVerificationRegistry(tmp_path)
    config, snapshot = SimpleNamespace(model="m", binding="openai"), {"model": "m", "capabilities": {"vision": True}}
    assert registry.record(config, snapshot, True)["verified"]
    wreck(registry.path)
    assert registry.status(config, snapshot)["supported"]


def test_what_another_process_has_put_in_place_stays(database, monkeypatch):
    damage(database, "[20-5]")
    copy = rescue._copy_readable

    def meanwhile(damaged, fresh, mend):
        found = copy(damaged, fresh, mend)
        database.write_bytes(fresh.read_bytes())
        return found

    monkeypatch.setattr(rescue, "_copy_readable", meanwhile)
    assert len(messages(database, "s03")) == 10
    messages(database, "s20")
    assert not kept_copies(database) and not list(database.parent.glob("*.rescued-*"))


def test_what_an_interrupted_attempt_left_behind_goes(database):
    import os
    left, busy = (database.with_name(f"{database.name}.rescued-{number}") for number in (1, 2))
    left.write_bytes(b"x")
    busy.write_bytes(b"x")
    os.utime(left, (0, 0))
    database.write_bytes(bytes(PAGE))
    sqlite_store._store_at(database)
    assert not left.exists() and busy.exists()


@pytest.mark.parametrize("damaged", [b"", bytes(600), b'{"services": {"llm": {"pro'])
def test_models_and_keys_come_back_from_their_copy(tmp_path, damaged):
    """Without them every question ends with "no model", and nobody else has the keys."""
    from deeptutor.services.config.model_catalog import ModelCatalogService
    catalog = ModelCatalogService(tmp_path / "model_catalog.json")
    profile = {"id": "p", "name": "p", "binding": "openai", "base_url": "https://example.com/v1", "api_key": "k", "models": []}
    catalog.update(lambda value: value["services"]["llm"]["profiles"].append(profile))
    catalog.path.write_bytes(damaged)
    found = ModelCatalogService(catalog.path).load()
    assert [item["api_key"] for item in found["services"]["llm"]["profiles"]] == ["k"]
    assert json.loads(catalog.path.read_text(encoding="utf-8"))["services"]["llm"]["profiles"]
    assert [item.read_bytes() for item in kept_copies(catalog.path)] == ([damaged] if damaged else [])
    assert database_rescue.rescued_files() == []


def test_the_learner_reads_when_models_and_keys_are_lost(tmp_path):
    from deeptutor.services.config.model_catalog import ModelCatalogService
    catalog = ModelCatalogService(tmp_path / "model_catalog.json")
    catalog.load()
    catalog.path.write_bytes(bytes(600))
    catalog._copy.write_bytes(bytes(600))
    assert catalog.load()["services"]["llm"]["profiles"] == []
    entry, = database_rescue.rescued_files()
    assert entry["what"] == "models" and Path(entry["kept"]).read_bytes() == bytes(600)
    # It is told once, and what is saved next has a copy again.
    catalog.load()
    assert len(database_rescue.rescued_files()) == 1 and json.loads(catalog._copy.read_text(encoding="utf-8"))


def test_models_are_saved_also_when_the_copy_cannot_be(tmp_path):
    from deeptutor.services.config.model_catalog import ModelCatalogService
    catalog = ModelCatalogService(tmp_path / "model_catalog.json")
    catalog._copy.mkdir(parents=True)
    catalog.update(lambda value: value["services"]["llm"].update(marker=1))
    assert json.loads(catalog.path.read_text(encoding="utf-8"))["services"]["llm"]["marker"] == 1
