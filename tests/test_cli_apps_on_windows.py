"""No command line tool can be installed on Windows, so none is offered there (ADR 0034)."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT / "upstream" / "DeepTutor"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

with patch("deeptutor.services.config.load_config_with_main", return_value={}):
    from deeptutor.api.routers import space_cli_apps

from fastapi import HTTPException

from deeptutor.services.cli_apps import get_entry, installer, load_catalog, paths


class CommandLineToolsByComputer(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = patch.object(paths, "cli_apps_root", return_value=Path(folder.name) / "cli-apps")
        root.start()
        self.addCleanup(root.stop)
        self.app_id = next(entry.id for entry in load_catalog() if entry.install.installable)

    def on(self, platform):
        # Only for this module: the rest of the program goes on asking the real one.
        system = SimpleNamespace(platform=platform, version_info=sys.version_info)
        return patch.object(paths, "sys", system)

    def test_the_page_hears_whether_an_app_can_be_installed(self):
        for platform, expected in (("win32", False), ("linux", True), ("darwin", True)):
            with self.subTest(platform), self.on(platform):
                self.assertIs(asyncio.run(space_cli_apps.list_apps())["can_install"], expected)

    def test_an_install_on_windows_is_refused_before_anything_runs(self):
        with self.on("win32"), patch.object(installer, "_run") as run:
            with self.assertRaises(HTTPException) as refused:
                asyncio.run(space_cli_apps.install(self.app_id))
        run.assert_not_called()
        self.assertEqual(refused.exception.detail["code"], "cli.not_on_windows")
        self.assertIn("Windows", refused.exception.detail["message"])
        self.assertFalse(paths.app_dir(self.app_id).exists())

    def test_elsewhere_an_install_still_runs(self):
        with self.on("linux"), patch.object(installer, "_run", return_value=(1, "no network")) as run:
            outcome = asyncio.run(installer.install_app(get_entry(self.app_id)))
        run.assert_called_once()
        self.assertEqual(outcome.code, "cli.install_failed")


if __name__ == "__main__":
    unittest.main()
