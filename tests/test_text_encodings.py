"""Text files keep their words, whatever program saved them.

A lecture note in Shift_JIS, Big5 or EUC-KR used to be read as Chinese, and a
file that Notepad had saved as "Unicode" reached the tutor as noise.
"""

import asyncio
import json
from pathlib import Path
import random
import re
import sys
import tempfile
import unittest

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "upstream/DeepTutor"), str(ROOT)]

from deeptutor.learning import corpus_index
from deeptutor.services.practice.importing import parse_rows
from deeptutor.services.rag.file_routing import DocumentType, FileTypeRouter
from deeptutor.tools.web_fetch import fetch_url_as_markdown
from deeptutor.utils.text_encoding import decode_text
from scripts import workspace_document_reader as reader

PAGES = ROOT / "upstream/DeepTutor/web/locales"
CLASSROOM = ROOT / "upstream/OpenMAIC/lib/i18n/locales"

NOTES = {
    "gb18030": "糖酵解在细胞质基质中进行，一分子葡萄糖净生成两分子 ATP。Km 是“半饱和浓度”。",
    "cp950": "糖解作用在細胞質中進行，一分子葡萄糖淨生成兩分子 ATP。粒線體是細胞的發電廠。",
    "cp932": "解糖系は細胞質基質で進行し、グルコース 1 分子から ATP が 2 分子できる。",
    "cp949": "해당 과정은 세포질에서 진행되며 포도당 한 분자에서 두 분자의 에이티피가 만들어진다.",
    "cp1252": "La glycolyse n’a pas besoin d’oxygène : elle produit deux molécules d’ATP – dès l’entrée.",
}


def words(path: Path) -> str:
    """What an interface says, as a long text in its language."""
    found: list[str] = []

    def collect(value):
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                collect(item)

    collect(json.loads(path.read_text("utf-8")))
    return re.sub(r"\{\{?\w+\}?\}", "3", "\n".join(found))


def misread(text: str, encoding: str, size: int, step: int) -> tuple[int, int]:
    """How many pieces of a text are read wrong, of how many."""
    wrong = pieces = 0
    for start in range(0, len(text) - size, step):
        piece = text[start : start + size]
        try:
            data = piece.encode(encoding)
        except UnicodeEncodeError:
            continue
        if not piece.isascii():
            pieces += 1
            wrong += decode_text(data) != data.decode(encoding)
    return wrong, pieces


class ReadAsWritten(unittest.TestCase):
    def test_each_code_page_of_windows(self):
        for encoding, note in NOTES.items():
            with self.subTest(encoding):
                self.assertEqual(decode_text(note.encode(encoding)), note)

    def test_the_marks_of_notepad(self):
        for encoding in ("utf-8-sig", "utf-16", "utf-32"):
            with self.subTest(encoding):
                self.assertEqual(decode_text("光合作用\r\n".encode(encoding)), "光合作用\r\n")

    def test_chinese_is_read_as_before(self):
        chinese = words(PAGES / "zh/app.json")
        for size in (20, 200):
            wrong, pieces = misread(chinese, "gb18030", size, 97)
            self.assertGreater(pieces, 500)
            self.assertEqual(wrong, 0)

    def test_other_languages_are_hardly_ever_mistaken(self):
        for name, encoding in (
            ("zh-TW", "cp950"),
            ("ja-JP", "cp932"),
            ("fr-FR", "cp1252"),
            ("de-DE", "cp1252"),
            ("pt-BR", "cp1252"),
        ):
            with self.subTest(name):
                wrong, pieces = misread(words(CLASSROOM / f"{name}.json"), encoding, 40, 101)
                self.assertGreater(pieces, 150)
                self.assertLess(wrong / pieces, 0.03)

    def test_a_damaged_byte_or_a_cut_end_spoils_only_itself(self):
        for encoding in ("utf-8", "gb18030", "cp932"):
            note = NOTES["cp932" if encoding == "cp932" else "gb18030"] * 5
            data = note.encode(encoding)
            for damaged in (data[:40] + b"\xff" + data[41:], data[:-3]):
                with self.subTest(encoding, cut=len(damaged) < len(data)):
                    text = decode_text(damaged) or ""
                    kept = sum(char in note for char in text)
                    self.assertGreater(kept, 0.95 * len(note))
                    self.assertIn(note[-60:-10], text)

    def test_what_is_no_text_is_not_made_one(self):
        self.assertIsNone(decode_text(random.Random(3).randbytes(4000)))


