"""An address in the reading library: a page, a document, or a reason why neither (ADR 0099)."""
from __future__ import annotations

import asyncio
import io
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "upstream" / "DeepTutor"), str(ROOT)]

import docx  # noqa: E402
import pymupdf  # noqa: E402

from deeptutor.reading import import_work, ingestion  # noqa: E402
from deeptutor.reading.catalog_models import IngestionStatus, SourceKind  # noqa: E402
from deeptutor.reading.catalog_store import ReadingCatalogStore  # noqa: E402
from deeptutor.reading.documents import ingest_document  # noqa: E402
from deeptutor.reading.ingestion import ReadingIngestionService  # noqa: E402
from deeptutor.reading.models import Annotation, TextPositionSelector, TextQuoteSelector  # noqa: E402
from deeptutor.reading.service import verify_quote  # noqa: E402
from deeptutor.reading.store import ReadingStore  # noqa: E402
from deeptutor.services.web_source import snapshot_assets  # noqa: E402
from deeptutor.tools import web_fetch  # noqa: E402
from deeptutor.utils.document_validator import DocumentValidator  # noqa: E402
from integration import shared_document_extraction as reader  # noqa: E402
from tests.small_website import Website  # noqa: E402
from tests.test_reading_file_layout import _local_request  # noqa: E402

PAGE = (
    "<html><head><title>酶动力学</title></head><body><article><h1>酶动力学</h1>"
    "<p>米氏常数 K<sub>m</sub> 是反应速率达到最大速率一半时的底物浓度，与酶的浓度无关。</p>"
    "</article></body></html>"
)
SCRIPTS = '<html><head><title>课程</title></head><body><div id="root"></div><script src="a.js"></script></body></html>'


def pdf(text: str = "Km is the substrate concentration at half of Vmax.") -> bytes:
    document = pymupdf.open()
    document.new_page().insert_text((50, 80), text)
    return document.tobytes()


def word() -> bytes:
    document = docx.Document()
    document.add_heading("第三章 酶动力学", level=1)
    document.add_paragraph("竞争性抑制剂使 Km 增大，Vmax 不变。")
    written = io.BytesIO()
    document.save(written)
    return written.getvalue()


@pytest.fixture
def site(monkeypatch):
    site = Website()
    monkeypatch.setattr(web_fetch, "_why_not", lambda host: "")  # This computer is the website.
    monkeypatch.setattr(ingestion, "_PAUSES_S", (0.01, 0.01))
    monkeypatch.setattr(reader, "_request", _local_request)
    site.pages["/page"] = PAGE
    site.pages["/lecture.pdf"] = ("application/pdf", pdf())
    yield site
    site.close()


class Library:
    def __init__(self, folder: Path) -> None:
        self.store = ReadingStore(folder)
        self.catalog = ReadingCatalogStore(folder)
        self.service = ReadingIngestionService(self.store, self.catalog)

    def bring(self, address: str, *, reuse: bool = True):
        queued = self.service.queue_url(address, reuse=reuse)
        return asyncio.run(self.service.process_url(queued.material_id))

    def words(self, record) -> str:
        pages = self.store.manifest(record.material_id).unit_count
        return "\n".join(self.store.unit_text(record.material_id, at + 1) for at in range(pages))

    def older(self, address: str, title: str, *units: str):
        """What an earlier version kept of an address."""
        queued = self.service.queue_url(address)
        self.store.ingest_units(queued.material_id, filename="page.md", units=units, title=title)
        return self.catalog.upsert_material(
            content_id=queued.content_id, material_id=queued.material_id, filename="page.md",
            title=title, source_kind=SourceKind.WEB, source_url=queued.source_url,
            status=IngestionStatus.READY,
        )


@pytest.fixture
def library(tmp_path):
    return Library(tmp_path / "reading")


