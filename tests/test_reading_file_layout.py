"""How a file looks once it is reading material (ADR 0042).

Synthetic files only. The shared document reader runs in this process, so the
same assertions hold on every platform.
"""
from __future__ import annotations

import asyncio
import gc
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from deeptutor.reading import extract as extraction_module
from deeptutor.reading.catalog_models import SourceKind
from deeptutor.reading.catalog_store import ReadingCatalogStore
from deeptutor.reading.extract import Extraction, extract_material
from deeptutor.reading.layout_upgrade import upgrade_layout
from deeptutor.reading.models import (
    Annotation,
    ReadingError,
    ReadingPosition,
    TextPositionSelector,
    TextQuoteSelector,
)
from deeptutor.reading.moved_units import current_locator
from deeptutor.reading.office_layout import READING_NOTES
from deeptutor.reading.service import render_outline
from deeptutor.reading.source_revision import resolve_media_revision
from deeptutor.reading.store import ReadingStore
from integration import shared_document_extraction as shared

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "reading_layout_document_reader", ROOT / "scripts/workspace_document_reader.py"
)
reader = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(reader)

SENTENCE = "米氏常数是反应速度达到最大速度一半时的底物浓度。"


def _local_request(source, payload, timeout, *, cancelled=None):
    value = reader.handle_request({"root": str(source.parent), "path": source.name, **payload})
    if not value.get("ok"):
        raise shared.SharedDocumentError(value["error"]["message"], value["error"]["code"])
    return value


def png(colour="blue", size=(150, 120)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="PNG")
    return buffer.getvalue()


class ReadingFiles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="reading-layout-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        local = patch.object(shared, "_request", _local_request)
        local.start()
        self.addCleanup(local.stop)

    def word(self, name="讲义.docx", *, sections=2, paragraphs=2, picture=False) -> Path:
        from docx import Document

        document = Document()
        document.add_heading("第三章 酶动力学", level=1)
        for section in range(1, sections + 1):
            document.add_heading(f"3.{section} 小节", level=2)
            for number in range(1, paragraphs + 1):
                document.add_paragraph(f"第{section}节第{number}段。" + SENTENCE)
        if picture:
            document.add_paragraph("曲线如下")
            document.add_paragraph().add_run().add_picture(io.BytesIO(png()))
            document.add_paragraph("图后的文字")
        path = self.root / name
        document.save(path)
        return path


