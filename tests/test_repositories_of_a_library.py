"""Linked GitHub repositories: each keeps its own files, and an update misses none."""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "upstream" / "DeepTutor"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.services.github_source import client, sync
from tests.small_website import Website


class GitHub(Website):
    """The answers of GitHub for its repositories."""

    def commit(self, repo: str, number: str, files: dict[str, str], *, branch: str = "main", cut: bool = False):
        blobs = {path: text.encode() for path, text in files.items()}
        tree = [
            {"path": path, "type": "blob", "sha": hashlib.sha1(b"blob %d\0" % len(text) + text).hexdigest()}
            for path, text in blobs.items()
        ]
        self.pages |= {
            f"/repos/{repo}/commits/{branch}": self.said(sha=number),
            f"/repos/{repo}/git/trees/{number}?recursive=1": self.said(tree=tree, truncated=cut),
            **{f"/{repo}/{number}/{client.quote(path)}": ("text/plain", text) for path, text in blobs.items()},
        }

    @staticmethod
    def said(**answer) -> tuple[str, str]:
        return "application/json", json.dumps(answer)

    def fetched(self, repo: str) -> list[str]:
        return [path.split("/", 4)[-1] for path in self.asked if path.startswith(f"/{repo}/")]


@pytest.fixture
def github(monkeypatch):
    site = GitHub()
    monkeypatch.setattr(client, "GITHUB_API_BASE", site.address)
    monkeypatch.setattr(client, "GITHUB_RAW_BASE", site.address)
    monkeypatch.setattr(client, "_PAUSES_S", (0.0, 0.0))
    yield site
    site.close()


@pytest.fixture
def library(tmp_path, monkeypatch):
    (tmp_path / "笔记").mkdir()
    manager = KnowledgeBaseManager(base_dir=str(tmp_path))
    manager.register_knowledge_base("笔记")
    manager.indexed = []

    async def index(_name, paths, _base_dir, **_options):
        manager.indexed.append([Path(path).name for path in paths])

    monkeypatch.setattr(sync, "_index_files", index)
    monkeypatch.setattr("deeptutor.services.rag.provider_binding.resolve_bound_provider", lambda *_a: "llamaindex")
    return manager


def update(manager, number: int = 0):
    source = manager.get_github_sources("笔记")[number]
    result = asyncio.run(sync.sync_now("笔记", source, base_dir=str(manager.base_dir)))
    return result, manager.get_github_sources("笔记")[number]


def files(manager) -> dict[str, str]:
    raw = Path(manager.base_dir) / "笔记" / "raw"
    return {path.relative_to(raw).as_posix(): path.read_text("utf-8") for path in raw.rglob("*") if path.is_file()}


def test_two_repositories_do_not_overwrite_each_other(github, library):
    for name in ("one", "two"):
        github.commit(f"class/{name}", "c1", {"README.md": f"This is {name}."})
        library.add_github_source("笔记", f"class/{name}")
    update(library, 0)
    update(library, 1)
    assert files(library) == {"class-one/README.md": "This is one.", "class-two/README.md": "This is two."}


def test_an_update_brings_what_changed_moves_what_moved_and_keeps_the_rest(github, library):
    github.commit("a/b", "c1", {"old name.md": "same text", "gone.md": "old", "kept.md": "kept", "changed.md": "before"})
    library.add_github_source("笔记", "a/b")
    first, source = update(library)
    assert (first.files_added, source["files_synced"]) == (4, 4)

    github.asked.clear()
    github.commit("a/b", "c2", {"new name.md": "same text", "kept.md": "kept", "changed.md": "after"})
    second, source = update(library)
    assert (second.files_added, second.files_updated, second.files_removed) == (1, 1, 2)
    assert files(library) == {
        "a-b/new name.md": "same text", "a-b/kept.md": "kept", "a-b/changed.md": "after",
    }
    assert sorted(github.fetched("a/b")) == ["changed.md", "new%20name.md"]
    assert (source["last_synced_sha"], source["files_synced"]) == ("c2", 3)


