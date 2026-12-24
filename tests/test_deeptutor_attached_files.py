"""Files attached to a conversation: what the model is told and what it can read (ADR 0034, ADR 0037)."""
from __future__ import annotations

import ast
import asyncio
import base64
import io
import os
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DEEPTUTOR = ROOT / "upstream" / "DeepTutor"
for _path in (ROOT, DEEPTUTOR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))


def attachment(name: str = "notes.pdf", text: str = "", **fields) -> dict:
    return {"id": "a1", "type": "file", "filename": name, "mime_type": "", "extracted_text": text, **fields}


def pdf(pages: list[str]) -> bytes:
    import pymupdf

    with pymupdf.open() as document:
        for text in pages:
            page = document.new_page()
            if text:
                page.insert_text((72, 72), text)
        return document.tobytes()


def word(lines: list[str]) -> bytes:
    import docx

    document = docx.Document()
    for line in lines:
        document.add_paragraph(line)
    file = io.BytesIO()
    document.save(file)
    return file.getvalue()


def epub(lines: list[str]) -> bytes:
    chapter = "".join(f"<p>{line}</p>" for line in lines)
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr("META-INF/container.xml", """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>
<rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>""")
        book.writestr("book.opf", """<?xml version="1.0"?>
<package version="3.0" xmlns="http://www.idpf.org/2007/opf"><manifest>
<item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>
<spine><itemref idref="c1"/></spine></package>""")
        book.writestr("c1.xhtml", f'<html xmlns="http://www.w3.org/1999/xhtml"><body>{chapter}</body></html>')
    return file.getvalue()


class KindsOfFiles(unittest.TestCase):
    def test_the_page_offers_every_kind_that_can_be_read(self):
        """It refused an EPUB book as an unknown kind of file, though the service reads one."""
        from deeptutor.utils.document_extractor import SUPPORTED_DOC_EXTENSIONS

        page = (DEEPTUTOR / "web/lib/doc-attachments.ts").read_text(encoding="utf-8")
        lists = re.findall(r"export const (?:OFFICE|TEXT_LIKE)_EXTS = \[(.*?)\] as const;", page, re.DOTALL)
        self.assertEqual(len(lists), 2)
        self.assertEqual(set(re.findall(r'"(\.\w+)"', "".join(lists))), set(SUPPORTED_DOC_EXTENSIONS))


