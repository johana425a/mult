"""A website of a knowledge base is brought up to date without losing what is still there (ADR 0046)."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import threading

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "upstream" / "DeepTutor"), str(ROOT)]

from deeptutor.services.web_source import crawler, robots  # noqa: E402
from deeptutor.tools import web_fetch  # noqa: E402

LONG = "细胞膜的主要成分是磷脂和蛋白质，物质转运的方式有单纯扩散、易化扩散和主动转运。"


class Website:
    """A small website whose pages can fail, move, disappear or turn into something else."""

    def __init__(self) -> None:
        self.pages: dict[str, object] = {"/robots.txt": 404}
        self.asked: list[str] = []
        site = self

        class Answer(BaseHTTPRequestHandler):
            def do_GET(self):
                site.asked.append(self.path)
                page = site.pages.get(self.path, 404)
                kind = "text/html; charset=utf-8"
                if isinstance(page, tuple):
                    kind, page = page
                if page is None:  # The line breaks before an answer.
                    self.close_connection = True
                    return None
                if isinstance(page, int):
                    return self.send_error(page)
                if isinstance(page, str) and page.startswith("->"):
                    self.send_response(302)
                    self.send_header("Location", page[2:])
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                body = page if isinstance(page, bytes) else page.encode()
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_said):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
        self.port = self.server.server_address[1]
        self.address = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def page(self, path: str, title: str, *links: str) -> None:
        led = "".join(f'<li><a href="{link}">{link}</a></li>' for link in links)
        self.pages[path] = (
            f"<html><head><title>{title}</title></head><body><main><h1>{title}</h1>"
            f"<p>{title}：{LONG}</p><ul>{led}</ul></main></body></html>"
        )


@pytest.fixture
def site(monkeypatch):
    site = Website()
    # This computer is the website here, and nobody has to wait between two pages.
    monkeypatch.setattr(web_fetch, "_why_not", lambda host: "")
    monkeypatch.setattr(robots, "_is_disallowed_host", lambda host: False)
    monkeypatch.setattr(robots, "DEFAULT_REQUEST_INTERVAL_S", 0.0)
    monkeypatch.setattr(crawler, "_PAUSES_S", (0.01, 0.01))
    site.page("/docs/", "课程", "/docs/a", "b", "/docs/c")
    site.page("/docs/a", "甲", "/docs/d")
    site.page("/docs/b", "乙")
    site.page("/docs/c", "丙")
    site.page("/docs/d", "丁")
    yield site
    site.server.shutdown()
    site.server.server_close()


class Library:
    """The folder of a knowledge base and what is remembered of the website."""

    def __init__(self, raw: Path, url: str) -> None:
        self.raw = raw
        self.source = {"id": "s1", "url": url, "page_hashes": {}, "max_pages": 50}

    def update(self):
        diff = asyncio.run(crawler.crawl_and_diff(self.source, self.raw))
        if diff.ok:
            for name in diff.pages_removed:
                (self.raw / name).unlink(missing_ok=True)
            self.source.update(page_hashes=diff.page_hashes, page_urls=diff.page_urls)
        return diff

    def pages(self) -> set[str]:
        return {path.stem for path in self.raw.rglob("*.md")}


@pytest.fixture
def library(site, tmp_path):
    library = Library(tmp_path / "raw", f"{site.address}/docs/")
    first = library.update()
    assert first.ok and len(first.pages_added) == 5, first
    assert library.pages() == {"docs", "a", "b", "c", "d"}
    return library


def test_a_page_that_could_not_be_read_today_stays(site, library):
    site.pages["/docs/a"] = 503
    site.page("/docs/b", "乙，改过")
    update = library.update()
    assert update.ok and not update.pages_removed, update.pages_removed
    assert len(update.pages_updated) == 1
    # The page behind the one that failed was not lost either.
    assert library.pages() == {"docs", "a", "b", "c", "d"}
    assert update.page_count == 5 and [Path(name).stem for name in update.pages_kept] == ["a"]


def test_a_page_that_the_website_took_down_goes_also_on_a_bad_day(site, library):
    site.pages.update({"/docs/a": None, "/docs/c": 404})
    update = library.update()
    assert [Path(name).stem for name in update.pages_removed] == ["c"]
    assert library.pages() == {"docs", "a", "b", "d"}


def test_a_page_goes_only_when_its_own_address_says_so(site, library):
    site.page("/docs/", "课程", "/docs/a", "/docs/new")
    site.page("/docs/new", "新页", "/docs/")
    # No link leads to "b" and "c" now. One of them is still there, the other one moved.
    site.pages["/docs/b"] = "->/docs/moved"
    site.page("/docs/moved", "乙，搬过")
    update = library.update()
    assert [Path(name).stem for name in update.pages_removed] == ["b"]
    assert library.pages() == {"docs", "a", "c", "d", "new", "moved"}


def test_a_network_that_asks_for_a_sign_in_changes_nothing(site, library):
    away = f"->http://localhost:{site.port}/login"
    site.page("/login", "校园网登录")
    site.pages.update({"/docs/a": away, "/docs/c": away})
    update = library.update()
    assert update.ok and not update.pages_removed and not update.pages_added
    assert library.pages() == {"docs", "a", "b", "c", "d"}
    # Now it answers for the first page too.
    site.pages.update(dict.fromkeys(["/docs/", "/docs/a", "/docs/b", "/docs/c", "/docs/d"], away))
    update = library.update()
    assert not update.ok and "another website" in update.error
    assert library.pages() == {"docs", "a", "b", "c", "d"}


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (503, "having trouble"),
        (None, "could not be reached"),
        (404, "no page at this address"),
        (403, "does not let programs"),
        (("application/pdf", b"%PDF-1.7 " + bytes(5000)), "leads to a file"),
        ("<html><body><div id=app></div></body></html>", "only in a browser"),
    ],
)
def test_a_website_that_does_not_answer_says_why_and_nothing_is_lost(site, library, answer, said):
    site.pages["/docs/"] = answer
    if isinstance(answer, str):
        site.pages.update(dict.fromkeys(["/docs/a", "/docs/b", "/docs/c", "/docs/d"], answer))
    update = library.update()
    assert not update.ok and said in update.error, update.error
    assert library.pages() == {"docs", "a", "b", "c", "d"}


def test_robots_that_cannot_be_read_now_stop_the_update_only_for_now(site, library):
    site.pages["/robots.txt"] = 503
    assert "having trouble" in library.update().error
    site.pages["/robots.txt"] = ("text/plain", "User-agent: *\nDisallow: /docs/")
    assert "does not let programs" in library.update().error
    assert library.pages() == {"docs", "a", "b", "c", "d"}


def test_a_website_that_breaks_off_is_not_asked_for_every_page(site, library):
    names = [f"/docs/p{number}" for number in range(120)]
    site.page("/docs/", "课程", *names)
    library.source["max_pages"] = 200
    for name in names:
        site.page(name, name)
    assert library.update().page_count == 125
    for name in names[8:]:
        site.pages[name] = None
    site.asked.clear()
    update = library.update()
    assert update.ok and not update.pages_removed
    assert update.page_count == 125 and len(library.pages()) == 125
    assert len(set(site.asked)) < 45, len(set(site.asked))


def test_a_state_of_an_earlier_version_loses_nothing_on_a_bad_day(site, library):
    del library.source["page_urls"]
    site.pages["/docs/a"] = 503
    assert not library.update().pages_removed
    del library.source["page_urls"]
    site.page("/docs/a", "甲")  # without the link to "d"
    assert [Path(name).stem for name in library.update().pages_removed] == ["d"]


def test_files_behind_links_are_no_pages(site, library):
    pdf = ("application/pdf", b"%PDF-1.7\n" + bytes(range(256)) * 40)
    site.page("/docs/", "课程", "/docs/a", "/docs/b", "/docs/c", "notes.pdf", "/docs/get?id=3&amp;x=1")
    site.pages.update({"/docs/notes.pdf": pdf, "/docs/get?id=3&x=1": pdf})
    update = library.update()
    assert update.ok and not update.pages_added
    # The ending says it, or the first bytes do.
    assert "/docs/notes.pdf" not in site.asked and "/docs/get?id=3&x=1" in site.asked


def test_a_page_that_only_a_browser_can_show_keeps_its_earlier_text(site, library):
    site.pages["/docs/b"] = "<html><title>乙</title><body><div id=root></div></body></html>"
    update = library.update()
    assert update.ok and [Path(name).stem for name in update.pages_kept] == ["b"]
    assert LONG in next(library.raw.rglob("b.md")).read_text("utf-8")


def test_links_are_followed_as_a_browser_does(site, tmp_path):
    site.pages.update({
        "/course": "->/course/",
        "/course/": "<html><frameset><frame src=menu.htm><frame src='text.htm'></frameset></html>",
        "/course/menu.htm": f"<base href='/course/x/'><a href=1.htm>一</a> <a\nhref = \"2.htm?a=1&amp;b=2#top\">二</a>{LONG}",
        "/course/go.htm": '<meta http-equiv="refresh" content="0;URL=\'/course/there.htm\'">',
    })
    site.page("/course/text.htm", "正文", "go.htm")
    for name in ("/course/x/1.htm", "/course/x/2.htm?a=1&b=2", "/course/there.htm"):
        site.page(name, name)
    library = Library(tmp_path / "raw", f"{site.address}/course")
    update = library.update()
    found = {address.removeprefix(site.address) for address in update.page_urls.values()}
    assert found == {
        "/course/menu.htm", "/course/text.htm", "/course/there.htm", "/course/x/1.htm",
        "/course/x/2.htm?a=1&b=2",
    }


def test_a_redirect_does_not_count_as_a_page_and_a_long_page_is_read_to_its_end(site, tmp_path):
    names = [f"/manual/p{number}" for number in range(12)]
    site.page("/manual/", "手册", *names)
    for name in names:
        site.pages[name] = f"->{name}/"
        site.page(f"{name}/", name)
    site.pages["/manual/p0/"] = f"<html><body><h1>长</h1><p>{LONG * 3000}</p><p>最后一句。</p></body></html>"
    library = Library(tmp_path / "raw", f"{site.address}/manual/")
    library.source["max_pages"] = 13
    assert library.update().page_count == 13
    assert next(library.raw.rglob("p0.md")).read_text("utf-8").rstrip().endswith("最后一句。")


def test_what_an_update_could_not_read_is_remembered_and_said(site, library, tmp_path, monkeypatch):
    from deeptutor.knowledge import add_documents
    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.web_source import sync

    indexed: list[list[str]] = []

    async def index(*, source_files, **_more):
        indexed.append([Path(one).stem for one in source_files])
        return len(source_files)

    monkeypatch.setattr(add_documents, "add_documents", index)
    base = tmp_path / "bases"
    (base / "生化").mkdir(parents=True)
    (base / "生化" / "metadata.json").write_text("{}", "utf-8")
    manager = KnowledgeBaseManager(base_dir=str(base))
    if "生化" not in manager.list_knowledge_bases():
        manager.register_knowledge_base("生化")
    manager.add_web_source("生化", f"{site.address}/docs/")

    def update():
        source = manager.get_web_sources("生化")[0]
        result = asyncio.run(sync.sync_now("生化", source, base_dir=str(base)))
        return result, manager.get_web_sources("生化")[0]

    result, state = update()
    assert result.ok and result.pages_added == 5 and state["last_sync_error"] is None
    site.pages["/docs/a"] = 503
    result, state = update()
    assert result.ok and result.total_changes == 0 and state["page_count"] == 5
    assert state["last_sync_error"].startswith("Pages that could not be read this time: 1.")
    site.page("/docs/a", "甲", "/docs/d")
    result, state = update()
    assert result.pages_unchanged == 5 and state["last_sync_error"] is None
    assert len(indexed) == 1