def test_an_update_goes_on_where_the_line_broke(github, library):
    github.commit("a/b", "c1", {f"{number}.md": f"text {number}" for number in range(6)})
    github.pages["/a/b/c1/3.md"] = None
    library.add_github_source("笔记", "a/b")
    broken, source = update(library)
    assert not broken.ok
    assert source["last_sync_error"].startswith("GitHub could not be reached.")
    assert library.indexed == [["0.md", "1.md", "2.md"]], "what was fetched can be searched already"

    github.asked.clear()
    github.pages["/a/b/c1/3.md"] = "text 3"
    whole, source = update(library)
    assert whole.ok and source["last_synced_sha"] == "c1" and source["last_sync_error"] is None
    assert github.fetched("a/b") == ["3.md", "4.md", "5.md"], "nothing is fetched twice"
    assert len(files(library)) == 6


def test_a_short_failure_is_not_noticed(github, library):
    github.commit("a/b", "c1", {"a.md": "text"})
    github.pages["/repos/a/b/commits/main"] = [502, github.pages["/repos/a/b/commits/main"]]
    github.pages["/a/b/c1/a.md"] = [None, 503, ("text/plain", "text")]
    library.add_github_source("笔记", "a/b")
    assert update(library)[0].ok


def test_names_that_windows_refuses_get_others(github, library):
    names = {
        "什么是酶?.md": "1", "a:b/c|d.md": "2", "aux.md": "3", "end./x.md": "4", "100% #1.md": "5",
        "../../out.md": "6", "page.mdx": "7",
    }
    github.commit("a/b", "c1", names)
    library.add_github_source("笔记", "a/b", glob="*.md*")
    assert update(library)[0].ok
    assert files(library) == {
        "a-b/什么是酶_.md": "1", "a-b/a_b/c_d.md": "2", "a-b/_aux.md": "3", "a-b/end/x.md": "4",
        "a-b/100% #1.md": "5", "a-b/page.md": "7",
    }


def test_nothing_goes_when_the_list_is_cut_the_history_new_or_the_folder_empty(github, library):
    github.commit("a/b", "c1", {"docs/a.md": "a", "docs/b.md": "b"})
    library.add_github_source("笔记", "https://github.com/a/b/tree/main/docs")
    update(library)
    github.commit("a/b", "c2", {"docs/a.md": "a"}, cut=True)
    assert update(library)[0].files_removed == 0
    # The commit of the last time is unknown after the history was rewritten.
    github.pages["/repos/a/b/git/trees/c2?recursive=1"] = 404
    github.commit("a/b", "c3", {"docs/a.md": "new"})
    assert update(library)[0].ok
    github.commit("a/b", "c4", {"elsewhere/a.md": "a"})
    nothing, source = update(library)
    assert not nothing.ok and "no Markdown files" in source["last_sync_error"]
    assert files(library) == {"a-b/a.md": "new", "a-b/b.md": "b"}


def test_the_branch_that_nobody_named_is_the_one_of_the_repository(github, library):
    github.commit("a/b", "c1", {"a.md": "text"}, branch="master")
    github.pages["/repos/a/b"] = github.said(default_branch="master")
    library.add_github_source("笔记", "a/b")
    assert update(library)[1]["branch"] == "master"
    library.add_github_source("笔记", "a/b", branch="draft")
    assert update(library, 1)[1]["last_sync_error"] == "This repository has no branch with this name."


@pytest.mark.parametrize(("answer", "words"), [
    (404, "does not exist on GitHub, or it is private"),
    (429, "takes no more requests from this network"),
    (503, "having trouble right now"),
])
def test_a_refusal_says_what_it_was(github, library, answer, words):
    github.pages["/repos/a/b/commits/main"] = answer
    github.pages["/repos/a/b"] = answer
    library.add_github_source("笔记", "a/b")
    result, source = update(library)
    assert not result.ok and words in source["last_sync_error"]


def test_only_an_address_on_github_is_taken(library):
    for address in ("notes", "https://gitee.com/a/b", "https://github.com/a"):
        with pytest.raises(ValueError, match="owner/name"):
            library.add_github_source("笔记", address)
    assert library.add_github_source("笔记", "git@github.com:a/b.git")["repo"] == "a/b"