class ManifestTests(unittest.TestCase):
    """The list of attached files that opens every turn."""

    def manifest(self, *records, prior=(), host=True) -> str:
        from deeptutor.services.session import source_inventory as sources

        class Store:
            async def get_messages(self, _session_id):
                return [{"id": 1, "role": "user", "content": "", "attachments": list(prior), "metadata": {}}]

        async def build():
            return await sources.build_inventory(
                Store(), session_id="", leaf_message_id=None, current_turn_ordinal=2,
                fresh_attachment_records=records, fresh_notebook_records=[],
                fresh_book_references=[], fresh_history_session_ids=[], fresh_question_entry_ids=[],
            )

        with mock.patch.dict(os.environ, {"DEEPSTEAM_HARNESS_CORE": "1" if host else "0"}):
            text, self.index = sources.render_manifest(asyncio.run(build()))
        return text

    def test_a_short_handout_is_shown_whole(self):
        body = "Enzymes lower the activation energy. " * 100
        manifest = self.manifest(attachment(text=body))
        self.assertIn(body.strip(), manifest)
        self.assertNotIn("length:", manifest.split("\n\n", 1)[1])

    def test_a_long_document_says_how_much_is_missing_and_how_to_read_it(self):
        body = "x" * 50_000
        manifest = self.manifest(attachment(text=body))
        self.assertIn("length: 50000 characters", manifest)
        self.assertIn("read_source", manifest)
        self.assertLess(len(manifest), 5000)
        self.assertEqual(self.index["at-a1"], body)
        # Nobody reads ahead for the model in DeepSteam's execution service.
        self.assertNotIn("Investigator", manifest)

    def test_several_files_stay_inside_one_message(self):
        records = [attachment(f"{n}.txt", str(n) * 5900, id=f"f{n}") for n in range(8)]
        self.assertLess(len(self.manifest(*records)), 32_000)

    def test_a_long_pdf_is_there_to_its_last_page(self):
        """A message keeps 150,000 characters of it; the model read as far as that and no further."""
        from deeptutor.services.session import attachment_reading as reading
        from deeptutor.services.session import source_inventory as sources
        from deeptutor.utils.document_extractor import within_quota

        whole = "\n\n".join(f"--- Page {n} ---\n第 {n} 页讲第 {n} 种酶。" for n in range(1, 301))
        kept, _ = within_quota(whole, 2_000)
        read = {"text": whole, "engine": reading.DOCUMENT_PARSING_ENGINE_TEXT_ONLY, "path": "chat/long.pdf"}

        async def text_of(file):
            self.assertEqual(file.metadata["path"], "chat/long.pdf")
            return reading.FileText(read["text"])

        for patch in (mock.patch.object(reading, "_text_of", text_of),
                      mock.patch.object(reading, "get_parse_service",
                                        lambda: SimpleNamespace(active_engine=lambda: read["engine"])),
                      mock.patch.object(sources, "attachment_file", lambda *_: read["path"])):
            patch.start()
            self.addCleanup(patch.stop)
        long = attachment("long.pdf", kept)
        for given in ({"prior": [long]}, {}):
            manifest = self.manifest(*([] if given else [long]), **given)
            self.assertEqual(self.index["at-a1"], whole)
            self.assertIn(f"length: {len(whole)} characters", manifest)
        self.assertIn("from the beginning to its end", manifest)
        # The marks of its pictures stay on their pages.
        marked = whole.replace("第 2 种酶。", "第 2 种酶。\n[图片 1: image-01.jpg]")
        self.manifest(attachment("long.pdf", within_quota(marked, 2_000)[0]))
        self.assertEqual(self.index["at-a1"], marked)
        # A version before this one read the same file a little differently.
        older, newer = (whole.replace("第 2 种酶。", f"第 2 种酶，每毫升 {count} 个。") for count in ("106", "10⁶"))
        with mock.patch.dict(read, {"text": newer}):
            self.manifest(attachment("long.pdf", within_quota(older, 2_000)[0]))
            self.assertEqual(self.index["at-a1"], older)
        # Positions that the model knows must stay true, and what is not cut needs no look at the file.
        for change in ({"text": "An other reader wrote this. " * 900}, {"text": ""}, {"engine": "mineru"}, {"path": ""}):
            with self.subTest(change), mock.patch.dict(read, change):
                self.manifest(long)
                self.assertEqual(self.index["at-a1"], kept)

    def test_every_other_long_file_is_there_to_its_end(self):
        """Word, text and EPUB files ended at the same place as a PDF; a second file could have no text at all."""
        from deeptutor.services import storage
        from deeptutor.services.session import attachment_reading as reading
        from deeptutor.services.session import source_inventory as sources
        from deeptutor.services.session.attachment_parsing import reading_state
        from deeptutor.utils import document_extractor as documents

        lines = [f"第{n}节：编号{n}的内容，讲的是第{n}种酶。" for n in range(1, 401)]
        made = {"笔记.txt": "\n".join(lines).encode(), "讲义.docx": word(lines), "课本.epub": epub(lines)}
        with tempfile.TemporaryDirectory() as directory:
            root, sent = Path(directory), []
            for name, data in made.items():
                (root / name).write_bytes(data)
                sent.append({"id": name, "type": "file", "filename": name, "base64": base64.b64encode(data).decode()})
            path_of = lambda _session, row: row["filename"]  # noqa: E731
            for patch in (mock.patch.object(reading, "attachment_file", path_of),
                          mock.patch.object(sources, "attachment_file", path_of),
                          mock.patch.object(storage, "attachment_workspace_root", return_value=root)):
                patch.start()
                self.addCleanup(patch.stop)
            limits = (10**7, 10**7, 3_000, 4_000)
            with mock.patch.object(documents, "_current_limits", return_value=limits):
                _, records = documents.extract_documents_from_records(sent)
            self.assertNotIn(lines[-1], "".join(row["extracted_text"] for row in records))
            for given in ({}, {"prior": records}):
                self.manifest(*([] if given else records), **given)
                for row in records:
                    with self.subTest(row["filename"], **{"asked later": bool(given)}):
                        self.assertEqual([line for line in lines if line not in self.index[f"at-{row['id']}"]], [])
            # Only a mode that keeps to the text of the message has to warn the learner.
            self.assertEqual([reading_state(row)[0] for row in records], ["partial", "partial", "failed"])
            open_to_the_end = [reading.rest_is_readable("s1", row) for row in records]
            self.assertEqual(open_to_the_end, [True] * 3)
            self.assertIsNone(reading_state(records[0], reads_on=True))
            # Without the file there is still what the message had.
            for row in records:
                (root / row["filename"]).unlink()
            self.manifest(*records)
            self.assertEqual(self.index["at-笔记.txt"], records[0]["extracted_text"])

    def test_an_earlier_file_is_listed_with_its_length(self):
        manifest = self.manifest(prior=[attachment(text="y" * 900)])
        self.assertIn("previously attached (turn 1)", manifest)
        self.assertIn("length: 900 characters", manifest)

    def test_the_native_loop_keeps_its_own_manifest(self):
        manifest = self.manifest(attachment(text="z" * 5000), host=False)
        self.assertIn("Context Investigator", manifest)
        self.assertNotIn("read_source", manifest)

    def test_an_unreadable_file_carries_its_reason(self):
        reason = "This PDF requires a password. Decrypt a copy before reading."
        self.assertIn("requires a password", self.manifest(attachment(extraction_error=reason)))
        self.assertIn("saved as .docx", self.manifest(attachment("old.doc")))
        self.assertIn(".zip files have no text reader", self.manifest(attachment("pack.zip")))
        # The same reason is there when the learner asks about the file later.
        self.assertIn("requires a password", self.manifest(prior=[attachment(extraction_error=reason)]))

    def test_the_answer_check_agrees_on_what_was_shown_whole(self):
        from deeptutor.services.session.source_inventory import MANIFEST_WHOLE_CHARS
        from integration import evidence_guard

        self.assertEqual(evidence_guard._PREVIEW_CHARS, MANIFEST_WHOLE_CHARS)
        shown = SimpleNamespace(sidebar_context="", metadata={}, source_manifest=self.manifest(attachment(text="a" * 5000)))
        cut = SimpleNamespace(sidebar_context="", metadata={}, source_manifest=self.manifest(attachment(text="a" * 50_000)))
        self.assertTrue(evidence_guard._source_in_prompt(shown))
        self.assertFalse(evidence_guard._source_in_prompt(cut))

    def test_the_original_is_named_by_its_place_in_the_workspace(self):
        from deeptutor.services import storage
        from deeptutor.services.session import source_inventory as sources

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            stored = root / "chat" / "attachments" / "s1" / "a1_data.xlsx"
            stored.parent.mkdir(parents=True)
            stored.write_bytes(b"x")
            store = SimpleNamespace(resolve_path=lambda **_: stored)
            with mock.patch.dict(os.environ, {"DEEPSTEAM_HARNESS_CORE": "1"}), \
                    mock.patch.object(storage, "attachment_workspace_root", return_value=root), \
                    mock.patch.object(storage, "get_attachment_store", return_value=store):
                self.assertEqual(sources.attachment_file("s1", attachment("data.xlsx")),
                                 "chat/attachments/s1/a1_data.xlsx")
            # A folder outside the workspace is not something the file tools can open.
            with mock.patch.dict(os.environ, {"DEEPSTEAM_HARNESS_CORE": "1"}), \
                    mock.patch.object(storage, "attachment_workspace_root", return_value=None):
                self.assertEqual(sources.attachment_file("s1", attachment("data.xlsx")), "")


