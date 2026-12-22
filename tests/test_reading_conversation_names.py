"""A reading group lists its conversations as the sidebar does."""
import asyncio

from deeptutor.api.routers import reading
from deeptutor.reading import ReadingCatalogStore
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