def test_the_pictures_of_a_page_stay_with_it(site, library, monkeypatch):
    monkeypatch.setattr(snapshot_assets, "SNAPSHOT_IMAGES_S", 3.0)
    figures = [f"/figure({number}).png" for number in range(40)]
    site.pages |= {quote(name): ("image/png", b"\x89PNG\r\n\x1a\n" + name.encode()) for name in figures}
    lost = '<p><img src="/lost.png" alt="结构式"></p><p><img src="/drawing.svg"></p>'
    pictures = "".join(f'<p><img src="{name}" alt="图"></p>' for name in figures)
    site.pages["/page"] = PAGE.replace("</article>", f"{pictures}{lost}</article>")
    record = library.bring(site.address + "/page")
    words = library.words(record)
    assert words.count(f"![图](/api/reading/materials/{record.material_id}/assets/") == 40
    # What could not be fetched is a link, and nothing is loaded from outside when the page is read.
    assert f"[🖼 结构式]({site.address}/lost.png)" in words
    assert f"[🖼 127.0.0.1]({site.address}/drawing.svg)" in words
    assert "![图](http" not in words
    # Some websites give a picture only to a page of their own.
    assert site.headers["/figure%281%29.png"]["Referer"] == site.address + "/"


def test_a_page_does_not_wait_for_a_picture_that_never_comes(site, library, monkeypatch):
    monkeypatch.setattr(snapshot_assets, "SNAPSHOT_IMAGES_S", 0.2)

    async def for_ever(_url):
        await asyncio.sleep(3600)

    library.service._image_fetcher = for_ever
    site.pages["/page"] = PAGE.replace("</article>", '<img src="/slow.png" alt="图一"></article>')
    assert f"[🖼 图一]({site.address}/slow.png)" in library.words(library.bring(site.address + "/page"))


def test_a_page_is_read_as_a_page(site, library):
    record = library.bring(site.address + "/page")
    assert (record.status, record.source_kind, record.title) == ("ready", "web", "酶动力学")
    assert "反应速率达到最大速率一半" in library.words(record)


def test_a_text_is_called_like_its_file(site, library):
    site.pages["/notes/%E9%85%B6.txt"] = ("text/plain; charset=utf-8", "米氏常数与酶的浓度无关。")
    assert library.bring(site.address + "/notes/%E9%85%B6.txt").title == "酶.txt"


def test_a_collection_is_called_like_its_first_page(site, library):
    """Every collection made from an address kept the name of the website."""
    site.pages["/second"] = PAGE.replace("酶动力学", "糖酵解")
    pages = [library.service.queue_url(site.address + path) for path in ("/page", "/second")]
    ids = [page.material_id for page in pages]
    unnamed = library.catalog.create_workspace(pages[0].title, ids).workspace_id
    named = library.catalog.create_workspace("期末复习", ids).workspace_id
    title = lambda collection: library.catalog.get_workspace(collection).title  # noqa: E731
    library.bring(site.address + "/second")
    assert title(unnamed) == pages[0].title == "127.0.0.1"
    library.bring(site.address + "/page")
    assert title(unnamed) == "酶动力学" and title(named) == "期末复习"
    # It is asked for anew, and has no title for a while.
    library.catalog.upsert_material(
        content_id=pages[0].content_id, material_id=ids[0], filename="page.url", title="127.0.0.1",
        source_kind=SourceKind.WEB, source_url=pages[0].source_url,
    )
    assert title(unnamed) == "酶动力学"


def test_the_address_of_a_pdf_brings_the_pdf(site, library):
    site.pages["/moved"] = "->/lecture.pdf"
    record = library.bring(site.address + "/moved")
    assert (record.status, record.source_kind) == ("ready", "file")
    assert (record.filename, record.title, record.render_mode) == ("lecture.pdf", "lecture", "pdf")
    assert library.store.manifest(record.material_id).unit_count == 1
    assert library.store.raw_path(record.material_id).read_bytes() == site.pages["/lecture.pdf"][1]
    # It still says where it came from, and the same address is not fetched again.
    assert record.source_url == site.address + "/moved"
    asked = len(site.asked)
    assert library.service.queue_url(site.address + "/moved").status == "ready"
    assert len(site.asked) == asked


