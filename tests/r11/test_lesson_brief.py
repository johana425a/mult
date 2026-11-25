import tempfile
import unittest
from pathlib import Path

from deeptutor.learning.corpus_index import build_corpus_manifest
from deeptutor.learning.lesson_brief import (
    LessonBrief,
    LessonExcerpt,
    answer_supported_by_brief,
    build_lesson_brief,
    expand_lesson_brief,
    render_lesson_brief,
)


class LessonBriefTests(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        (root / "第01章_绪论.md").write_text(
            "# 第一章 绪论\n\n## 第一节 微生物\n\n"
            "微生物是一类个体微小的生物。\n\n"
            "微生物分布广泛。\n\n"
            "## 第二节 五大共性\n\n"
            "微生物的五大共性是个体微小、结构简单、繁殖快、易变异、分布广。\n\n"
            "这五条共性可以推出分布广的结论。\n",
            encoding="utf-8",
        )
        (root / "第02章_原核.md").write_text(
            "# 第二章 原核微生物\n\n## 第一节 细菌\n\n"
            "细菌具有细胞壁、细胞膜、拟核和核糖体。\n\n"
            "革兰氏染色把细菌分为革兰氏阳性与革兰氏阴性。\n\n"
            "革兰氏染色的原理是细胞壁肽聚糖厚度不同。\n",
            encoding="utf-8",
        )
        self.manifest = build_corpus_manifest(root)

    def test_finds_chapter_across_split_files(self):
        brief = build_lesson_brief(
            self.manifest,
            objective_id="kp_gram",
            objective_name="革兰氏染色",
            keywords=["革兰氏", "肽聚糖"],
        )
        self.assertNotEqual(brief.coverage, "none")
        text = "\n".join(item.text for item in brief.excerpts)
        self.assertIn("革兰氏", text)
        self.assertIn("第02章_原核.md", [item.path for item in brief.excerpts])

    def test_full_coverage_needs_evidence(self):
        brief = build_lesson_brief(
            self.manifest,
            objective_id="kp_five",
            objective_name="微生物的五大共性及其推论",
            keywords=["五大共性", "个体微小", "繁殖快", "分布广"],
        )
        self.assertEqual(brief.coverage, "full")
        self.assertGreaterEqual(len(brief.excerpts), 2)
        text = "\n".join(item.text for item in brief.excerpts)
        self.assertIn("五大共性", text)
        self.assertEqual(brief.missing, ())

    def test_absent_objective_is_none(self):
        brief = build_lesson_brief(
            self.manifest,
            objective_id="kp_missing",
            objective_name="光合磷酸化的量子产额",
        )
        self.assertEqual(brief.coverage, "none")
        self.assertEqual(brief.excerpts, ())
        self.assertTrue(brief.missing)
        rendered = render_lesson_brief(brief)
        self.assertIn("NO TEXTBOOK EVIDENCE", rendered)
        self.assertIn("model-supplemented", rendered)

    def test_render_contains_evidence_and_supplement_rule(self):
        brief = build_lesson_brief(
            self.manifest,
            objective_id="kp_gram",
            objective_name="革兰氏染色",
            keywords=["革兰氏", "肽聚糖"],
        )
        rendered = render_lesson_brief(brief)
        self.assertIn("[Lesson brief", rendered)
        self.assertIn("coverage:", rendered)
        self.assertIn("第02章_原核.md", rendered)
        self.assertIn("model-supplemented", rendered)

    def test_partial_brief_expands_to_missing_chapter(self):
        first = next(c for c in self.manifest.chunks if "微生物是一类" in c.text)
        partial = LessonBrief(
            objective_id="kp_mix",
            objective_name="微生物与革兰氏染色",
            coverage="partial",
            excerpts=(
                LessonExcerpt(
                    chunk_id=first.chunk_id,
                    source_id=first.source_id,
                    path="第01章_绪论.md",
                    chapter=first.heading_path[-1],
                    heading_path=first.heading_path,
                    start_line=first.start_line,
                    end_line=first.end_line,
                    text=first.text,
                    score=1.0,
                ),
            ),
            missing=("革兰氏",),
            brief_hash="seed",
        )
        expanded = expand_lesson_brief(self.manifest, partial)
        self.assertEqual(expanded.coverage, "full")
        text = "\n".join(item.text for item in expanded.excerpts)
        self.assertIn("革兰氏", text)
        self.assertGreater(len(expanded.excerpts), len(partial.excerpts))

    def test_answer_support_uses_brief_terms(self):
        brief_text = (
            "革兰氏染色把细菌分为革兰氏阳性与阴性。"
            "阳性菌细胞壁肽聚糖层厚，阴性菌肽聚糖层薄。"
        )
        self.assertTrue(
            answer_supported_by_brief(
                "细胞壁肽聚糖层厚度不同，阳性菌厚、阴性菌薄。", brief_text
            )
        )
        self.assertFalse(
            answer_supported_by_brief(
                "光合磷酸化产生 ATP 和 NADPH。", brief_text
            )
        )

    def test_brief_is_deterministic_and_capped(self):
        first = build_lesson_brief(
            self.manifest,
            objective_id="kp_five",
            objective_name="微生物的五大共性及其推论",
            max_excerpts=3,
            max_chars=900,
        )
        second = build_lesson_brief(
            self.manifest,
            objective_id="kp_five",
            objective_name="微生物的五大共性及其推论",
            max_excerpts=3,
            max_chars=900,
        )
        self.assertEqual(first.brief_hash, second.brief_hash)
        self.assertLessEqual(len(first.excerpts), 3)
        self.assertLessEqual(sum(len(item.text) for item in first.excerpts), 900)


if __name__ == "__main__":
    unittest.main()
