from __future__ import annotations

import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PROMPTS = ROOT / "upstream" / "DeepTutor" / "deeptutor" / "capabilities" / "mastery" / "prompts"


class MasteryWorkspaceDiscoveryPromptTests(unittest.TestCase):
    def test_empty_topic_materials_requires_workspace_discovery(self):
        # The zh prompt is written in Chinese (ADR 0028); the rule is the same.
        rules = {
            "en": ("When `[Topic Materials]` is empty", "Never ask the learner to upload"),
            "zh": ("`[Topic Materials]` 为空时", "绝不要让学习者重新上传"),
        }
        for language, (empty, upload) in rules.items():
            data = yaml.safe_load(
                (PROMPTS / language / "mastery_loop.yaml").read_text("utf-8")
            )
            text = str(data)
            self.assertIn(empty, text)
            self.assertIn("workspace_list", text)
            self.assertIn("workspace_search", text)
            self.assertIn("workspace_document_read", text)
            self.assertIn(upload, text)


if __name__ == "__main__":
    unittest.main()