class ReadSourceTests(unittest.TestCase):
    """One tool result never carries a whole textbook."""

    def setUp(self):
        self.text = "".join(f"第{n}条：编号{n}的说明，讲的是第{n}种酶。\n" for n in range(1, 7000))

    def read(self, **arguments):
        from deeptutor.tools.builtin import ReadSourceTool

        return asyncio.run(ReadSourceTool().execute(source_id="at-a1", _source_index={"at-a1": self.text}, **arguments))

    def test_a_long_source_comes_in_pages_that_add_up(self):
        from deeptutor.tools.source_pages import SOURCE_PAGE_CHARS

        offset, parts = 0, []
        while offset is not None:
            result = self.read(offset=offset)
            self.assertTrue(result.success)
            self.assertLess(len(result.content), SOURCE_PAGE_CHARS + 300)
            parts.append(result.content.split("]\n", 1)[1])
            offset = result.metadata["next_offset"]
        self.assertEqual("".join(parts), self.text)

    def test_a_model_with_a_large_window_gets_more_at_once(self):
        from deeptutor.tools.source_pages import page_size

        sizes = [page_size(window) for window in (16_000, 65_536, 200_000, 400_000, 1_000_000)]
        self.assertEqual(sizes, [24_000, 24_000, 40_000, 80_000, 150_000])
        first = self.read(_page_chars=150_000)
        rest = self.read(_page_chars=150_000, offset=first.metadata["next_offset"])
        self.assertIsNone(rest.metadata["next_offset"])
        self.assertEqual("".join(part.content.split("]\n", 1)[1] for part in (first, rest)), self.text)

    def test_reading_past_the_end_says_so(self):
        self.assertIn("nothing is left to read", self.read(offset=len(self.text)).content)

    def test_a_text_that_was_cut_says_where_the_rest_is(self):
        from deeptutor.utils.document_extractor import within_quota

        length = len(self.text)
        self.text, _ = within_quota(within_quota(self.text, 90_000)[0], 30_000)
        self.assertIn(f"truncated, {length} chars total", self.text)
        for offset in (25_000, len(self.text)):
            said = self.read(offset=offset).content
            self.assertIn("Open its `file`", said)
            self.assertNotIn("This is the end of the source", said)

    def test_pages_are_opened_by_their_numbers(self):
        self.text = "封面\n" + "\n".join(f"--- Page {n} ---\n第{n}页讲第{n}种酶。" for n in range(1, 41))
        result = self.read(pages="第 12–13、30 页")
        self.assertTrue(result.content.startswith("[pages 12–13, 30 of a source with "))
        for page in range(1, 41):
            self.assertEqual(f"第{page}页讲" in result.content, page in {12, 13, 30}, page)
        self.assertIsNone(result.metadata["next_offset"])
        self.assertIn("第40页讲", self.read(pages="39-50").content)
        self.assertIn("has the pages 1 to 40", self.read(pages="41").content)

    def test_pages_that_do_not_fit_are_read_on_from_there(self):
        self.text = "\n".join(f"--- Page {n} ---\n" + f"第{n}页。" * 200 for n in range(1, 41))
        first = self.read(pages="5-9", _page_chars=2_000)
        offset = first.metadata["next_offset"]
        self.assertIn(f"offset={offset}", first.content)
        self.assertTrue(self.text[offset:].startswith(("第6页", "--- Page 7", "第7页")), self.text[offset:][:20])

    def test_a_source_without_pages_says_so(self):
        self.assertIn("no numbered pages", self.read(pages="12").content)

    def test_a_short_source_is_returned_as_it_is(self):
        self.text = "A short note."
        self.assertEqual(self.read().content, "A short note.")

    def test_a_passage_is_found_without_reading_everything(self):
        result = self.read(query="第3456条")
        self.assertIn("第3456条：编号3456的说明", result.content)
        self.assertLess(len(result.content), 2000)

    def test_words_that_do_not_stand_together_are_still_found(self):
        self.text = "前言。\n" * 3000 + "底物浓度升高时，反应速度先快后慢。\n" + "附录。\n" * 3000
        self.assertIn("先快后慢", self.read(query="底物浓度怎样影响反应速度").content)
        self.text = "intro\n" * 3000 + "The Km value equals half of Vmax.\n" + "end\n" * 3000
        self.assertIn("half of Vmax", self.read(query="Vmax and Km").content)

    def test_a_phrase_that_the_source_does_not_hold_is_named_as_such(self):
        self.text = "前言。\n" * 3000 + "氧化还原反应需要辅酶。\n" + "The Krebs cycle runs here.\n" * 2
        for query in ("氧化磷酸化", "pyruvate cycle"):
            content = self.read(query=query).content
            self.assertIn(f"{query!r} does not occur in this source as written", content)
            self.assertIn("places with parts of it", content)
        self.assertNotIn("does not occur", self.read(query="Krebs cycle").content)

    def test_a_phrase_is_found_where_a_line_ends_inside_it(self):
        self.text = "前言。\n" * 3000 + "这里讲氧化磷\n酸化。\nSee oxidative phosphory-\nlation and the Krebs\ncycle.\n"
        for query in ("氧化磷酸化", "oxidative phosphorylation", "Krebs cycle"):
            result = self.read(query=query)
            self.assertIn("1 of 1 matching places", result.content)
            self.assertNotIn("does not occur", result.content)

    def test_a_search_without_a_hit_says_so(self):
        result = self.read(query="quantum chromodynamics")
        self.assertIn("Nothing in this source matches", result.content)
        self.assertEqual(result.metadata["matches"], 0)


