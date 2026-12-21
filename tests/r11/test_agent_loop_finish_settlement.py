"""The native agent loop settles an unmet capability requirement instead of failing.

A finish the guard still rejects after its one redirect used to end the turn
with "The model did not complete the required interactive step. Please retry
the turn." Now the loop first asks the capability to settle it (mastery poses
the missing card server-side); only a capability that cannot settle keeps the
old reject.

The loop module imports provider SDKs that are not installed in this test
environment. Only modules that are genuinely missing are stubbed, only for the
import, and they are removed again afterwards.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))


class _Stub(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = type(name, (Exception,), {})
        setattr(self, name, value)
        return value


def _import_agent_loop():
    before = set(sys.modules)
    stubbed: list[str] = []
    if importlib.util.find_spec("pydantic_settings") is None:
        import pydantic

        shim = types.ModuleType("pydantic_settings")

        class BaseSettings(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(extra="ignore")

        shim.BaseSettings = BaseSettings
        shim.SettingsConfigDict = lambda **_: pydantic.ConfigDict(extra="ignore")
        sys.modules["pydantic_settings"] = shim
        stubbed.append("pydantic_settings")
    try:
        for _ in range(20):
            try:
                return importlib.import_module("deeptutor.agents.loop.agent_loop")
            except ModuleNotFoundError as exc:
                name = (exc.name or "").split(".")[0]
                if not name or name.startswith("deeptutor") or name in stubbed:
                    raise
                sys.modules[name] = _Stub(name)
                stubbed.append(name)
                for key in [k for k in sys.modules if k.startswith("deeptutor.agents")]:
                    del sys.modules[key]
        raise ImportError("agent_loop dependencies could not be stubbed")
    finally:
        # Leave no trace for other test modules: neither the stubs nor any
        # module that was imported against them.
        for name in set(sys.modules) - before:
            sys.modules.pop(name, None)


agent_loop = _import_agent_loop()


class _Stream:
    def __init__(self):
        self.progress_calls: list[tuple[str, dict]] = []

    async def progress(self, content, **kwargs):
        self.progress_calls.append((content, kwargs.get("metadata") or {}))

    async def content(self, *args, **kwargs):
        return None


def _make_loop(*, finish_instructions, settle_result):
    settle_calls: list[int] = []
    guard = list(finish_instructions)

    def finish_instruction(context, final_text):
        return guard.pop(0) if guard else ""

    async def settle(context):
        settle_calls.append(1)
        return settle_result

    pipeline = SimpleNamespace(
        effective_max_rounds=lambda context: 8,
        _t=lambda key, default="", **_: default,
        loop_max_tokens=4096,
        initial_tool_choice=None,
        _capability_buffers_visible_output=lambda context: False,
        _capability_finish_instruction=finish_instruction,
        _capability_settle_finish=settle,
        _capability_final_text_override=lambda context, text: None,
    )
    loop = object.__new__(agent_loop.AgentLoop)
    loop.pipeline = pipeline
    loop.context = SimpleNamespace()
    loop.stream = _Stream()
    loop.source = "test"
    loop.stage = "responding"
    loop.tool_schemas = []
    loop._transient_model_messages = []
    loop._clean = lambda text: str(text or "").strip()
    replies = iter(["First prose reply.", "Second prose reply."])

    async def call_llm(**kwargs):
        return agent_loop.LLMCallResult(text=next(replies), visible_text="")

    loop._call_llm = call_llm
    return loop, settle_calls


def _run(loop):
    return asyncio.run(
        loop._run_loop(
            messages=[{"role": "user", "content": "Quiz me."}],
            state=agent_loop.AgentLoopState(),
            checkpoint_boundary=1,
        )
    )


class FinishSettlementLoopTests(unittest.TestCase):
    def test_settled_requirement_keeps_the_answer(self):
        loop, settle_calls = _make_loop(
            finish_instructions=["Pose the card.", "Pose the card."], settle_result=True
        )
        outcome = _run(loop)
        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.final_text, "Second prose reply.")
        self.assertEqual(len(settle_calls), 1)
        notices = [content for content, _ in loop.stream.progress_calls]
        self.assertFalse(any("Please retry" in text for text in notices))

    def test_unsettled_requirement_keeps_the_legacy_reject(self):
        loop, _ = _make_loop(
            finish_instructions=["Pose the card.", "Pose the card."], settle_result=False
        )
        outcome = _run(loop)
        self.assertFalse(outcome.completed)

    def test_ordinary_finish_still_offers_settlement(self):
        loop, settle_calls = _make_loop(finish_instructions=[""], settle_result=False)
        outcome = _run(loop)
        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.final_text, "First prose reply.")
        self.assertEqual(len(settle_calls), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
