"""The chat store answers a second event loop while the first one is busy."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from deeptutor.learning import topic_materials
from deeptutor.services.session.sqlite_store import SQLiteSessionStore


@pytest.fixture
def store(tmp_path: Path) -> SQLiteSessionStore:
    return SQLiteSessionStore(db_path=tmp_path / "chat_history.db")


async def _while_busy(store: SQLiteSessionStore, session_id: str, work):
    """Run *work* while the page's own loop keeps asking the store."""
    done = False

    async def ask_on() -> None:
        while not done:
            await asyncio.gather(*(store.get_session(session_id) for _ in range(4)))

    asking = asyncio.create_task(ask_on())
    await asyncio.sleep(0.05)
    try:
        return await work()
    finally:
        done = True
        await asking


def test_a_worker_thread_with_its_own_loop_reads_a_chat(store: SQLiteSessionStore) -> None:
    async def scenario() -> list[str]:
        session = await store.create_session(title="第 2 题怎么算？")

        def read() -> str:
            return asyncio.run(store.get_session(session["id"]))["title"]

        async def work() -> list[str]:
            return [await asyncio.to_thread(read) for _ in range(10)]

        return await _while_busy(store, session["id"], work)

    assert asyncio.run(scenario()) == ["第 2 题怎么算？"] * 10


def test_a_chosen_chat_stays_readable_material_during_a_turn(
    store: SQLiteSessionStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(topic_materials, "_session_store", lambda: store)

    async def scenario() -> list[topic_materials.TopicMaterial]:
        session = await store.create_session(title="第 2 题怎么算？")
        await store.add_message(session["id"], "user", "表观 Km 怎么算？")
        await store.add_message(session["id"], "assistant", "表观 Km 约 30 mmol/L。")

        async def work() -> list[topic_materials.TopicMaterial]:
            return [
                await asyncio.to_thread(
                    topic_materials._load_chat_material, session["id"], "聊天", 10_000
                )
                for _ in range(10)
            ]

        return await _while_busy(store, session["id"], work)

    materials = asyncio.run(scenario())
    assert [material.available for material in materials] == [True] * 10
    assert all("30 mmol/L" in material.full_text for material in materials)


def test_calls_of_one_loop_still_wait_for_each_other(store: SQLiteSessionStore) -> None:
    running = 0
    most = 0

    def step() -> None:
        nonlocal running, most
        running += 1
        most = max(most, running)
        running -= 1

    async def scenario() -> None:
        await asyncio.gather(*(store._run(step) for _ in range(20)))

    asyncio.run(scenario())
    assert most == 1
    assert len(store._locks) <= 1