class ExtractionTests(unittest.TestCase):
    """A file that cannot be read says why."""

    def extract(self, name: str, data: bytes) -> dict:
        from deeptutor.utils.document_extractor import extract_documents_from_records

        record = {"id": "a1", "type": "file", "url": "", "filename": name, "mime_type": "",
                  "base64": base64.b64encode(data).decode()}
        return extract_documents_from_records([record])[1][0]

    def test_page_numbers_alone_are_not_text(self):
        record = self.extract("scan.pdf", pdf(["", ""]))
        self.assertFalse(record.get("extracted_text"))
        self.assertIn("no text layer", record["extraction_error"])

    def test_a_pdf_with_text_is_read(self):
        record = self.extract("notes.pdf", pdf(["Km is a constant.", ""]))
        self.assertIn("Km is a constant.", record["extracted_text"])
        self.assertNotIn("extraction_error", record)

    def test_an_empty_or_damaged_file_is_named_as_such(self):
        self.assertIn("empty", self.extract("notes.txt", b"")["extraction_error"])
        self.assertTrue(self.extract("notes.pdf", b"%PDF-1.4 broken")["extraction_error"])


class ChatPdfTests(unittest.TestCase):
    """The document reader renders page pictures one by one; a chat turn needs none of them."""

    def test_chat_asks_for_the_text_only(self):
        from deeptutor.services.session import attachment_parsing

        parse = mock.Mock(return_value=SimpleNamespace(
            markdown="--- Page 1 ---\nKm\n\n![Source image](images/source-1.png)\n\n--- Page 2 ---\nVmax"))
        with mock.patch.object(attachment_parsing, "get_parse_service", return_value=SimpleNamespace(parse=parse)):
            records, _ = asyncio.run(attachment_parsing.parse_chat_pdf_attachments(
                [attachment("book.pdf")], session_id="s", document_texts=[],
                attachment_store=SimpleNamespace(resolve_path=lambda **_: Path("book.pdf"))))
        self.assertIs(parse.call_args.kwargs["pictures"], False)
        self.assertNotIn("images/", records[0]["extracted_text"])
        self.assertIn("Vmax", records[0]["extracted_text"])

    def test_the_parsed_text_takes_the_place_of_the_note_that_none_was_found(self):
        from deeptutor.services.session import attachment_parsing

        parse = mock.Mock(return_value=SimpleNamespace(markdown="识别出的正文"))
        first_reading = [f"[File: 扫描.pdf {dash} could not be read: no text layer]" for dash in "—-"]
        for note in first_reading:
            with mock.patch.object(attachment_parsing, "get_parse_service", return_value=SimpleNamespace(parse=parse)):
                _, texts = asyncio.run(attachment_parsing.parse_chat_pdf_attachments(
                    [attachment("扫描.pdf")], session_id="s", document_texts=[note, "[File: b.txt]\n正文"],
                    attachment_store=SimpleNamespace(resolve_path=lambda **_: Path("扫描.pdf"))))
            self.assertEqual(texts, ["[File: 扫描.pdf]\n识别出的正文", "[File: b.txt]\n正文"])

    def test_two_pdfs_of_one_name_keep_a_text_each(self):
        from deeptutor.services.session import attachment_parsing

        texts = {"a1": "上册的正文", "a2": "下册的正文"}
        parse = mock.Mock(side_effect=lambda path, **_: SimpleNamespace(markdown=texts[Path(path).name]))
        with mock.patch.object(attachment_parsing, "get_parse_service", return_value=SimpleNamespace(parse=parse)):
            _, contexts = asyncio.run(attachment_parsing.parse_chat_pdf_attachments(
                [attachment("讲义.pdf"), attachment("讲义.pdf", id="a2")], session_id="s",
                document_texts=["[File: 讲义.pdf]\n上", "[File: b.txt]\n正文", "[File: 讲义.pdf]\n下"],
                attachment_store=SimpleNamespace(resolve_path=lambda **key: Path(key["attachment_id"]))))
        self.assertEqual(contexts, [
            "[File: 讲义.pdf]\n上册的正文", "[File: b.txt]\n正文", "[File: 讲义.pdf]\n下册的正文"])

    def test_the_text_only_parse_leaves_page_pictures_out_and_keeps_its_own_cache(self):
        from deeptutor.services.parsing.engines.text_only.engine import TextOnlyParser
        from deeptutor.services.parsing.service import ParseService
        from integration import shared_document_extraction as shared

        seen = []

        def extract(_source, *, include_assets=True, on_output=None):
            seen.append(include_assets)
            return {}

        def write(_result, workdir, stem):
            (workdir / f"{stem}.md").write_text("text", encoding="utf-8")

        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(shared, "extract_document", extract), \
                mock.patch.object(shared, "write_parser_artifacts", write), \
                mock.patch.object(shared, "reader_signature", return_value="r"), \
                mock.patch.object(shared, "runtime_ready", return_value=True):
            source = Path(directory) / "book.pdf"
            source.write_bytes(b"%PDF-1.4")
            service = ParseService(Path(directory) / "cache")
            for pictures in (False, False, True, True):
                self.assertEqual(service.parse(source, engine="text_only", pictures=pictures).markdown, "text")
            self.assertEqual(seen, [False, True])
            # Once the pictures exist, a caller that reads text reuses that parse.
            other = Path(directory) / "other.pdf"
            other.write_bytes(b"%PDF-1.5")
            service.parse(other, engine="text_only")
            service.parse(other, engine="text_only", pictures=False)
            self.assertEqual(seen, [False, True, True])
        self.assertNotEqual(TextOnlyParser().text_config({}), {})


