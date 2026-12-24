"""Whoever waits for a tool server does not own its connecting (ADR 0024)."""
import asyncio
from pathlib import Path
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "upstream/DeepTutor")]

from deeptutor.services.mcp import manager as connecting  # noqa: E402
from deeptutor.services.mcp.config import MCPConfig, MCPServerConfig  # noqa: E402

SERVER = """
import os
from mcp.server.fastmcp import FastMCP
server = FastMCP("papers", log_level="ERROR")
@server.tool()
def search(query: str) -> str:
    if query == "end":
        os._exit(1)
    return "found " + query
server.run()
"""
SLOW_SERVER = "import time; time.sleep(1.5)" + SERVER
SILENT_SERVER = "import time; time.sleep(120)"


@pytest.fixture
def servers(monkeypatch):
    """The learner's servers, by name, each a small program of its own."""

    def configured(**programs):
        config = MCPConfig(servers={
            name: MCPServerConfig(command=sys.executable, args=["-c", program])
            for name, program in programs.items()
        })
        monkeypatch.setattr(connecting, "load_mcp_config", lambda: config)
        monkeypatch.setattr(connecting.MCPConnectionManager, "_register_adapters", lambda self, conn: None)
        monkeypatch.setattr(connecting.MCPConnectionManager, "_unregister_adapters", lambda self, conn: None)
        return connecting.MCPConnectionManager()

    return configured


def states(manager):
    return {row["name"]: row["status"] for row in manager.status()}


def test_a_question_that_is_stopped_does_not_cost_the_tools(servers):
    async def scenario():
        manager = servers(papers=SLOW_SERVER)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(manager.ensure_started(), 0.2)
        await manager.ensure_started()
        assert states(manager) == {"papers": "connected"}
        [tool] = manager.adapters_for()
        answer = await tool.execute(query="ATP")
        await manager.shutdown()
        assert (answer.success, answer.content) == (True, "found ATP")

    asyncio.run(scenario())


def test_a_server_that_ended_is_started_again(servers):
    async def scenario():
        manager = servers(papers=SERVER)
        await manager.ensure_started()
        [tool] = manager.adapters_for()
        assert "failed during the call" in (await tool.execute(query="end")).content
        assert (await tool.execute(query="ATP")).content == "found ATP", "in the same answer"
        assert (await tool.execute(query="end")).success is False
        await manager.ensure_started()
        assert states(manager) == {"papers": "connected"}, "and for the next question"

        # Its program has gone without a call: nothing was sent, so the call is made again.
        connection = manager._connections[(connecting.SHARED_OWNER, "papers")]
        await connection.session._write_stream.aclose()
        assert (await tool.execute(query="ADP")).content == "found ADP"
        await manager.shutdown()

    asyncio.run(scenario())


def test_servers_that_are_away_cost_a_question_one_short_wait(servers, monkeypatch):
    monkeypatch.setattr(connecting, "_FIRST_WAIT_S", 0.6)
    monkeypatch.setattr(connecting, "_RETRY_WAIT_S", 0.3)
    monkeypatch.setattr(connecting, "_OPENING_TIMEOUT_S", 1.0)

    async def waited(manager):
        begun = time.monotonic()
        await manager.ensure_started()
        return time.monotonic() - begun

    async def scenario():
        manager = servers(one=SILENT_SERVER, two=SILENT_SERVER, three=SILENT_SERVER)
        assert 0.5 < await waited(manager) < 1.0, "the first time all are waited for together"
        assert await waited(manager) < 0.2, "the next question goes on without them"
        programs = [conn.task for conn in manager._connections.values()]
        await asyncio.sleep(0.8)
        assert set(states(manager).values()) == {"error"}
        for conn in manager._connections.values():
            conn.retry_at = 0.0
        assert await waited(manager) < 0.8, "tried again side by side"
        await asyncio.wait(programs, timeout=10)
        assert all(task.done() for task in programs), "a program that never answered is not left behind"
        await manager.shutdown()
        assert len(asyncio.all_tasks()) == 1

    asyncio.run(scenario())
