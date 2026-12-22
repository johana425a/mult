"""Replies follow the interface language until the learner picks another one (ADR 0034)."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "scripts", ROOT / "upstream" / "DeepTutor"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import initialize_deepsteam  # noqa: E402
from deeptutor.services.settings import interface_settings as ui  # noqa: E402


class ReplyLanguageDefault(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.file = self.home / "interface.json"
        self.marker = self.home / ".deepsteam-defaults-v1.json"
        workspace = SimpleNamespace(
            create_workspace=lambda *_args, **_kwargs: {
                "workspace_id": "w", "display_name": "DeepSteam", "path": str(self.home)}
        )
        for patcher in (
            patch.object(ui, "_interface_settings_file", lambda: self.file),
            patch.object(initialize_deepsteam.runtime, "HOME", self.home),
            patch.object(initialize_deepsteam.runtime, "initialize"),
            patch.object(initialize_deepsteam, "rebind_workspace", return_value=False),
            patch("deeptutor.services.workspace.get_content_workspace_service", return_value=workspace),
            patch("integration.local_qwen_defaults.retire_native_local_model", return_value={}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def start(self, system=("en", "ja")):
        with patch.object(initialize_deepsteam, "system_languages", return_value=system):
            initialize_deepsteam.initialize()

    def languages(self):
        saved = ui.get_ui_settings()
        return saved["language"], saved["response_language"]

    def test_the_first_run_language_gives_way_to_the_interface(self):
        self.start()
        self.assertEqual(self.languages(), ("en", "ja"))
        ui.set_ui_setting("language", "zh")
        self.assertEqual(self.languages(), ("zh", "zh"))
        ui.set_ui_setting("language", "en")
        self.assertEqual(self.languages(), ("en", "en"))

    def test_a_picked_language_stays(self):
        self.start()
        ui.set_ui_setting("response_language", "ja")
        ui.set_ui_setting("language", "zh")
        self.assertEqual(self.languages(), ("zh", "ja"))
        self.start()
        self.assertEqual(self.languages(), ("zh", "ja"))

    def test_an_earlier_installation_catches_up_once(self):
        self.marker.write_text(json.dumps({"language": "en", "response_language": "en"}), "utf-8")
        self.file.write_text(json.dumps({"language": "zh", "response_language": "en"}), "utf-8")
        self.start()
        self.assertEqual(self.languages(), ("zh", "zh"))
        # From here on English replies are a choice, also after a restart.
        ui.set_ui_setting("response_language", "en")
        self.start()
        self.assertEqual(self.languages(), ("zh", "en"))

    def test_an_earlier_choice_is_kept(self):
        self.marker.write_text(json.dumps({"language": "en", "response_language": "en"}), "utf-8")
        self.file.write_text(json.dumps({"language": "zh", "response_language": "fr"}), "utf-8")
        self.start()
        ui.set_ui_setting("language", "en")
        self.assertEqual(self.languages(), ("en", "fr"))

    def test_a_settings_page_save_and_a_reset_follow_the_same_rule(self):
        from deeptutor.api.routers import settings as router

        with patch.object(router, "_settings_file", lambda: self.file):
            self.start()
            router.patch_ui_settings(language="zh")
            self.assertEqual(self.languages(), ("zh", "zh"))
            asyncio.run(router.reset_settings())
            router.patch_ui_settings(language="zh")
            self.assertEqual(self.languages(), ("zh", "zh"))

    def test_a_partner_without_its_own_language_follows_the_app(self):
        from types import SimpleNamespace

        from deeptutor.services.partners.runtime import PartnerRunner

        def language(chosen):
            return PartnerRunner("p", SimpleNamespace(language=chosen), None)._language()

        self.start()
        ui.set_ui_setting("response_language", "zh")
        self.assertEqual((language(""), language("en"), language("zh")), ("zh", "en", "zh"))
        ui.set_ui_setting("response_language", "en")
        self.assertEqual((language(""), language("zh")), ("en", "zh"))


if __name__ == "__main__":
    unittest.main()