class WhatTheLearnerReads(ReadingFiles):
    def test_a_word_file_is_read_in_sections_under_its_own_headings(self):
        result = extract_material(self.word(sections=3, paragraphs=30))
        self.assertEqual(
            [(row.title, row.level) for row in result.outline],
            [("第三章 酶动力学", 1), ("3.1 小节", 2), ("3.2 小节", 2), ("3.3 小节", 2)],
        )
        for row in result.outline:
            self.assertIn(row.title, result.units[row.locator - 1])
        self.assertTrue(result.units[0].startswith("# 第三章 酶动力学\n\n## 3.1 小节\n\n第1节第1段。"))
        self.assertEqual("\n".join(result.units).count("段。" + SENTENCE), 90)
        self.assertNotIn("Source location", "".join(result.units))
        # Thirty paragraphs belong on a few pages, not on thirty.
        self.assertLess(len(result.units), 10)

    def test_a_long_word_file_without_headings_still_has_pages_of_a_fair_size(self):
        from docx import Document

        document = Document()
        for number in range(200):
            document.add_paragraph(f"第{number}段。" + SENTENCE * 3)
        path = self.root / "无标题.docx"
        document.save(path)
        units = extract_material(path).units
        self.assertGreater(len(units), 3)
        self.assertLess(max(map(len, units)), 4500)

    def test_word_lists_keep_their_numbers_and_tables_keep_their_rows(self):
        from docx import Document

        document = Document()
        document.add_paragraph("步骤")
        document.add_paragraph("加入底物", style="List Number")
        document.add_paragraph("测定速度", style="List Number")
        document.add_paragraph("注意温度", style="List Bullet")
        table = document.add_table(rows=2, cols=2)
        for (row, column), text in {(0, 0): "底物", (0, 1): "速度", (1, 0): "1", (1, 1): "2.5"}.items():
            table.cell(row, column).text = text
        path = self.root / "实验.docx"
        document.save(path)
        text = "\n".join(extract_material(path).units)
        self.assertIn("1. 加入底物", text)
        self.assertIn("2. 测定速度", text)
        self.assertIn("- 注意温度", text)
        self.assertIn("底物\t速度\n1\t2.5", text)

    def test_a_picture_stays_between_the_paragraphs_around_it(self):
        result = extract_material(self.word(picture=True))
        [picture] = result.media
        text = result.units[picture.locator - 1]
        marker = f"[图片 1: {picture.name}]"
        self.assertIn(marker, text.split("\n"))
        self.assertLess(text.index("曲线如下"), text.index(marker))
        self.assertLess(text.index(marker), text.index("图后的文字"))

    def test_a_workbook_is_read_sheet_by_sheet(self):
        from openpyxl import Workbook

        book = Workbook()
        book.active.title = "速率"
        book.active.append(["底物", "速度"])
        for number in range(400):
            book.active.append([number, number * 2])
        book.create_sheet("说明").append(["pH 7.4"])
        path = self.root / "数据.xlsx"
        book.save(path)
        result = extract_material(path)
        titles = [row.title for row in result.outline]
        self.assertEqual(titles[-1], "说明")
        self.assertTrue(all(title.startswith("速率 (") for title in titles[:-1]))
        self.assertTrue(result.units[0].startswith("# 速率 (1–"))
        self.assertIn("底物\t速度\n0\t0\n1\t2", result.units[0])
        self.assertLess(len(result.units), 6)
        self.assertEqual(result.notes, ("sheet_values",))

    def test_a_slide_is_its_own_words(self):
        from pptx import Presentation

        deck = Presentation()
        for number in (1, 2):
            slide = deck.slides.add_slide(deck.slide_layouts[1])
            slide.shapes.title.text = f"第{number}张"
            slide.placeholders[1].text = "要点"
        path = self.root / "课件.pptx"
        deck.save(path)
        result = extract_material(path)
        self.assertEqual(result.unit, "slide")
        self.assertEqual(result.units, ("第1张\n要点", "第2张\n要点"))
        self.assertEqual(result.notes, ("slides_text",))

    def test_a_picture_file_is_a_picture_not_an_instruction_to_a_model(self):
        path = self.root / "图.png"
        path.write_bytes(png())
        result = extract_material(path)
        [picture] = result.media
        self.assertEqual(result.units, (f"[图片 1: {picture.name}]",))

    def test_a_saved_web_page_reads_like_an_article(self):
        path = self.root / "页.html"
        path.write_text(
            "<html><head><title>酶</title><script>x()</script></head><body><h1>酶</h1>"
            f"<h2>米氏方程</h2><p>{SENTENCE * 3}</p><h2>抑制</h2><p>竞争性抑制使 Km 变大。</p></body></html>",
            encoding="utf-8",
        )
        result = extract_material(path)
        text = "\n".join(result.units)
        self.assertNotIn("<p>", text)
        self.assertNotIn("x()", text)
        self.assertEqual(result.content_format, "web_markdown")
        self.assertIn("米氏方程", [row.title for row in result.outline])

    def test_a_title_without_text_of_its_own_opens_the_first_section(self):
        path = self.root / "笔记.md"
        path.write_text("# 酶\n\n## 定义\n\n催化剂。\n\n## 抑制\n\nKm 变大。\n", encoding="utf-8")
        result = extract_material(path)
        self.assertEqual(result.units, ("# 酶\n\n## 定义\n\n催化剂。", "## 抑制\n\nKm 变大。"))
        self.assertEqual([(row.title, row.locator) for row in result.outline],
                         [("酶", 1), ("定义", 1), ("抑制", 2)])

    def test_a_separate_copy_is_told_apart_by_its_name(self):
        from deeptutor.api.routers import reading as routes

        store = ReadingStore(self.root / "store")
        catalog = ReadingCatalogStore(store.root)
        source = self.word(sections=1, paragraphs=1)

        def add(filename, *, reuse):
            return asyncio.run(routes._ingest_uploaded_document(store, source, filename=filename, reuse=reuse))

        with patch.object(routes, "_catalog", return_value=catalog):
            first = add("细胞讲义.docx", reuse=True)
            renamed = add("细胞讲义 修订.docx", reuse=False)
            same = add("细胞讲义.docx", reuse=False)
            again = add("细胞讲义.docx", reuse=False)
        self.assertEqual([row.title for row in (first, renamed, same, again)],
                         ["细胞讲义", "细胞讲义 修订", "细胞讲义 (2)", "细胞讲义 (3)"])
        self.assertEqual(renamed.filename, "细胞讲义 修订.docx")
        self.assertEqual(len({row.material_id for row in (first, renamed, same, again)}), 4)

    def test_what_is_left_out_is_told_to_the_learner_and_to_the_model(self):
        from openpyxl import Workbook

        book = Workbook()
        book.active.append(["a"])
        path = self.root / "表.xlsx"
        book.save(path)
        store = ReadingStore(self.root / "store")
        manifest = store.ingest(path)
        self.assertEqual(store.manifest(manifest.material_id).notes, ("sheet_values",))
        self.assertIn(READING_NOTES["sheet_values"], render_outline(store, manifest.material_id))


