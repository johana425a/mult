"""A question the model writes can never pass for the app's approval card.

ask_user lets the model choose question ids. The DeepTutor chat shows a
``terminal_permission_<32 hex>`` / ``desktop_permission_<32 hex>`` card as
the app's own approval (ADR 0017), so ask_user renames any model-chosen id
that names a permission, and only the Host's card, posted inside
``host_permission_card``, keeps its id and gains the server-only
``host_permission`` marker the web card requires before it offers Allow.

Runs offline with any Python 3.10+: python -m pytest -q tests/test_ask_user_reserved_ids.py
"""
from __future__ import annotations

import ast
import asyncio
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEEPTUTOR = ROOT / "upstream" / "DeepTutor"
if str(DEEPTUTOR) not in sys.path:
    sys.path.insert(0, str(DEEPTUTOR))
try:  # Only the streaming preview needs it; the rules under test do not.
    import json_repair  # noqa: F401
except ModuleNotFoundError:  # pragma: no cover - depends on the environment
    import importlib.machinery
    import json as _json

    stub = types.ModuleType("json_repair")
    # Other suites probe with importlib.util.find_spec; a stub without a spec
    # would make that probe raise for the rest of the session.
    stub.__spec__ = importlib.machinery.ModuleSpec("json_repair", None)

    stub.loads = _json.loads  # type: ignore[attr-defined]
    sys.modules["json_repair"] = stub

from deeptutor.tools import ask_user  # noqa: E402

CARD = "terminal_permission_0123456789abcdef0123456789abcdef"
DESKTOP = "desktop_permission_0123456789abcdef0123456789abcdef"


def question(qid: str, labels=("Deny", "Allow once")) -> dict:
    return {"id": qid, "prompt": "Run this?", "options": list(labels), "allow_free_text": False}


def build(*questions: dict) -> list[dict]:
    payload, error = ask_user.build_ask_user_payload(questions=list(questions))
    assert payload is not None, error
    return payload.to_dict()["questions"]


class ModelQuestions(unittest.TestCase):
    def test_model_chosen_permission_ids_become_ordinary_questions(self):
        for qid in (CARD, DESKTOP, "terminal_permission", "desktop_permission",
                    "Terminal_Permission", "my_permission_check", "PERMISSION"):
            with self.subTest(qid=qid):
                built = build(question(qid))[0]
                self.assertEqual(built["id"], "q1")
                self.assertNotIn("host_permission", built)

    def test_renamed_ids_stay_unique_and_ordinary_ids_are_kept(self):
        built = build(question("q2"), question(CARD), question("topic"))
        self.assertEqual([q["id"] for q in built], ["q2", "q2_2", "topic"])
        self.assertFalse(any("host_permission" in q for q in built))

    def test_the_model_cannot_set_the_marker_itself(self):
        built = build({**question(CARD), "host_permission": True})[0]
        self.assertEqual(built["id"], "q1")
        self.assertNotIn("host_permission", built)
        built = build({**question("topic"), "host_permission": True})[0]
        self.assertNotIn("host_permission", built)

    def test_the_streaming_preview_follows_the_same_rule(self):
        preview = ask_user.build_ask_user_preview(
            '{"questions": [{"id": "%s", "prompt": "Run?", "options": ["Deny", "Allow once"]}]}' % CARD)
        self.assertEqual(preview["questions"][0]["id"], "q1")
        self.assertNotIn("host_permission", preview["questions"][0])


class HostCards(unittest.TestCase):
    def test_the_host_card_keeps_its_id_and_carries_the_marker(self):
        with ask_user.host_permission_card(CARD):
            built = build(question(CARD))[0]
        self.assertEqual(built["id"], CARD)
        self.assertIs(built["host_permission"], True)
        with ask_user.host_permission_card(DESKTOP):
            built = build(question(DESKTOP, ("Keep desktop off", "Allow this task")))[0]
        self.assertEqual(built["id"], DESKTOP)
        self.assertIs(built["host_permission"], True)

    def test_only_the_named_card_is_allowed_and_only_inside_the_context(self):
        other = "terminal_permission_ffffffffffffffffffffffffffffffff"
        with ask_user.host_permission_card(CARD):
            built = build(question(other))[0]
        self.assertEqual(built["id"], "q1")
        self.assertNotIn("host_permission", built)
        self.assertEqual(build(question(CARD))[0]["id"], "q1", "the grant ends with the context")

    def test_the_grant_reaches_the_tool_through_the_dispatcher_tasks(self):
        # Tool dispatch runs each call in an asyncio task (asyncio.gather).
        async def run():
            async def tool():
                return build(question(CARD))[0]

            with ask_user.host_permission_card(CARD):
                inside = (await asyncio.gather(tool()))[0]
            outside = (await asyncio.gather(tool()))[0]
            return inside, outside

        inside, outside = asyncio.run(run())
        self.assertEqual(inside["id"], CARD)
        self.assertIs(inside["host_permission"], True)
        self.assertEqual(outside["id"], "q1")

    def test_the_harness_bridge_posts_its_card_inside_the_grant(self):
        source = (ROOT / "integration" / "harness_turn.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        wrapped = []
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncWith) or isinstance(node, ast.With):
                for item in node.items:
                    if isinstance(item.context_expr, ast.Name) and item.context_expr.id == "host_card":
                        calls = [n for n in ast.walk(node) if isinstance(n, ast.Call)
                                 and isinstance(n.func, ast.Name) and n.func.id == "_invoke"]
                        wrapped.extend(calls)
        self.assertEqual(len(wrapped), 1, "the permission card's ask_user call runs inside the grant")
        self.assertIn("host_permission_card(permission_card) if permission_card", source)


if __name__ == "__main__":
    unittest.main()
