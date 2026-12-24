"""An answer style or a skill is called what the learner calls it, in any language."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote

from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import personas, skills
from deeptutor.services.given_names import as_folder_name, folder_name
from deeptutor.services.persona.service import PersonaService
from deeptutor.services.skill.service import InvalidSkillNameError, InvalidTagError, SkillService


class GivenNames(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="given-names-")
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def test_the_rule_is_the_one_of_the_page(self):
        # web/tests/skill-slug.test.ts has the same names.
        for name in ("socratic-math-mentor", "a" * 64, "生化-教授", "耐心的老师", "せんせい", "учитель", "教" * 64):
            self.assertEqual(folder_name(name), name)
        for name in ("", "-teacher", "math_tutor", "a" * 65, "教" * 65, "-教授", "教授/上课", "教授。", "con", "lpt1",
                     "..", "a.b", "a\\b", "a:b"):
            self.assertIsNone(folder_name(name), name)
        self.assertEqual(folder_name(" ＡＢＣ老师 "), "abc老师")
        self.assertEqual(as_folder_name("生化 教授：第一版"), "生化-教授-第一版")
        self.assertEqual(as_folder_name("！？"), "")

    def test_an_answer_style_with_a_chinese_name(self):
        service = PersonaService(self.home / "personas")
        app = FastAPI()
        app.include_router(personas.router, prefix="/api")
        with (mock.patch.object(personas, "get_persona_service", lambda: service),
              mock.patch.object(personas, "_persona_presets", lambda _service: None), TestClient(app) as page):
            made = page.post("/api/personas", json={"name": "耐心的老师", "description": "慢慢讲", "content": "一步一步讲。"})
            self.assertEqual((made.status_code, made.json()["name"]), (200, "耐心的老师"))
            self.assertEqual([row["name"] for row in page.get("/api/personas").json()["personas"]], ["耐心的老师"])
            place = "/api/personas/" + quote("耐心的老师")
            self.assertIn("一步一步讲。", page.get(place).json()["content"])
            self.assertIn("一步一步讲。", service.load_for_context("耐心的老师"))
            renamed = page.put(place, json={"rename_to": "严格的老师"})
            self.assertEqual(renamed.json()["name"], "严格的老师")
            self.assertEqual(page.delete("/api/personas/" + quote("严格的老师")).status_code, 200)
            refused = page.post("/api/personas", json={"name": "老师/一", "description": "", "content": "x"})
            self.assertEqual(refused.status_code, 400)
            self.assertIn("老师/一", refused.json()["detail"])
            self.assertNotIn("^", refused.json()["detail"])

    def test_a_skill_with_a_chinese_name_and_a_chinese_tag(self):
        service = SkillService(self.home / "skills", builtin_root=None)
        app = FastAPI()
        app.include_router(skills.router, prefix="/api/skills")
        with mock.patch.object(skills, "get_skill_service", lambda: service), TestClient(app) as page:
            self.assertEqual(page.post("/api/skills/tags/create", json={"name": "生物化学"}).status_code, 200)
            made = page.post("/api/skills/create", json={"name": "画代谢图", "description": "画图", "content": "先列出酶。", "tags": ["生物化学"]})
            self.assertEqual((made.status_code, made.json()["name"], made.json()["tags"]), (200, "画代谢图", ["生物化学"]))
            self.assertIn("先列出酶。", page.get("/api/skills/" + quote("画代谢图")).json()["content"])
        self.assertIn("先列出酶。", service.read_skill_file("画代谢图", "SKILL.md"))
        with self.assertRaises(InvalidTagError):
            service._normalize_tag("生物/化学")
        with self.assertRaises(InvalidSkillNameError):
            service._validate_name("con")

    def test_a_skill_file_keeps_its_chinese_name(self):
        source = self.home / "下载" / "SKILL"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("---\nname: 生化 教授\ndescription: 讲生化\n---\n\n先问再讲。\n", encoding="utf-8")
        service = SkillService(self.home / "skills", builtin_root=None)
        self.assertEqual(service.install_tree(source).info.name, "生化-教授")
        self.assertEqual([info.name for info in service.list_skills()], ["生化-教授"])


if __name__ == "__main__":
    unittest.main()
