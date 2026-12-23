"""What the lists of the reading library show: all of it, under its own names."""
import asyncio

from deeptutor.api.routers import reading
from deeptutor.reading import ReadingCatalogStore
from deeptutor.reading.store import ReadingStore
from deeptutor.services import session as session_package
from deeptutor.services.session.sqlite_store import SQLiteSessionStore


def test_both_lists_show_the_name_and_time_of_the_conversation_itself(monkeypatch, tmp_path):
    store = SQLiteSessionStore(tmp_path / "chat.db")
    catalog = ReadingCatalogStore(tmp_path)
    monkeypatch.setattr(reading, "_catalog", lambda: catalog)
    monkeypatch.setattr(session_package, "get_session_store", lambda: store)

    async def scenario():
        group = catalog.create_workspace("讲义").workspace_id
        for name in ("first", "second"):
            await store.create_session(session_id=name)
            catalog.attach_session(group, name, title="New conversation")
        await asyncio.sleep(0.01)
        # The name comes after the first answer, here in the older conversation.
        await store.update_session_title("first", "糖酵解在哪里")
        page = (await reading.get_workspace(group))["sessions"]
        listed = (await reading.list_reading_sessions(group))["sessions"]
        for sessions in (page, listed):
            assert [item["title"] for item in sessions] == ["糖酵解在哪里", "New conversation"]
            assert sessions[0]["updated_at"] > sessions[1]["updated_at"]
        assert listed[0]["linked_session_ids"] == []

    asyncio.run(scenario())


def test_the_older_files_and_groups_are_listed_too(monkeypatch, tmp_path):
    # The lists ended at the newest 200 files and 100 groups without a word.
    store = SQLiteSessionStore(tmp_path / "chat.db")
    catalog = ReadingCatalogStore(tmp_path)
    monkeypatch.setattr(reading, "_catalog", lambda: catalog)
    monkeypatch.setattr(reading, "_store", lambda: ReadingStore(tmp_path))
    monkeypatch.setattr(reading, "_material_allowed", lambda _material_id: True)
    monkeypatch.setattr(reading, "_assigned_material_ids", lambda: None)
    monkeypatch.setattr(session_package, "get_sqlite_session_store", lambda: store)
    for number in range(203):
        catalog.upsert_material(content_id=f"file{number}", filename=f"{number}.txt",
                                title=f"讲义 {number}", source_kind="file", status="ready")
    for number in range(103):
        catalog.create_workspace(f"第 {number} 组")

    async def scenario():
        library = await reading.list_library_materials(search="", status=None, library_filter="all")
        assert len(library["materials"]) == library["counts"]["all"] == 203
        assert library["materials"][-1]["title"] == "讲义 0"
        assert len((await reading.list_workspaces(search=""))["workspaces"]) == 103
        assert len((await reading.list_workspace_index())["collections"]) == 103

    asyncio.run(scenario())
    assert len(catalog.list_materials(limit=50, offset=200)) == 3