class EveryReaderAgrees(unittest.TestCase):
    def test_the_reader_that_runs_alone_holds_the_same_lines(self):
        pattern = re.compile(r"# \[text encodings.*?# \[end of the text encodings\]\n", re.S)
        module = (ROOT / "upstream/DeepTutor/deeptutor/utils/text_encoding.py").read_text("utf-8")
        script = (ROOT / "scripts/workspace_document_reader.py").read_text("utf-8")
        self.assertEqual(pattern.search(module)[0], pattern.search(script)[0])

    def test_notes_in_a_folder_an_attachment_and_a_knowledge_base(self):
        with tempfile.TemporaryDirectory() as folder:
            for encoding, note in {**NOTES, "utf-16": "光合作用分两个阶段。"}.items():
                path = Path(folder) / f"{encoding}.txt"
                path.write_bytes(f"{note}\r\n".encode(encoding))
                with self.subTest(encoding):
                    self.assertEqual(corpus_index._read_text(path), f"{note}\r\n")
                    self.assertEqual(FileTypeRouter.decode_bytes(path.read_bytes()), f"{note}\r\n")
                    answer = reader.handle_request(
                        {"action": "read", "root": str(Path(folder).resolve()), "path": path.name}
                    )
                    self.assertIn(note, json.dumps(answer, ensure_ascii=False))

    def test_questions_from_a_table_of_a_japanese_or_taiwanese_windows(self):
        for encoding, question in (("cp932", "解糖系が進む場所はどこですか"), ("cp950", "糖解作用在哪裡進行")):
            table = f"question,answer\n{question},細胞質\n".encode(encoding)
            rows, _skipped = parse_rows(table, "questions.csv")
            self.assertEqual(rows[0][2]["question"], question)

    def test_a_text_of_unknown_kind_is_one_although_the_sample_ends_in_a_character(self):
        with tempfile.TemporaryDirectory() as folder:
            for shift in range(3):
                path = Path(folder) / "notes.lecture"
                path.write_text("x" * shift + "光合作用" * 1000, "utf-8")
                self.assertEqual(FileTypeRouter.get_document_type(str(path)), DocumentType.TEXT)
            path.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" * 100)
            self.assertNotEqual(FileTypeRouter.get_document_type(str(path)), DocumentType.TEXT)


class WebPages(unittest.TestCase):
    """What the reading library, web sources of a knowledge base and research fetch."""

    def fetched(self, body, content_type):
        answer = httpx.MockTransport(
            lambda _request: httpx.Response(200, content=body, headers={"content-type": content_type})
        )
        outcome = asyncio.run(
            fetch_url_as_markdown(
                "https://example.com/notice",
                client_factory=lambda **_options: httpx.AsyncClient(transport=answer),
                host_validator=lambda _host: False,
            )
        )
        self.assertTrue(outcome.ok, outcome.error)
        return outcome.markdown

    def test_a_page_is_read_in_the_encoding_that_it_names_itself(self):
        words = "光合作用分为光反应和暗反应两个阶段。"
        for encoding, head, content_type in (
            ("gbk", '<meta charset="gb2312">', "text/html"),
            ("gbk", '<meta http-equiv="Content-Type" content="text/html; charset=gbk">', "text/html"),
            ("gbk", "", "text/html; charset=GBK"),
            ("gbk", "", "text/html"),
            # The server says UTF-8 for every page, also for the old ones.
            ("gbk", '<meta charset="gb2312">', "text/html; charset=UTF-8"),
            ("utf-8", '<meta charset="gb2312">', "text/html; charset=gb2312"),
            ("utf-8", "", "text/html; charset=no-such-name"),
            ("utf-8", "", "text/html; charset=hex"),
            ("utf-16", "", "text/html"),
        ):
            with self.subTest(encoding, head=head, content_type=content_type):
                page = f"<html><head>{head}</head><body><p>{words}</p></body></html>"
                self.assertIn(words, self.fetched(page.encode(encoding), content_type))

    def test_an_old_page_of_japan_keeps_its_escapes_out_of_the_text(self):
        words = "光合成は葉緑体で行われる"
        for encoding in ("iso2022_jp", "cp932", "euc_jp"):
            with self.subTest(encoding):
                page = f'<html><head><meta charset="{encoding}"></head><p>{words}</p></html>'
                self.assertIn(words, self.fetched(page.encode(encoding), "text/html"))


if __name__ == "__main__":
    unittest.main()
