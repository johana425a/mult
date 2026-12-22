import tempfile
import unittest
from pathlib import Path

from deeptutor.learning.corpus_index import build_corpus_manifest


class CorpusIndexTests(unittest.TestCase):
    def make_corpus(self) -> Path:
        root = Path(tempfile.mkdtemp())
        (root / "第01章_绪论.md").write_text(
            "# 第一章 绪论\n\n## 第一节 微生物\n\n"
            "微生物是一类个体微小的生物。\n\n它们分布广泛。\n\n"
            "## 第二节 五大共性\n\n"
            "个体微小、结构简单、繁殖快、易变异、分布广。\n\n"
            "这五条共性可以推出分布广的结论。\n",
            encoding="utf-8",
        )
        (root / "第02章_原核.md").write_text(
            "# 第二章 原核微生物\n\n## 第一节 细菌\n\n"
            "细菌具有细胞壁、细胞膜、拟核和核糖体。\n\n"
            "![](data:image/jpeg;base64,AAAAAAAAAAAA)\n\n"
            "革兰氏染色把细菌分为阳性与阴性。\n",
            encoding="utf-8",
        )
        (root / ".deeptutor").mkdir()
        (root / ".deeptutor" / "ignored.md").write_text("# ignored", encoding="utf-8")
        return root

    def test_split_chapters_become_documents_and_chapters(self):
        manifest = build_corpus_manifest(self.make_corpus())
        self.assertEqual(len(manifest.documents), 2)
        self.assertEqual([doc.path for doc in manifest.documents],
                         ["第01章_绪论.md", "第02章_原核.md"])
        self.assertGreaterEqual(len(manifest.chapters), 4)
        self.assertGreaterEqual(len(manifest.chunks), 4)
        texts = "\n".join(chunk.text for chunk in manifest.chunks)
        self.assertIn("五大共性", texts)
        self.assertIn("革兰氏染色", texts)
        self.assertNotIn("ignored", texts)
        self.assertNotIn("base64", texts)
        self.assertLessEqual(max(len(chunk.text) for chunk in manifest.chunks), 1200)

    def test_what_was_sent_in_other_chats_is_not_course_material(self):
        root = self.make_corpus()
        sent = root / "chat" / "attachments" / "session_1"
        sent.mkdir(parents=True)
        (sent / "a1_病历.txt").write_text("与课程无关的私人内容", encoding="utf-8")
        (sent / "a2_合同.docx").write_bytes(b"x")
        own = root / "chat" / "讲义"
        own.mkdir()
        (own / "补充.md").write_text("补充讲义的内容", encoding="utf-8")
        manifest = build_corpus_manifest(root)
        self.assertEqual(manifest.unread, ())
        self.assertIn("chat/讲义/补充.md", [doc.path for doc in manifest.documents])
        self.assertNotIn("私人内容", "".join(chunk.text for chunk in manifest.chunks))

    def test_chunks_keep_source_and_line_locations(self):
        manifest = build_corpus_manifest(self.make_corpus())
        chunk = next(c for c in manifest.chunks if "革兰氏" in c.text)
        self.assertTrue(chunk.source_id.startswith("src_"))
        self.assertTrue(chunk.chapter_id.startswith(chunk.source_id))
        self.assertGreaterEqual(chunk.start_line, 1)
        self.assertGreaterEqual(chunk.end_line, chunk.start_line)
        document = next(d for d in manifest.documents if d.source_id == chunk.source_id)
        self.assertEqual(document.path, "第02章_原核.md")

    def test_manifest_is_cached_and_invalidates_on_edit(self):
        root = self.make_corpus()
        first = build_corpus_manifest(root)
        second = build_corpus_manifest(root)
        self.assertIs(first, second)
        (root / "第02章_原核.md").write_text(
            "# 第二章 原核微生物\n\n新增一段关于放线菌的内容。\n",
            encoding="utf-8",
        )
        third = build_corpus_manifest(root)
        self.assertIsNot(first, third)
        self.assertNotEqual(first.corpus_id, third.corpus_id)

    def test_ids_are_stable(self):
        root = self.make_corpus()
        first = build_corpus_manifest(root)
        second = build_corpus_manifest(root)
        self.assertEqual(first.corpus_id, second.corpus_id)
        self.assertEqual(
            [c.chunk_id for c in first.chunks], [c.chunk_id for c in second.chunks]
        )


if __name__ == "__main__":
    unittest.main()
