"""What the product says about its own parts reaches the learner translated (ADR 0080).

Engines, personas and skills carry one English description, written where the
model reads it. The interface shows it through the locale, with the English
sentence as the key. A sentence changed in one place only would silently turn
back into English on a Chinese page.
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEEPTUTOR = ROOT / "upstream" / "DeepTutor"
WEB = DEEPTUTOR / "web"
if str(DEEPTUTOR) not in sys.path:
    sys.path.insert(0, str(DEEPTUTOR))

CJK = re.compile(r"[\u4e00-\u9fff]")


def catalog(language: str) -> dict[str, str]:
    return json.loads((WEB / "locales" / language / "app.json").read_text("utf-8"))


def frontmatter_description(path: Path) -> str:
    import yaml

    return yaml.safe_load(path.read_text("utf-8").split("---")[1])["description"]


class BuiltinDescriptionTests(unittest.TestCase):
    def assert_translated(self, descriptions: dict[str, str]) -> None:
        zh, en = catalog("zh"), catalog("en")
        for name, text in descriptions.items():
            with self.subTest(part=name):
                self.assertIn(text, en)
                self.assertRegex(zh.get(text, ""), CJK)

    def test_every_engine(self):
        from deeptutor.services.rag.factory import list_pipelines

        engines = {row["name"]: row["description"] for row in list_pipelines()}
        self.assertGreaterEqual(len(engines), 8)
        self.assert_translated(engines)

    def test_every_builtin_persona_and_skill(self):
        source = DEEPTUTOR / "deeptutor"
        files = [
            *sorted((source / "services" / "persona" / "presets").glob("*/PERSONA.md")),
            *sorted((source / "skills" / "builtin").glob("*/SKILL.md")),
        ]
        self.assertGreaterEqual(len(files), 8)
        descriptions = {path.parent.name: frontmatter_description(path) for path in files}
        self.assert_translated(descriptions)

        listed = (WEB / "lib" / "builtin-descriptions.ts").read_text("utf-8")
        self.assertEqual(
            set(re.findall(r'^  ("(?:[^"\\]|\\.)*"),$', listed, re.M)),
            {json.dumps(text, ensure_ascii=False) for text in descriptions.values()},
        )

    def test_every_builtin_persona_and_skill_tag_has_a_shown_name(self):
        import yaml

        source = DEEPTUTOR / "deeptutor"
        listed = (WEB / "lib" / "builtin-descriptions.ts").read_text("utf-8")

        def names(constant: str) -> dict[str, str]:
            body = re.search(rf"const {constant}\b[^{{]*{{(.*?)}};", listed, re.S).group(1)
            return dict(re.findall(r'"?([\w-]+)"?: "([^"]+)"', body))

        personas = {path.parent.name for path in (source / "services" / "persona" / "presets").glob("*/PERSONA.md")}
        self.assertEqual(set(names("BUILTIN_PERSONAS")), personas)
        self.assert_translated(names("BUILTIN_PERSONAS"))

        tags = {
            tag
            for path in (source / "skills" / "builtin").glob("*/SKILL.md")
            for tag in yaml.safe_load(path.read_text("utf-8").split("---")[1]).get("tags") or []
        }
        self.assertLessEqual(tags, set(names("BUILTIN_SKILL_TAGS")))
        self.assert_translated(names("BUILTIN_SKILL_TAGS"))


if __name__ == "__main__":
    unittest.main()
