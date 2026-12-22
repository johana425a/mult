"""A choice whose package is not in this build is never offered as usable (ADR 0034)."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DEEPTUTOR = ROOT / "upstream" / "DeepTutor"
if str(DEEPTUTOR) not in sys.path:
    sys.path.insert(0, str(DEEPTUTOR))

SDKS = {
    "dingtalk": "dingtalk_stream",
    "feishu": "lark_oapi",
    "qq": "botpy",
    "wecom": "wecom_aibot_sdk",
    "zulip": "zulip",
}
FIND_SPEC = importlib.util.find_spec


class UnavailableChoiceTests(unittest.TestCase):
    def test_a_channel_without_its_package_is_reported_as_unavailable(self):
        from deeptutor.api.routers._partners_channel_schema import all_channel_schemas

        def find_spec(name, package=None):
            return None if name in SDKS.values() else FIND_SPEC(name, package)

        with mock.patch.object(importlib.util, "find_spec", find_spec):
            channels = all_channel_schemas()
        for channel, module in SDKS.items():
            with self.subTest(channel=channel):
                self.assertIs(channels[channel]["available"], False)
                self.assertIn(module, channels[channel]["unavailable_reason"])
        self.assertIs(channels["discord"]["available"], True)

    def test_an_engine_without_its_package_says_so(self):
        from deeptutor.services.rag.factory import list_pipelines
        from deeptutor.services.rag.pipelines.graphrag import config as graphrag
        from deeptutor.services.rag.pipelines.lightrag import config as lightrag

        with (
            mock.patch.object(graphrag, "is_graphrag_available", return_value=False),
            mock.patch.object(lightrag, "is_lightrag_available", return_value=False),
        ):
            engines = {engine["id"]: engine for engine in list_pipelines()}
        self.assertIs(engines["graphrag"]["installed"], False)
        self.assertIs(engines["lightrag"]["installed"], False)
        # An engine that only needs a key stays on offer.
        self.assertNotIn("installed", engines["pageindex"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
