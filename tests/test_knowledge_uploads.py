"""What is uploaded to a knowledge base stays, under names a person can read.

An upload never replaces another document, an archive keeps its folders and its
Chinese names, and an upload that is refused leaves nothing behind.
"""
from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "upstream/DeepTutor/web"
for place in (ROOT, ROOT / "upstream/DeepTutor"):
    if str(place) not in sys.path:
        sys.path.insert(0, str(place))

from fastapi import BackgroundTasks, HTTPException  # noqa: E402
from starlette.datastructures import UploadFile  # noqa: E402

with mock.patch("deeptutor.services.config.load_config_with_main", return_value={}):
    from deeptutor.api.routers import knowledge  # noqa: E402

from deeptutor.knowledge import uploads  # noqa: E402
from deeptutor.services.parsing import service as parsing  # noqa: E402
from deeptutor.services.rag.file_routing import FileTypeRouter  # noqa: E402
from deeptutor.utils import archive_extractor  # noqa: E402
from deeptutor.utils.archive_names import member_names  # noqa: E402
from deeptutor.utils.document_validator import DocumentValidator  # noqa: E402

DOCUMENTS = {".txt", ".pdf", ".docx"}


class NameOf(zipfile.ZipInfo):
    """A member whose name is bytes of an old code page, as Windows writes it."""

    encoding = "gbk"

    def _encodeFilenameFlags(self):
        return self.filename.encode(self.encoding), self.flag_bits & ~0x800


def archive(members: dict[str, str], encoding: str | None = None) -> bytes:
    """A ZIP archive; with ``encoding`` it does not say how its names are written."""
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w", zipfile.ZIP_DEFLATED) as handle:
        for name, text in members.items():
            info = NameOf(name) if encoding else zipfile.ZipInfo(name)
            if encoding:
                info.encoding = encoding
            handle.writestr(info, text, zipfile.ZIP_DEFLATED)
    return content.getvalue()


def upload(name: str, content: str | bytes) -> UploadFile:
    data = content.encode("utf-8") if isinstance(content, str) else content
    return UploadFile(io.BytesIO(data), filename=name)


class TypesThatAreOffered(unittest.TestCase):
    """The page once said "301 types", and called an old .ppt damaged afterwards."""

    def setUp(self):
        engine = mock.patch.object(parsing.ParseService, "active_engine", lambda _: self.engine)
        self.engine = "text_only"
        engine.start()
        self.addCleanup(engine.stop)
        installed = mock.patch.object(
            parsing, "is_engine_available", lambda name: name in ("text_only", "tika")
        )
        installed.start()
        self.addCleanup(installed.stop)

    def offered(self) -> set[str]:
        policy = asyncio.run(knowledge.get_supported_file_types())
        self.assertFalse(policy.allow_any_extension)
        return set(policy.extensions)

    def test_only_what_can_be_read_on_this_computer_is_offered(self):
        offered = self.offered()
        self.assertLessEqual({".pdf", ".docx", ".pptx", ".xlsx", ".png", ".md", ".zip"}, offered)
        self.assertFalse(offered & {".ppt", ".doc", ".rar", ".mkv", ".exe"})
        reader = parsing.ParseService()
        for extension in offered - {".zip"}:
            with self.subTest(extension):
                self.assertTrue(reader.supports(f"课件{extension}"))

    def test_an_installed_stand_in_adds_its_types(self):
        with mock.patch.object(
            parsing, "is_engine_available", lambda name: name in ("text_only", "markitdown")
        ):
            self.assertIn(".xls", self.offered())
            engine, *_ = parsing._find_fallback_engine("成绩.xls", "text_only")
        self.assertEqual(engine, "markitdown")

    def test_a_server_that_nobody_chose_is_not_asked(self):
        self.assertIsNone(parsing._find_fallback_engine("课件.ppt", "text_only"))
        self.engine = "tika"
        self.assertTrue(asyncio.run(knowledge.get_supported_file_types()).allow_any_extension)

    def test_a_file_of_a_folder_that_cannot_be_read_is_found_and_named(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("课件.ppt", "笔记.md", "~$课件.docx", "Thumbs.db", ".git/config.json"):
                path = Path(folder) / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"\xd0\xcf\x11\xe0\x00")
            found = FileTypeRouter.collect_supported_files(folder, recursive=True)
            self.assertEqual({path.name for path in found}, {"课件.ppt", "笔记.md"})
            split = FileTypeRouter.classify_files([str(path) for path in found])
        self.assertEqual([Path(path).name for path in split.unsupported], ["课件.ppt"])

    def test_pageindex_takes_the_types_of_its_own_service(self):
        self.assertEqual(knowledge._accepted_extensions("pageindex-oss"), {".pdf"})
        self.assertIn(".doc", knowledge._accepted_extensions("pageindex"))

    def test_what_programs_leave_in_a_folder_is_nobodys_document(self):
        # The same names as in tests/knowledge-helpers.test.ts of the page.
        for name in ("a/.DS_Store", ".obsidian/app.json", "__MACOSX/a.txt", "a/~$b.docx"):
            self.assertTrue(DocumentValidator.left_by_a_program(name), name)
        for name in ("a/b.txt", "../a.txt", "./a.txt", "第1.2节/a.txt"):
            self.assertFalse(DocumentValidator.left_by_a_program(name), name)


