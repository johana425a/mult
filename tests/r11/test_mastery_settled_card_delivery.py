"""A card that mastery posts while settling a finish is handed to the loop.

``settle_finish`` has no stream. When it poses the server-built question card
it queues the card's tool result on ``context.metadata`` so the loop that
called it (the Harness bridge, or the native agent loop) can publish it as an
ordinary tool result. Without that the turn ends on a card the learner never
sees, and their next message is graded against an invisible question.
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.capabilities.mastery import tools as mastery_tools  # noqa: E402
from deeptutor.capabilities.mastery.loop import (  # noqa: E402
    SETTLED_CARDS_KEY,
    MasteryLoopCapability,
)
from deeptutor.learning.question_card import QUESTION_CARD_KEY  # noqa: E402


def _context(extensions, **metadata):
    meta = {"mastery_mode": True, "mastery_path_id": "p1", "mastery_session_mode": "review"}
    meta.update(metadata)
    return SimpleNamespace(
        metadata=meta, user_message="复习", knowledge_bases=[], session_id="",
        extension=lambda name: extensions.setdefault(name, {}),
        runtime=SimpleNamespace(turn_id="t1", workspace=None),
    )


class SettledCardDeliveryTests(unittest.TestCase):
    def test_server_card_is_queued_for_the_stream_once(self):
        extensions: dict = {}
        context = _context(extensions)
        cap = MasteryLoopCapability()
        self.assertIn("review turn", cap.finish_instruction(context, ""))
        self.assertIsNone(cap.finish_instruction(context, "more prose"))
        card = {"mastery_quiz": {"id": "q1"}, QUESTION_CARD_KEY: {"question": "Km?"}}

        async def fake_fallback(kwargs, *, requirement):
            kwargs["_end_turn_on_card"]()
            return SimpleNamespace(success=True, content="posted", metadata=card)

        with patch.object(mastery_tools, "post_fallback_quiz", fake_fallback):
            self.assertTrue(asyncio.run(cap.settle_finish(context)))
            # The bridge asks again at the ordinary finish; nothing is re-queued.
            self.assertTrue(asyncio.run(cap.settle_finish(context)))
        queued = context.metadata[SETTLED_CARDS_KEY]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["tool_name"], "mastery_quiz")
        self.assertEqual(queued[0]["metadata"], card)
        self.assertIsNot(queued[0]["metadata"], card)

    def test_no_card_or_metadata_queues_nothing(self):
        for posted in (None, SimpleNamespace(success=True)):
            with self.subTest(posted=posted):
                extensions: dict = {}
                context = _context(extensions)
                cap = MasteryLoopCapability()
                cap.finish_instruction(context, "")
                cap.finish_instruction(context, "")

                async def fake_fallback(kwargs, *, requirement):
                    return posted

                with patch.object(mastery_tools, "post_fallback_quiz", fake_fallback):
                    self.assertTrue(asyncio.run(cap.settle_finish(context)))
                self.assertNotIn(SETTLED_CARDS_KEY, context.metadata)


if __name__ == "__main__":
    unittest.main(verbosity=2)