def test_a_word_file_has_the_name_that_the_website_gives_it(site, library):
    name = "attachment; filename*=UTF-8''%E7%AC%AC%E4%B8%89%E7%AB%A0.docx"
    site.pages["/download?id=7"] = (
        {"Content-Type": "application/octet-stream", "Content-Disposition": name}, word()
    )
    record = library.bring(site.address + "/download?id=7")
    assert (record.status, record.filename, record.title) == ("ready", "第三章.docx", "第三章")
    assert "竞争性抑制剂使 Km 增大" in library.words(record)


def test_the_file_of_an_address_that_is_in_the_library_already_keeps_its_own_notes(site, library, tmp_path):
    source = tmp_path / "lecture.pdf"
    source.write_bytes(site.pages["/lecture.pdf"][1])
    uploaded = library.catalog.register_manifest(
        ingest_document(library.store, source, filename="lecture.pdf")
    )
    record = library.bring(site.address + "/lecture.pdf")
    assert record.content_id == uploaded.content_id and record.material_id != uploaded.material_id
    assert record.title == "lecture (2)"


def test_what_an_earlier_version_kept_of_a_file_is_read_anew(site, library):
    code = library.older(site.address + "/lecture.pdf", "lecture.pdf", "%PDF-1.7 %âãÏÓ 1 0 obj <<", "endobj")
    kept = library.store.root / code.content_id
    assert kept.is_dir()
    record = library.bring(site.address + "/lecture.pdf")
    assert (record.material_id, record.status, record.source_kind) == (code.material_id, "ready", "file")
    assert not kept.exists()


def test_a_page_that_was_kept_without_its_text_is_read_anew(site, library):
    blank = library.older(site.address + "/page", "酶动力学", "# 酶动力学\n\n请启用 JavaScript 后继续。")
    assert library.bring(site.address + "/page").material_id == blank.material_id
    assert "最大速率一半" in library.words(blank)


def test_a_page_that_was_read_well_stays_as_it_was(site, library):
    library.older(site.address + "/page", "酶", "# 酶\n\n以前的正文，笔记都写在这上面。" + "酶是生物催化剂。" * 40)
    assert library.service.queue_url(site.address + "/page").status == "ready"
    assert "/page" not in site.asked


@pytest.mark.parametrize(
    ("answer", "code", "detail"),
    [
        (404, "web_page_gone", "HTTP 404"),
        (403, "web_page_refused", "HTTP 403"),
        (503, "web_page_busy", "HTTP 503"),
        (None, "web_page_unreachable", "Network error"),
        (SCRIPTS, "web_page_without_text", "only in a browser"),
        (("video/mp4", b"\0" * 9000), "web_page_is_a_file", "leads to a file"),
        (("application/zip", b"PK\3\4" + b"\0" * 9000), "reading_import_failed", "unsupported"),
        (("application/msword", b"\xd0\xcf\x11\xe0" + b"\0" * 9000), "reading_import_failed", "old_office"),
        (("application/pdf", b"%PDF-1.7\n" + b"broken " * 900), "reading_import_failed", "damaged"),
    ],
    ids=["gone", "refused", "busy", "unreachable", "scripts", "film", "archive", "old-office", "damaged"],
)
def test_a_failure_says_why(site, library, answer, code, detail):
    ending = {"video/mp4": ".mp4", "application/zip": ".zip"}.get(answer[0], "") if isinstance(answer, tuple) else ""
    site.pages["/x" + ending] = answer
    record = library.bring(site.address + "/x" + ending)
    assert (record.status, record.error_code) == ("failed", code)
    assert detail in record.error_detail


