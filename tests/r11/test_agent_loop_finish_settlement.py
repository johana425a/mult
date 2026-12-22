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


def _import_agent_loop(module="deeptutor.agents.loop.agent_loop"):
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
                return importlib.import_module(module)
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
try:
    pipeline_module = _import_agent_loop("deeptutor.agents.loop.pipeline")
except Exception:  # pragma: no cover - environment without the pipeline deps
    pipeline_module = None


class _Stream:
    def __init__(self):
        self.progress_calls: list[tuple[str, dict]] = []
        self.tool_events: list[tuple[str, str, dict]] = []

    async def tool_call(self, name, args, **kwargs):
        self.tool_events.append(("call", name, kwargs.get("metadata") or {}))

    async def tool_result(self, name, result, **kwargs):
        self.tool_events.append(("result", name, kwargs.get("metadata") or {}))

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


class EvidenceLoopTests(unittest.TestCase):
    """ADR 0024 in mastery's native loop: a claimed lookup needs a tool that made it."""

    CLAIM = "I have verified this against the textbook. Km is 5."

    def _loop(self, *replies, finish_instructions=(), question="What is Km?", override=None):
        loop, _ = _make_loop(finish_instructions=list(finish_instructions), settle_result=True)
        loop.context = SimpleNamespace(
            user_message=question, metadata={}, attachments=[], language="en", session_id=""
        )
        queue = iter(replies)
        self.sent: list[list[dict]] = []
        self.shown: list[str] = []

        async def call_llm(**kwargs):
            self.sent.append([dict(row) for row in kwargs.get("messages") or []])
            reply = next(queue)
            if isinstance(reply, str):
                return agent_loop.LLMCallResult(text=reply, visible_text=reply)
            return reply

        async def show(stream, text):
            self.shown.append(text)

        loop._call_llm = call_llm
        loop.pipeline._emit_protocol_fallback_final_response = show
        loop.pipeline._capability_final_text_override = lambda context, text: override
        loop.context.capability_output = SimpleNamespace(answer_published=False)
        return loop

    def _run(self, loop, **state):
        return asyncio.run(
            loop._run_loop(
                messages=[{"role": "user", "content": "What is Km?"}],
                state=agent_loop.AgentLoopState(**state),
                checkpoint_boundary=1,
            )
        )

    def test_an_unsupported_claim_is_withdrawn_once(self):
        outcome = self._run(self._loop(self.CLAIM, "From general knowledge, Km is about 5."))
        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.final_text, "From general knowledge, Km is about 5.")
        self.assertEqual(self.shown, [])
        self.assertIn("no lookup or file read succeeded", str(self.sent[1][-1]))

    def test_a_repeated_claim_is_labelled(self):
        outcome = self._run(self._loop(self.CLAIM, self.CLAIM))
        self.assertTrue(outcome.completed)
        self.assertEqual(len(self.sent), 2, "only one correction round")
        self.assertTrue(outcome.final_text.startswith(self.CLAIM))
        self.assertGreater(len(outcome.final_text), len(self.CLAIM))
        self.assertEqual(outcome.final_text, self.CLAIM + self.shown[0])

    def test_a_failed_search_that_the_answer_hides_is_named_without_another_round(self):
        from integration import evidence_guard

        outcome = self._run(self._loop("Km is 5."), evidence=set(evidence_guard.tried_in_vain("web_search")))
        self.assertEqual(len(self.sent), 1, "looking again would fail again")
        self.assertTrue(outcome.final_text.startswith("Km is 5.\n\n(Not verified: the web lookup failed"))

    def test_evidence_and_supplied_source_support_the_claim(self):
        for state in ({"evidence": {"any", "material"}}, {"source_supplied": True}):
            with self.subTest(state=state):
                outcome = self._run(self._loop("According to the textbook, Km is 5."), **state)
                self.assertEqual(outcome.final_text, "According to the textbook, Km is 5.")
                self.assertEqual(len(self.sent), 1)

    def test_the_capability_keeps_its_own_redirect(self):
        # The evidence round comes first; the missing card is still asked for after it.
        outcome = self._run(
            self._loop(self.CLAIM, "Km is 5.", "Km is 5. Card posed.",
                       finish_instructions=["", "Pose the card.", ""])
        )
        self.assertEqual(outcome.final_text, "Km is 5. Card posed.")
        self.assertIn("Pose the card.", str(self.sent[2][-1]))

    def test_an_override_keeps_the_note(self):
        outcome = self._run(self._loop(self.CLAIM, self.CLAIM, override="Km is 5, verified."))
        self.assertTrue(outcome.final_text.startswith("Km is 5, verified.\n\n"))
        self.assertEqual(self.shown, [outcome.final_text])

    def test_a_lesson_brief_with_excerpts_counts_as_supplied(self):
        def supplied(brief="", attachments=()):
            return agent_loop._source_in_prompt(
                SimpleNamespace(metadata={"mastery_lesson_brief": brief}, attachments=list(attachments))
            )

        self.assertTrue(supplied("[excerpt 1] Km = 5"))
        self.assertTrue(supplied(attachments=[SimpleNamespace(type="image")]))
        self.assertFalse(supplied("Objective: Km"))


class SettledCardDeliveryTests(unittest.TestCase):
    def test_native_loop_publishes_the_settled_card_once(self):
        deliver = getattr(getattr(pipeline_module, "AgenticLoopPipeline", None), "_deliver_settled_cards", None)
        if deliver is None:
            self.skipTest("pipeline module not importable here")
        card = {"tool_name": "mastery_quiz", "content": "Q", "metadata": {"mastery_quiz": {"question_id": "q1"}}}
        context = SimpleNamespace(metadata={"_settled_cards": [card]}, session_id="s1")
        stream = _Stream()
        fake = SimpleNamespace(event_source="test")
        asyncio.run(deliver(fake, context, stream))
        asyncio.run(deliver(fake, context, stream))
        kinds = [kind for kind, _, _ in stream.tool_events]
        self.assertEqual(kinds, ["call", "result"])
        self.assertEqual(stream.tool_events[1][2]["tool_metadata"], card["metadata"])
        self.assertNotIn("_settled_cards", context.metadata)

    def test_loop_settlement_delivers_queued_cards(self):
        loop, _ = _make_loop(finish_instructions=["Pose the card.", "Pose the card."], settle_result=True)
        delivered = []

        async def deliver(context, stream):
            delivered.append(context)

        loop.pipeline._deliver_settled_cards = deliver
        outcome = _run(loop)
        self.assertTrue(outcome.completed)
        self.assertTrue(delivered)


if __name__ == "__main__":
    unittest.main(verbosity=2)
