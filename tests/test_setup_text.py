"""The installer's wording tables are complete, current and actually used.

Pure source checks (no compiler, no Windows): installer/locales/*.json against
installer/SetupText.cs and installer/DeepSteamSetup.cs.
"""
from pathlib import Path
import json
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
LOCALES = ROOT / 'installer/locales'
SOURCES = [ROOT / 'installer/DeepSteamSetup.cs', ROOT / 'installer/RenderSetupPreview.cs']
APP_LANGUAGES = {'en', 'zh', 'zh-TW', 'ja', 'ko', 'de', 'fr', 'es', 'pt', 'ru', 'vi', 'ar'}


def code_only(text: str) -> str:
    """C# source without // and /* */ comments (string literals kept)."""
    return re.sub(r'//[^\n"]*$|/\*.*?\*/', '', text, flags=re.M | re.S)


class SetupTextTests(unittest.TestCase):
    def test_tables_are_generated_from_the_json_files(self):
        result = subprocess.run([sys.executable, '-I', str(ROOT / 'installer/build_setup_text.py'), '--check'],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_every_app_language_is_present(self):
        self.assertEqual({path.stem for path in LOCALES.glob('*.json')}, APP_LANGUAGES)

    def test_every_key_is_used_and_every_used_key_exists(self):
        english = json.loads((LOCALES / 'en.json').read_text('utf-8'))
        source = '\n'.join(code_only(path.read_text('utf-8')) for path in SOURCES)
        literals = set(re.findall(r'"([a-z0-9]+(?:\.[A-Za-z0-9]+)+)"', source))
        called = set(re.findall(r'SetupText\.(?:T|F|All)\("([^"]+)"', source))
        self.assertEqual(sorted(called - set(english)), [])
        self.assertEqual(sorted(set(english) - literals), [])

    def test_no_learner_text_is_written_in_the_code(self):
        for path in SOURCES:
            for number, line in enumerate(code_only(path.read_text('utf-8')).splitlines(), 1):
                self.assertIsNone(re.search(r'[\u3040-\u30ff\u4e00-\u9fff]', line), f'{path.name}:{number}: {line.strip()[:80]}')


if __name__ == '__main__':
    unittest.main(verbosity=2)