def test_a_file_that_is_too_large_is_not_kept(site, library, monkeypatch):
    monkeypatch.setattr(DocumentValidator, "MAX_FILE_SIZE", 200)
    record = library.bring(site.address + "/lecture.pdf")
    assert (record.status, record.error_code) == ("failed", "web_file_too_large")
    assert not (library.store.root / ".document-sources").exists()


def test_an_address_in_the_own_network_is_refused(site, library, monkeypatch):
    monkeypatch.undo()
    record = library.bring(site.address + "/page")
    assert (record.status, record.error_code) == ("failed", "web_page_private")
    assert not site.asked


def test_a_lost_connection_and_a_busy_moment_pass_by_themselves(site, library):
    site.pages["/page"] = [None, 503, PAGE]
    site.pages["/lecture.pdf"] = [site.pages["/lecture.pdf"], None, site.pages["/lecture.pdf"]]
    assert library.bring(site.address + "/page").status == "ready"
    assert library.bring(site.address + "/lecture.pdf").status == "ready"
    # Nothing is asked again when the answer would be the same.
    asked = len(site.asked)
    library.bring(site.address + "/missing")
    assert len(site.asked) == asked + 1


def test_a_failed_import_can_be_tried_again(site, library):
    site.pages["/page"] = 404
    assert library.bring(site.address + "/page").status == "failed"
    site.pages["/page"] = PAGE
    assert library.bring(site.address + "/page").status == "ready"


def test_a_file_that_was_ready_when_the_app_was_closed_stays_ready(site, library, monkeypatch):
    record = library.bring(site.address + "/lecture.pdf")
    monkeypatch.setattr(ingestion, "ReadingIngestionService", lambda: library.service)
    work = SimpleNamespace(key="reading:x", input={"material": record.material_id, "run": "1"})
    asyncio.run(import_work._import(work))
    assert library.catalog.get_material(record.material_id).status == "ready"


def test_only_what_can_be_read_is_called_a_duplicate(site, library, monkeypatch):
    with mock.patch("deeptutor.services.config.load_config_with_main", return_value={}):
        from deeptutor.api.routers import reading as routes
    monkeypatch.setattr(routes, "_ingestion", lambda: library.service)
    library.older(site.address + "/lecture.pdf", "lecture.pdf", "%PDF-1.7 1 0 obj <<")
    library.bring(site.address + "/missing")
    page = library.bring(site.address + "/page")
    addresses = [site.address + path for path in ("/page", "/lecture.pdf", "/missing")] + ["nothing"]
    told = asyncio.run(routes.duplicate_check(routes.DuplicateCheckRequest(urls=addresses)))
    assert [match["material"]["material_id"] for match in told["matches"]] == [page.material_id]


def test_a_passage_of_a_web_page_can_be_marked(site, library):
    """The page sends what the learner sees and where: a place in the page, not in its Markdown."""
    site.pages["/page"] = PAGE.replace("反应速率", '<b>反应</b><a href="/rate">速率</a>')
    record = library.bring(site.address + "/page")
    seen = "米氏常数 Km 是反应速率达到最大速率一半"
    assert seen not in library.words(record)
    selectors = (TextQuoteSelector(exact=seen, prefix="酶动力学"), TextPositionSelector(start=4, end=4 + len(seen)))
    saved = library.store.save_annotation(
        record.material_id, Annotation(annotation_id="", locator=1, quote=seen, selectors=selectors)
    )
    assert (saved.quote, saved.selectors) == (seen, selectors)


@pytest.mark.parametrize("quote", ["米氏常数 Km 是反应速率达到最大速率一半", "**反应**[速率]", "是反应速率达到"])
def test_a_quotation_of_a_web_page_is_recognised_without_its_markdown(site, library, quote):
    site.pages["/page"] = PAGE.replace("反应速率", '<b>反应</b><a href="/rate">速率</a>')
    record = library.bring(site.address + "/page")
    assert verify_quote(library.store, record.material_id, 1, quote).verified
    assert not verify_quote(library.store, record.material_id, 1, "竞争性抑制剂使 Km 增大").verified
