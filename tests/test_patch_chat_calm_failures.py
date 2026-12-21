"""Offline check of the v10 calm-failure layer in scripts/patch_chat_controls.py.

The installed r11.6 bundle is not needed: the layer only rewrites text that
the v1 HELPERS fragment installs, so it is verified against that fragment.
Run with the bundled Python: python -I -B tests/test_patch_chat_calm_failures.py
"""
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = runpy.run_path(str(ROOT / "scripts" / "patch_chat_controls.py"))


class CalmFailureLayer(unittest.TestCase):
    def test_anchors_are_owned_by_v1_helpers(self):
        for old, new in PATCH["V10_CHANGES"]:
            self.assertEqual(PATCH["HELPERS"].count(old), 1, old[:40])
            self.assertNotIn(new, PATCH["HELPERS"])

    def test_forward_and_reverse_round_trip(self):
        original = "head" + PATCH["HELPERS"] + "tail"
        patched = original
        for old, new in PATCH["V10_CHANGES"]:
            patched = PATCH["replace_once"](patched, old, new)
        self.assertIn(PATCH["V10_MARKER"], patched)
        self.assertNotIn('{tone:"error",durationMs:6000}', patched)
        self.assertNotIn('{tone:"error"}', patched)
        restored = patched
        for old, new in reversed(PATCH["V10_CHANGES"]):
            restored = PATCH["replace_once"](restored, new, old)
        self.assertEqual(restored, original)

    def test_transform_unwinds_v10_before_older_layers(self):
        source = (ROOT / "scripts" / "patch_chat_controls.py").read_text(encoding="utf-8")
        body = source[source.index("def transform(text: str) -> str:"):]
        self.assertLess(body.index("V10_MARKER in text"), body.index("V9_MARKER in text"))
        self.assertIn("V9_CHANGES + V10_CHANGES", body)


if __name__ == "__main__":
    unittest.main()