class NamesInAnArchive(unittest.TestCase):
    def names(self, *names: str, encoding: str) -> list[str]:
        data = archive(dict.fromkeys(names, "x"), encoding)
        return member_names(zipfile.ZipFile(io.BytesIO(data)).infolist())

    def test_a_name_is_read_in_the_code_page_of_the_computer_that_packed_it(self):
        for encoding, names in {
            "gbk": [
                "第一章 蛋白质/课件.pdf",
                "第二章 酶/嘌呤与嘧啶（1）.pdf",
                "notes.txt",
            ],
            "utf-8": ["第一章 蛋白质/课件.pdf", "Résumé.pdf"],
            "cp932": ["生化学/第１章 タンパク質.pdf", "生化学/酵素の働き.pdf"],
            "cp950": ["生物化學/第一章 蛋白質.pdf", "筆記.txt"],
        }.items():
            with self.subTest(encoding):
                self.assertEqual(self.names(*names, encoding=encoding), names)

    def test_one_short_name_is_enough(self):
        # The two bytes of 酶 are the letter ø in UTF-8.
        for name in (
            "酶.pdf",
            "DNA酶.pdf",
            "通知.txt",
            "图1.pdf",
            "第1章.pdf",
            "細胞生物學.pdf",
        ):
            with self.subTest(name):
                self.assertEqual(self.names(name, encoding="gbk"), [name])

    def test_accents_of_a_western_computer_do_not_become_characters(self):
        for name in (
            "Körper.pdf",
            "Größe.pdf",
            "für.txt",
            "año.txt",
            "élève.txt",
            "Übung 3.pdf",
        ):
            with self.subTest(name):
                self.assertEqual(self.names(name, encoding="cp437"), [name])


