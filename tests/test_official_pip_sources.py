"""Offline checks for the package sources of explicit setup commands."""
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, "path", sys.path.copy()):
        spec.loader.exec_module(module)
    return module


class OfficialPipSources(unittest.TestCase):
    def setUp(self):
        self.environment = {
            "PIP_CONFIG_FILE": "workstation.ini", "PIP_INDEX_URL": "https://mirror.invalid",
            "PIP_EXTRA_INDEX_URL": "https://extra.invalid", "PIP_FIND_LINKS": "https://wheel.invalid",
            "PIP_TRUSTED_HOST": "mirror.invalid", "PIP_REQUIREMENT": "extra.txt",
            "PIP_CONSTRAINT": "external.txt", "PIP_NO_INDEX": "1",
            "HTTPS_PROXY": "https://proxy.invalid", "REQUESTS_CA_BUNDLE": "ca.pem",
        }
        self.enterContext(patch.dict(os.environ, self.environment, clear=True))
        self.enterContext(patch.object(Path, "mkdir"))
        self.enterContext(patch.object(Path, "write_text"))
        self.run_pip = self.enterContext(patch("subprocess.run"))

    def check_call(self):
        self.run_pip.assert_called_once()
        args, kwargs = self.run_pip.call_args
        command, = args
        self.assertTrue(kwargs["check"])
        self.assertEqual(command[1:8], ["-I", "-B", "-m", "pip", "--isolated", "install", "--index-url"])
        self.assertEqual(command[8], "https://pypi.org/simple")
        self.assertEqual(command.count("--index-url"), 1)
        self.assertFalse({"--extra-index-url", "--find-links", "--trusted-host"} & set(command))
        env = kwargs["env"]
        self.assertEqual({k:v for k,v in env.items() if k.upper().startswith("PIP_")},
                         {"PIP_CONFIG_FILE": os.devnull})
        self.assertEqual(env["HTTPS_PROXY"], "https://proxy.invalid")
        self.assertEqual(env["REQUESTS_CA_BUNDLE"], "ca.pem")
        self.assertEqual(dict(os.environ), self.environment)
        return command

    def test_deeptutor_bootstrap(self):
        tutor = load(ROOT / "scripts/deeptutor_runtime.py")
        with patch.dict(sys.modules, {"venv": Mock()}), patch("builtins.print"):
            tutor.bootstrap_dependencies()
        self.assertIn("deeptutor==1.6.14", self.check_call())

    def test_mineru_resolution_and_install(self):
        mineru = load(ROOT / "installer/mineru_runtime.py")
        mineru.resolve()
        command = self.check_call()
        self.assertIn("--dry-run", command)
        self.assertEqual(command[command.index("--cache-dir") + 1], str(mineru.DOWNLOADS / "pip-cache"))
        self.run_pip.reset_mock()
        with patch.object(mineru, "write_lock", return_value="official-lock.txt"), patch.object(mineru, "digest"):
            mineru.digest.return_value = "synthetic"
            mineru.install_resolved()
        install = self.check_call()
        self.assertIn("--require-hashes", install)
        self.assertIn("official-lock.txt", install)


if __name__ == "__main__":
    unittest.main()