class WhyAFileIsRefused(ReadingFiles):
    def reason(self, name: str, content: bytes) -> str:
        path = self.root / name
        path.write_bytes(content)
        with self.assertRaises(ReadingError) as caught:
            ReadingStore(self.root / "store").ingest(path)
        return caught.exception.reason

    def test_every_refusal_names_its_reason(self):
        import pymupdf

        document = pymupdf.open()
        document.new_page().insert_text((30, 50), "text")
        locked = document.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
        for name, content, reason in (
            ("旧.doc", b"\xd0\xcf\x11\xe0" + b"0" * 600, "old_office"),
            ("旧.ppt", b"\xd0\xcf\x11\xe0" + b"0" * 600, "old_office"),
            ("x.exe", b"MZ" + b"0" * 60, "unsupported"),
            ("空.txt", b"", "no_text"),
            ("空白.txt", b" \n \n", "no_text"),
            ("坏.docx", b"not a zip", "damaged"),
            ("坏.pdf", b"%PDF-1.7 broken", "damaged"),
            ("坏.epub", b"not a zip", "damaged"),
            ("加密.pdf", locked, "locked"),
        ):
            with self.subTest(name):
                self.assertEqual(self.reason(name, content), reason)

    def test_a_damaged_pdf_is_not_kept_open(self):
        """Windows would tell the learner that DeepSteam is using the file."""
        gc.disable()
        self.addCleanup(gc.enable)
        self.assertEqual(self.reason("坏.pdf", b"%PDF-1.7 broken"), "damaged")
        path, opened = self.root / "坏.pdf", Path("/proc/self/fd")
        if opened.is_dir():  # Linux deletes an open file without a word.
            files = [os.readlink(entry) for entry in opened.iterdir() if os.path.lexists(entry)]
            self.assertNotIn(str(path.resolve()), files)
        path.unlink()

    def test_the_answer_carries_a_code_the_interface_can_translate(self):
        from deeptutor.api.routers.reading import _http_error

        answer = _http_error(ReadingError("旧.doc has unsupported extension", reason="old_office"))
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.detail["code"], "reading_import_failed")
        self.assertEqual(answer.detail["reason"], "old_office")

    def test_every_code_has_a_sentence_in_the_interface(self):
        source = (ROOT / "upstream/DeepTutor/web/lib/reading-notes.ts").read_text(encoding="utf-8")

        def codes(name):
            body = re.search(rf"{name}[^{{]*{{(.*?)\n}};", source, re.S).group(1)
            return set(re.findall(r"^  (\w+):", body, re.M))

        self.assertEqual(codes("const VIEW_NOTES"), set(READING_NOTES))
        self.assertEqual(codes("const IMPORT_REASONS"),
                         {"old_office", "unsupported", "locked", "damaged", "no_text", "too_large"})


