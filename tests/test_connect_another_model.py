"""Connecting a model service: what one press saves, and which names the lists show.

Contract for ADR 0081.
"""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upstream" / "DeepTutor"))

from deeptutor.services.settings.provider_edit import merge_provider_edit  # noqa: E402
from deeptutor.services.subagent.models import _CLAUDE_MODELS  # noqa: E402


def catalog():
    return {
        "connections": [],
        "services": {"llm": {"active_profile_id": None, "active_model_id": None, "profiles": []}},
    }


class SaveWhatWasTested(unittest.TestCase):
    connection = {"id": "account", "provider": "qwen", "api_key": "fixture"}

    def profile(self, **link):
        return {"id": "p", "models": [{"id": "m", "model": "qwen-plus"}], **link}

    def test_a_model_may_name_its_account_through_the_provider(self):
        for link in ({"connection_id": "account"}, {"provider_ref": {"connection_id": "account"}}):
            with self.subTest(link=link):
                saved = merge_provider_edit(
                    catalog(), "llm", self.profile(**link),
                    connection=self.connection, active_model_id="m", activate=True,
                )
                self.assertEqual([c["id"] for c in saved["connections"]], ["account"])
                bucket = saved["services"]["llm"]
                self.assertEqual((bucket["active_profile_id"], bucket["active_model_id"]), ("p", "m"))

    def test_the_account_of_another_provider_is_refused(self):
        for link in ({}, {"connection_id": "other"}, {"provider_ref": {"connection_id": "other"}}):
            with self.subTest(link=link), self.assertRaises(ValueError):
                merge_provider_edit(catalog(), "llm", self.profile(**link), connection=self.connection)


class ClaudeCodeModels(unittest.TestCase):
    def test_an_alias_names_no_version(self):
        # An alias is the newest model the installed CLI knows. A version written
        # here is wrong after the next release, as "Opus 4.8" was.
        self.assertLessEqual({"opus", "sonnet", "haiku"}, {alias for alias, _ in _CLAUDE_MODELS})
        for alias, name in _CLAUDE_MODELS:
            self.assertIsNone(re.search(r"\d", alias + name), name)


if __name__ == "__main__":
    unittest.main()
