"""What a tool of a connected server brings back, and what counts as a lookup (ADR 0024)."""
import asyncio
from pathlib import Path
import sys

from mcp import types
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "upstream/DeepTutor")]

from deeptutor.services.mcp.config import MCPServerConfig  # noqa: E402
from deeptutor.services.mcp.manager import (  # noqa: E402
    SHARED_OWNER,
    MCPConnectionManager,
    MCPToolAdapter,
    _ServerConnection,
)


def said(*parts, **fields):
    return types.CallToolResult(content=list(parts), **fields)


def words(text):
    return types.TextContent(type="text", text=text)


def ask(answer, connected=True):
    """The result of one call of a tool that answers with *answer*, or fails with it."""

    class Session:
        async def call_tool(self, _name, **_):
            if isinstance(answer, Exception):
                raise answer
            return answer

    manager = MCPConnectionManager()
    config = MCPServerConfig(command="papers")
    connection = _ServerConnection(name="papers", config=config, signature="")
    if connected:
        connection.session, connection.status = Session(), "connected"
    manager._connections[(SHARED_OWNER, "papers")] = connection
    tool = MCPToolAdapter(
        manager=manager,
        server_name="papers",
        original_name="search",
        description="",
        input_schema=None,
        tool_timeout=5,
    )
    return asyncio.run(tool.execute(query="酶"))


@pytest.mark.parametrize(
    ("answer", "connected", "told"),
    [
        (said(words("Rate limit reached"), isError=True), True, "Rate limit reached"),
        (asyncio.TimeoutError(), True, "timed out"),
        (ConnectionResetError("gone"), True, "failed"),
        (ValueError("bad query"), True, "bad query"),
        (said(words("never asked")), False, "not connected"),
    ],
)
def test_a_call_that_failed_is_no_lookup(answer, connected, told):
    result = ask(answer, connected)
    assert result.success is False
    assert told in result.content


def test_an_answer_is_one():
    result = ask(said(words("三篇论文"), words("第一篇：酶")))
    assert result.success is True
    assert result.content == "三篇论文\n第一篇：酶"


def test_data_without_words_is_passed_on():
    result = ask(said(structuredContent={"论文": ["酶"]}))
    assert (result.success, result.content) == (True, '{"论文": ["酶"]}')
    assert ask(said(words("一篇"), structuredContent={"n": 1})).content == "一篇"
    assert ask(said()).content == "(no output)"


def test_files_and_sound_are_named_and_not_spelled_out():
    def file(**inside):
        return types.EmbeddedResource(type="resource", resource=inside)

    result = ask(
        said(
            types.ImageContent(type="image", data="QUJD", mimeType="image/png"),
            types.AudioContent(type="audio", data="QUJD", mimeType="audio/wav"),
            file(uri="file:///a.pdf", blob="QUJD"),
            file(uri="file:///a.txt", text="全文"),
            types.ResourceLink(type="resource_link", uri="https://example.org/1", name="第一篇"),
        )
    )
    assert "QUJD" not in result.content
    assert result.content.splitlines() == [
        "[MCP image omitted]",
        "[MCP audio omitted]",
        "[MCP file omitted: file:///a.pdf]",
        "全文",
        "[MCP resource: 第一篇 (https://example.org/1)]",
    ]