class Uploads(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.raw = Path(folder.name) / "生化" / "raw"

    def save(self, *files: UploadFile, **options) -> uploads.UploadBatch:
        return knowledge._save_uploaded_files(list(files), self.raw, DOCUMENTS, **options)

    def stored(self) -> dict[str, str]:
        return {
            path.relative_to(self.raw).as_posix(): path.read_text("utf-8")
            for path in self.raw.rglob("*")
            if path.is_file()
        }

    def test_another_document_of_the_same_name_is_kept_beside_the_first(self):
        self.save(upload("课件.txt", "去年的"))
        batch = self.save(upload("课件.txt", "今年的"))
        self.assertEqual(self.stored(), {"课件.txt": "去年的", "课件 (2).txt": "今年的"})
        self.assertEqual(batch.files, ["课件 (2).txt"])
        self.assertEqual(
            batch.report["renamed"], [{"path": "课件 (2).txt", "conflicts_with": "课件.txt"}]
        )

    def test_the_same_document_is_not_stored_again_but_can_still_be_indexed(self):
        self.save(upload("课件.txt", "一"), upload("课件.txt", "二"))
        batch = self.save(upload("课件.txt", "二"))
        self.assertEqual(len(self.stored()), 2)
        self.assertEqual(batch.files, [])
        self.assertEqual(batch.report["duplicates"], ["课件 (2).txt"])
        # The last run may have failed before it came to this file.
        self.assertEqual(batch.paths, [str(self.raw / "课件 (2).txt")])

    def test_an_archive_keeps_its_folders_so_that_every_chapter_arrives(self):
        course = {
            "生化/第一章/课件.txt": "蛋白质",
            "生化/第二章/课件.txt": "酶",
            "__MACOSX/生化/._课件.txt": "x",
            "生化/~$课件.docx": "x",
            "生化/第一章/desktop.ini": "x",
        }
        batch = self.save(upload("生化.zip", archive(course, "gbk")))
        self.assertEqual(
            self.stored(),
            {"生化/第一章/课件.txt": "蛋白质", "生化/第二章/课件.txt": "酶"},
        )
        # What Windows, macOS and Word leave in a folder is nobody's document.
        self.assertEqual(batch.report, {"duplicates": [], "renamed": [], "rejected": []})

    def test_what_an_archive_holds_and_the_base_cannot_take_is_named(self):
        names = ("课件.txt", "视频.mp4", "旧.zip", "../../逃.txt")
        batch = self.save(upload("资料.zip", archive(dict.fromkeys(names, "x"))))
        self.assertEqual(self.stored(), {"课件.txt": "x"})
        self.assertEqual(
            {item["file"]: item["reason"] for item in batch.report["rejected"]},
            {
                "视频.mp4": archive_extractor.UNSUPPORTED,
                "旧.zip": archive_extractor.NESTED,
                "../../逃.txt": archive_extractor.UNSAFE,
            },
        )

    def test_a_film_among_the_slides_does_not_cost_the_slides(self):
        course = archive({"课件.txt": "x", "录像.mp4": "x" * 100_000})
        batch = self.save(upload("生化.zip", course))
        self.assertEqual(batch.files, ["课件.txt"])
        self.assertEqual(
            batch.report["rejected"],
            [{"file": "录像.mp4", "reason": archive_extractor.UNSUPPORTED}],
        )

    def test_one_damaged_member_does_not_cost_the_others(self):
        data = bytearray(archive({"好.txt": "好" * 50, "坏.txt": "坏" * 50}))
        data[data.index("坏.txt".encode()) + len("坏.txt".encode())] ^= 0xFF
        batch = self.save(upload("资料.zip", bytes(data)))
        self.assertEqual(list(self.stored()), ["好.txt"])
        self.assertEqual(
            batch.report["rejected"], [{"file": "坏.txt", "reason": archive_extractor.DAMAGED}]
        )

    def test_a_refused_upload_takes_back_its_own_files_and_no_others(self):
        self.save(upload("课件.txt", "一"))
        with self.assertRaises(HTTPException) as refused:
            self.save(
                upload("课件.txt", "一"),
                upload("新.txt", "新"),
                upload("第一章.txt", "x"),
                upload("坏.zip", b"no archive"),
                rel_paths=["", "", "大一/生化/第一章.txt", ""],
            )
        self.assertEqual(refused.exception.status_code, 400)
        self.assertEqual(self.stored(), {"课件.txt": "一"})
        self.assertEqual([path.name for path in self.raw.iterdir()], ["课件.txt"])

    def test_a_path_that_is_too_long_costs_the_folders_and_not_the_document(self):
        real = uploads.store_document

        def as_windows_does(source, wanted, **options):
            if len(str(wanted.relative_to(self.raw))) > 40:
                raise FileNotFoundError(2, "No such file or directory", str(wanted))
            return real(source, wanted, **options)

        folder = "一个相当长的文件夹的名字"
        long_name = "名" * 40 + ".txt"
        with mock.patch.object(uploads, "store_document", as_windows_does):
            batch = self.save(
                upload("短.txt", "x"),
                upload("深.txt", "深"),
                upload(long_name, "x"),
                rel_paths=["", f"{folder}/{folder}/{folder}/深.txt", ""],
            )
        self.assertEqual(batch.files, ["短.txt", "深.txt"])
        self.assertEqual(
            batch.report["rejected"], [{"file": long_name, "reason": uploads.PATH_TOO_LONG}]
        )
        self.assertFalse((self.raw / folder).exists())

    def test_an_engine_that_knows_files_by_name_gets_a_name_for_each(self):
        course = archive({"第一章/课件.txt": "蛋白质", "第二章/课件.txt": "酶"})
        batch = self.save(upload("生化.zip", course), provider="lightrag")
        self.assertEqual(batch.files, ["第一章/课件.txt", "第二章/课件 (2).txt"])


class Bases(unittest.TestCase):
    """The real routes with the real list of bases; only the indexing is left out."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.manager = knowledge.KnowledgeBaseManager(base_dir=str(self.base))
        for name, value in {
            "get_kb_manager": lambda: self.manager,
            "_current_kb_base_dir": lambda: self.base,
            "_assert_provider_ready": lambda provider: None,
        }.items():
            patch = mock.patch.object(knowledge, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    async def create(self, *files: UploadFile) -> dict:
        return await knowledge._create_knowledge_base_owned(
            BackgroundTasks(), "生化", list(files), "llamaindex", "", "", None, "", ""
        )

    async def add(self, *files: UploadFile, folder: str | None = None) -> tuple[dict, list[str]]:
        """What the page is told, and the documents that are handed to the index."""
        jobs = BackgroundTasks()
        told = await knowledge.upload_files("生化", jobs, list(files), None, None, folder, None)
        paths = [Path(path) for path in jobs.tasks[0].kwargs["uploaded_file_paths"]]
        return told, [path.relative_to(self.base / "生化/raw").as_posix() for path in paths]

    def test_documents_and_archives_can_be_sent_to_a_new_base_and_to_one_that_is_there(self):
        course = archive({"第一章/课件.txt": "一", "第二章/课件.txt": "二"})
        made = asyncio.run(self.create(upload("课程.zip", course), upload("大纲.txt", "零")))
        self.assertEqual(made["files"], ["第一章/课件.txt", "第二章/课件.txt", "大纲.txt"])
        self.manager.update_kb_status("生化", "ready")

        more = archive({"课件.txt": "三", "视频.mp4": "x"})
        told, indexed = asyncio.run(
            self.add(upload("习题.txt", "四"), upload("补充.zip", more), folder="第一章")
        )
        self.assertEqual(told["files"], ["第一章/习题.txt", "第一章/课件 (2).txt"])
        self.assertEqual(indexed, told["files"])
        self.assertEqual([row["file"] for row in told["import_report"]["rejected"]], ["视频.mp4"])
        self.assertEqual(self.manager.get_kb_status("生化")["status"], "processing")

    def test_recordings_of_a_linked_folder_stay_where_they_are(self):
        """Every file it brought was copied: lecture videos filled the disk."""
        asyncio.run(self.create(upload("大纲.txt", "零")))
        self.manager.update_kb_status("生化", "ready")
        searched_in = []
        collect = FileTypeRouter.collect_linked_files

        def search(folder):
            searched_in.append(threading.current_thread())
            return collect(folder)

        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.object(FileTypeRouter, "collect_linked_files", search),
        ):
            for name in ("一/讲义.txt", "一/课件.PPT", "一/录像.mp4", "录音.m4a", "资料.zip", "a.exe"):
                path = Path(folder) / name
                path.parent.mkdir(exist_ok=True)
                path.write_text(name, encoding="utf-8")
            request = knowledge.LinkFolderRequest(folder_path=folder)
            linked = asyncio.run(knowledge.link_folder("生化", request))
            self.assertEqual(linked.file_count, 2)
            told = asyncio.run(knowledge.sync_folder("生化", linked.id, BackgroundTasks()))
            brought = [Path(path).name for path in told.files]
        # The old slides cannot be read here; they come along to be named with the reason.
        self.assertCountEqual(brought, ["讲义.txt", "课件.PPT"])
        # A folder with thousands of files must not hold up the answers meanwhile.
        self.assertEqual(len(searched_in), 2)
        self.assertNotIn(threading.main_thread(), searched_in)

    def test_a_refused_upload_leaves_a_base_as_it_was(self):
        asyncio.run(self.create(upload("课件.txt", "一")))
        self.manager.update_kb_status("生化", "ready")
        for wrong in (upload("旧.doc", "x"), upload("坏.zip", b"no archive")):
            with self.subTest(wrong.filename), self.assertRaises(HTTPException) as refused:
                asyncio.run(self.add(upload("新.txt", "二"), wrong))
            self.assertEqual(refused.exception.status_code, 400)
        self.assertEqual([path.name for path in (self.base / "生化/raw").iterdir()], ["课件.txt"])
        self.assertEqual(self.manager.get_kb_status("生化")["status"], "ready")

    def test_a_base_whose_files_were_refused_does_not_take_the_name(self):
        with self.assertRaises(HTTPException) as refused:
            asyncio.run(self.create(upload("坏.zip", b"no archive")))
        self.assertEqual(refused.exception.status_code, 400)
        self.assertEqual(self.manager.list_knowledge_bases(), [])
        self.assertFalse((self.base / "生化").exists())
        result = asyncio.run(self.create(upload("课件.txt", "一")))
        self.assertEqual(result["files"], ["课件.txt"])
        self.assertEqual(self.manager.list_knowledge_bases(), ["生化"])

    def test_a_base_that_fails_after_it_was_listed_says_so_in_the_list(self):
        with mock.patch.object(
            knowledge.KnowledgeBaseInitializer,
            "create_directory_structure",
            side_effect=PermissionError(13, "denied"),
        ), self.assertRaises(HTTPException):
            asyncio.run(self.create(upload("课件.txt", "一")))
        self.assertEqual(self.manager.get_kb_status("生化")["status"], "error")

    def test_a_double_click_makes_one_base(self):
        with knowledge._sole_creation(self.base / "生化"):
            with self.assertRaises(HTTPException), knowledge._sole_creation(self.base / "生化"):
                self.fail("the name was given twice")
        with knowledge._sole_creation(self.base / "生化"):
            pass


class WordsForTheLearner(unittest.TestCase):
    def test_every_reason_and_every_refusal_has_a_translation(self):
        helpers = (WEB / "lib/knowledge-helpers.ts").read_text("utf-8")
        for reason in (
            archive_extractor.NESTED,
            archive_extractor.UNSAFE,
            archive_extractor.LOCKED,
            archive_extractor.DAMAGED,
            uploads.PATH_TOO_LONG,
        ):
            self.assertIn(f"  {reason}: ", helpers)
        known = json.loads((WEB / "locales/zh/standalone.json").read_text("utf-8"))
        locked = bytearray(archive({"课件.txt": "x"}))
        locked[locked.index(b"PK\x03\x04") + 6] |= 1
        locked[locked.index(b"PK\x01\x02") + 8] |= 1
        too_large = archive({"课件.txt": "x" * 100_000})
        for content in (b"no archive", archive({"视频.mp4": "x"}), bytes(locked), too_large):
            with (
                tempfile.TemporaryDirectory() as folder,
                self.assertRaises(uploads.UploadRefused) as refused,
            ):
                uploads.UploadBatch(Path(folder), "llamaindex").add_archive(
                    io.BytesIO(content), "资料.zip", "", DOCUMENTS
                )
            self.assertIn(str(refused.exception).replace("资料.zip", "{{title}}"), known)
        self.assertIn(uploads.NAMES_TOO_LONG, known)


if __name__ == "__main__":
    unittest.main()