class MaterialImportedByAnEarlierVersion(ReadingFiles):
    """Its layout is brought up to date and nothing the learner added is lost."""

    def setUp(self):
        super().setUp()
        self.store = ReadingStore(self.root / "store")
        self.source = self.word(sections=2, paragraphs=3)
        self.keep_original()
        rows = shared.extract_document(self.source)["units"]
        old = Extraction(
            units=tuple(shared.locator_label(row) + "\n" + row["text"] for row in rows),
            unit="section", extractor="shared-local",
        )
        with patch.object(extraction_module, "extract_material", return_value=old), \
                patch("deeptutor.reading.store.extract_material", return_value=old):
            self.material = self.store.ingest(self.source).material_id

    def keep_original(self):
        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        folder = self.store.root / ".document-sources" / digest
        folder.mkdir(parents=True)
        self.original = folder / self.source.name
        self.original.write_bytes(self.source.read_bytes())

    def mark(self, material, locator, quote):
        text = self.store.unit_text(material, locator)
        start = text.index(quote)
        return self.store.save_annotation(material, Annotation(
            annotation_id="", locator=locator, quote=quote, note="记住",
            selectors=(TextQuoteSelector(exact=quote, prefix=text[max(0, start - 8):start], suffix=""),
                       TextPositionSelector(start=start, end=start + len(quote))),
        ))

    def test_highlights_stay_on_the_words_they_marked(self):
        # Every paragraph ends with the same sentence: only the place tells them apart.
        old = next(locator for locator in range(1, 20)
                   if "第2节第3段" in self.store.unit_text(self.material, locator))
        self.mark(self.material, old, "底物浓度")
        self.assertTrue(upgrade_layout(self.store, self.material))
        [row] = self.store.annotations(self.material)
        text = self.store.unit_text(self.material, row.locator)
        position = next(item for item in row.selectors if isinstance(item, TextPositionSelector))
        self.assertEqual(text[position.start:position.end], "底物浓度")
        self.assertEqual(text[:position.start].rsplit("第", 2)[1:], ["2节", "3段。" + SENTENCE.split("底物浓度")[0]])
        self.assertEqual(row.note, "记住")
        self.assertEqual(row.material_revision, self.store.manifest(self.material).revision)

    def test_bookmarks_and_the_place_reached_move_along(self):
        for locator, label in ((3, "定义"), (4, "例子")):
            self.store.add_bookmark(self.material, locator, label)
        self.store.save_position(self.material, ReadingPosition(locator=8))
        self.assertTrue(upgrade_layout(self.store, self.material))
        manifest = self.store.manifest(self.material)
        self.assertEqual((manifest.unit_count, manifest.revision), (1, 2))
        [bookmark] = self.store.bookmarks(self.material)
        self.assertEqual((bookmark.locator, bookmark.label), (1, "定义 · 例子"))
        self.assertEqual(self.store.position(self.material).locator, 1)
        self.assertNotIn("Source location", self.store.unit_text(self.material, 1))

    def test_a_separate_copy_keeps_its_own_marks(self):
        ReadingCatalogStore(self.store.root).upsert_material(
            content_id=self.material, material_id="c0c0c0c0c0c0c0c0", filename="副本.docx", title="副本",
            source_kind=SourceKind.FILE, render_mode="text",
        )
        self.mark("c0c0c0c0c0c0c0c0", 3, "底物浓度")
        self.assertTrue(upgrade_layout(self.store, "c0c0c0c0c0c0c0c0"))
        self.assertEqual(self.store.annotations(self.material), [])
        self.assertEqual(len(self.store.annotations("c0c0c0c0c0c0c0c0")), 1)
        self.assertEqual(self.store.manifest(self.material).filename, self.source.name)

    def test_an_old_citation_and_an_old_question_find_the_passage(self):
        old = next(locator for locator in range(1, 20)
                   if "第2节第3段" in self.store.unit_text(self.material, locator))
        self.assertTrue(upgrade_layout(self.store, self.material))
        found = current_locator(self.store, self.material, 1, old)
        self.assertIn("第2节第3段", self.store.unit_text(self.material, found))
        # Regenerating an answer about the document as it was must not be refused.
        revision, viewport, record = resolve_media_revision(
            self.store, self.material, 1, {"locator": old, "selection": "底物浓度"}, replay=True)
        self.assertEqual((revision, viewport["locator"]), (2, found))
        self.assertEqual(viewport["selection"], "底物浓度")
        self.assertEqual(record["reason"], "new_layout")

    def test_it_happens_once_and_only_with_the_original_at_hand(self):
        kept = self.original.read_bytes()
        self.original.unlink()
        self.assertFalse(upgrade_layout(self.store, self.material))
        self.assertEqual(self.store.manifest(self.material).revision, 1)
        self.original.write_bytes(kept)
        self.assertTrue(upgrade_layout(self.store, self.material))
        self.assertFalse(upgrade_layout(self.store, self.material))
        self.assertEqual([row.revision for row in self.store.revisions(self.material)], [1])


class ACitationIntoAPageThatWasFetchedAgain(ReadingFiles):
    def test_it_follows_the_words_or_says_they_are_gone(self):
        store = ReadingStore(self.root / "store")
        page = dict(
            material_id="ab" * 8, filename="page.md", title="页", source_url="https://example.org/a",
            unit="section", extractor="web", content_format="web_markdown",
        )
        gone, kept = "这一段后来被作者整段删掉了。", "米氏方程描述速度与底物浓度的关系。"
        material = store.ingest_units(units=("# 旧\n\n" + gone, kept), **page).material_id
        store.ingest_units(units=("新的导言，比以前长一些。", "过渡。", kept), **page)
        self.assertEqual(store.manifest(material).revision, 2)
        self.assertEqual(current_locator(store, material, 1, 2), 3)
        self.assertIsNone(current_locator(store, material, 1, 1))


if __name__ == "__main__":
    unittest.main()