class PartnerFileTests(unittest.TestCase):
    def test_a_partner_is_told_about_a_file_it_cannot_read(self):
        from deeptutor.services.partners import runtime
        from deeptutor.services.session.source_inventory import SourceEntry, SourceInventory

        with tempfile.TemporaryDirectory() as directory, mock.patch.object(runtime, "_MAX_MEDIA_BYTES", 10):
            path = Path(directory) / "book.pdf"
            path.write_bytes(b"%PDF-1.4 and more")
            runner = object.__new__(runtime.PartnerRunner)
            runner.partner_id = "p"
            _, records = runner._attachments_from_media([str(path)])
        self.assertIn("larger than", records[0]["extraction_error"])
        inventory = SourceInventory()
        runner._add_attachment_source(inventory, records[0], fresh=True, first_seen_turn=1, source_entry_cls=SourceEntry)
        self.assertIn("larger than", inventory.entries[0].availability_note)

    def test_a_scanned_pdf_goes_to_the_reader_with_ocr(self):
        from deeptutor.services import parsing
        from deeptutor.services.partners.runtime import PartnerRunner

        record = {"type": "pdf", "path": "scan.pdf", "extraction_error": "no text layer"}
        reader = SimpleNamespace(parse=mock.Mock(return_value=SimpleNamespace(markdown="recognized text")))
        with mock.patch.object(parsing, "get_parse_service", return_value=reader):
            PartnerRunner._read_scanned_pdf(record)
        self.assertEqual(record["extracted_text"], "recognized text")
        self.assertNotIn("extraction_error", record)


class BackendLaunchTests(unittest.TestCase):
    def test_the_backend_takes_every_attachment_the_composer_allows(self):
        """uvicorn's own limit is 16 MB, below one 20 MB file sent as base64."""
        from deeptutor.services.config.runtime_settings import DEFAULT_SYSTEM_SETTINGS, compute_ws_max_size

        tree = ast.parse((ROOT / "scripts" / "deeptutor_backend.py").read_text(encoding="utf-8"))
        run = next(node for node in ast.walk(tree) if isinstance(node, ast.Call)
                   and isinstance(node.func, ast.Attribute) and node.func.attr == "run")
        options = {keyword.arg: ast.unparse(keyword.value) for keyword in run.keywords}
        self.assertEqual(options["ws_max_size"], "get_ws_max_size()")
        # The server must not close an idle connection before its clients do.
        self.assertEqual(options["timeout_keep_alive"], "HTTP_KEEP_ALIVE_TIMEOUT")
        total = DEFAULT_SYSTEM_SETTINGS["chat_attachment_max_total_mb"] * 1024 * 1024
        self.assertGreater(compute_ws_max_size(total), total * 4 // 3)


if __name__ == "__main__":
    unittest.main()
