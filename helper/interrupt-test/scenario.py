"""隔離された DeepSteam インスタンスの API と SQLite を照合する固定応答テスト。"""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid

import httpx
from websockets.sync.client import connect

from fixture import LocalModel


def require(condition, step):
    if not condition:
        raise RuntimeError(step)


def result(checks):
    return {"status": "PASS" if all(checks.values()) else "FAIL", "checks": checks}


def bodies(page):
    return [
        sub["body"]
        for block in page.get("blocks", [])
        if block["type"] == "section" and block["status"] == "ready"
        for sub in block["payload"].get("subsections", [])
    ]


class Scenario:
    """一回の検査中、外部のモデルと学習者の設定を一切使わない。"""

    def __init__(self, workdir: Path):
        self.workdir = workdir.resolve(strict=True)
        self.state = self.workdir / "donor"
        self.provider = LocalModel()
        self.selection = {
            "profile_id": "fixture-" + self.provider.tag,
            "model_id": self.provider.name,
        }
        self.note = "No rain observed at dawn. " + self.provider.tag
        self.margin = "Check the second reading. " + self.provider.tag
        self.turn = None
        self.guard = None

    def __enter__(self):
        self.provider.__enter__()
        self.model_url = self.provider.url
        self.model = self.provider.name
        return self

    def __exit__(self, *args):
        self.provider.__exit__(*args)

    def _bind(self, base_url):
        url = httpx.URL(base_url)
        require(url.scheme == "http" and url.host == "127.0.0.1" and url.port
                and not url.userinfo and url.raw_path == b"/", "loopback_required")
        self.base = base_url.rstrip("/")
        require(self.state in [self.workdir / "donor", self.workdir / "state"], "unknown_state")
        root = self.state / "data" / "deeptutor"
        require(root.resolve(strict=True) == root, "redirected_workspace")
        self.workspace = None
        registrations = self._request("settings/workspace/registrations")
        matches = [w for w in registrations["workspaces"]
                   if w["kind"] == "workspace" and Path(w["path"]) == root]
        require(len(matches) == 1 and matches[0]["status"] == "ready"
                and not matches[0]["archived"], "workspace_mismatch")
        self.workspace = matches[0]["workspace_id"]
        require(re.fullmatch(r"ws_[0-9a-f]{32}", self.workspace), "workspace_id")
        self.history = root / ".deeptutor" / "data" / "user" / "chat_history.db"

    def _request(self, route, body=None, *, saved=False):
        require(self.guard and self.guard(), "unverified_service")
        params = {"dt_workspace": self.workspace} if self.workspace else {}
        response = httpx.request(
            "GET" if body is None else "POST", self.base + "/api/" + route,
            params=params, json=body, timeout=45, follow_redirects=False, trust_env=False,
        )
        # 確認済みの識別子を開けない場合は、照合失敗として残りの項目も調べる。
        if saved and response.status_code == 404:
            return {}
        if response.status_code != 200:
            raise RuntimeError(f"{route.split('/')[0]}_http_{response.status_code}")
        return response.json()

    def _local_profile(self):
        # 初回の移行では平文の設定が取り除かれる。送信する時だけ同じローカル接続を指定。
        profile = {
            "id": self.selection["profile_id"], "name": "Offline interruption test",
            "binding": "openai", "api_format": "openai_chat", "base_url": self.model_url,
            "api_key": self.provider.nonce,
            "models": [{"id": self.model, "model": self.model, "name": self.model,
                        "capabilities": {"tools": True, "vision": False, "reasoning": False}}],
        }
        catalog = self._request("settings/apply/provider", {
            "service": "llm", "profile": profile, "activate": True, "active_model_id": self.model,
        })["catalog"]
        llm = catalog["services"]["llm"]
        configured = [p for p in llm["profiles"] if p["id"] == profile["id"]]
        require(len(configured) == 1 and configured[0]["base_url"] == self.model_url
                and llm["active_model_id"] == self.model and llm["active_profile_id"] == profile["id"],
                "fixture_not_selected")

    def _sql(self, query, params):
        require(self.history.resolve(strict=True) == self.history, "redirected_history")
        with closing(sqlite3.connect(self.history.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            return db.execute(query, params).fetchall()

    def _checkpoint(self, turn):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            rows = self._sql(
                "SELECT e.content FROM turn_events e JOIN turns t ON e.turn_id=t.id "
                "WHERE t.id=? AND t.status='running' AND e.type='content' ORDER BY e.seq",
                (turn,),
            )
            if "".join(row[0] for row in rows) == self.provider.replies[1]:
                return True
            time.sleep(0.1)
        return False

    def _chat(self, kill=None):
        require(self.guard and self.guard(), "unverified_service")
        index = int(kill is not None)
        ws_url = self.base.replace("http:", "ws:", 1) + "/ws?dt_workspace=" + self.workspace
        session = turn = None
        content = ""
        deadline = time.monotonic() + 60
        with connect(ws_url, proxy=None, open_timeout=10, close_timeout=2) as ws:
            ws.send(json.dumps({
                "protocol_version": "2.0", "type": "start_turn", "capability": "chat",
                "workspace_id": self.workspace, "workspace_access": "workspace",
                "language": "en", "tools": [],
                "content": self.provider.prompts[index], "llm_selection": self.selection,
                "client_submission_id": str(uuid.uuid4()),
            }))
            while time.monotonic() < deadline:
                event = json.loads(ws.recv(timeout=max(0.1, deadline - time.monotonic())))
                kind = event["type"]
                if kind == "session":
                    session, turn = event["session_id"], event["turn_id"]
                elif kind == "content":
                    content += event["content"]
                    if kill and content == self.provider.replies[index]:
                        require(session and turn and self.provider.started.wait(2), "no_chat_stream")
                        self.interrupted_session, self.turn = session, turn
                        self.saved_before_kill = self._checkpoint(turn)
                        kill()
                        return
                elif kind == "done":
                    require(not kill and session and event["metadata"]["status"] == "completed"
                            and content == self.provider.replies[index], "chat_not_complete")
                    self.session = session
                    return
                elif kind in ("error", "protocol_error"):
                    raise RuntimeError("chat_" + kind)
        raise RuntimeError("chat_timeout")

    def prepare(self, base_url):
        self._bind(base_url)
        self._local_profile()
        self._chat()
        self.notebook = self._request("notebooks", {"name": "Field notebook"})["notebook"]["id"]
        saved = self._request("notebooks/actions/add-record", {
            "notebook_ids": [self.notebook], "record_type": "note", "title": "Observation",
            "user_query": "Dawn reading", "output": self.note,
        })
        require(saved["success"], "notebook_save")
        self.record = saved["record"]["id"]

        # 目次は合成データ。本文は実際の章生成処理で、まず第1章だけを作る。
        self.book = self._request("books", {
            "source_mode": "general",
            "user_intent": "Explain how to compare two rain gauges.",
            "language": "en", "depth": "brief", "llm_selection": self.selection,
        })["book"]["id"]
        pages = self._request("books/confirm-spine", {
            "book_id": self.book, "auto_compile": False, "block_types": ["section"],
            "spine": {"book_id": self.book,
                      "chapters": [{"title": title} for title in self.provider.chapters]},
        })["pages"]
        self.pages = [p["id"] for p in pages]
        require(len(self.pages) == 3, "book_page_count")
        self._request("books/compile-page", {"book_id": self.book, "page_id": self.pages[1]})
        second = {"book_id": self.book, "page_id": self.pages[2]}
        self.margin_id = self._request("books/insert-block", {
            **second, "block_type": "user_note", "params": {"body": self.margin},
        })["block"]["id"]
        self._request("books/progress/visit", second)
        self._request("books/progress/bookmark", second)

    def _read_book(self):
        return self._request("books/" + self.book, saved=True)

    def _checks(self, detail):
        chat = self._request("sessions/" + self.session, saved=True)
        notebook = self._request("notebooks/" + self.notebook, saved=True)
        records = [(r["id"], r["output"]) for r in notebook.get("records", [])]
        pages = detail.get("pages", [])
        indexed = {p["id"]: p for p in pages}
        first, second = [indexed.get(pid, {}) for pid in self.pages[1:]]
        notes = [(b["id"], b["payload"].get("body")) for b in second.get("blocks", [])
                 if b["type"] == "user_note"]
        progress = detail.get("progress", {})
        return {
            "saved_chat": [(m["role"], m["content"]) for m in chat.get("messages", [])] == [
                ("user", self.provider.prompts[0]), ("assistant", self.provider.replies[0])],
            "notebook": records == [(self.record, self.note)],
            "page_ids": [p["id"] for p in pages] == self.pages,
            "first_chapter": first.get("status") == "ready"
                             and bodies(first) == ["### Observation\n\n" + self.provider.paragraphs[0]],
            "first_written_once": self.provider.calls["chapter_1"] == 1,
            "margin_note": notes == [(self.margin_id, self.margin)],
            "reading_position": progress.get("current_page_id") == self.pages[2]
                                and self.pages[2] in progress.get("visited_page_ids", []),
            "bookmark": progress.get("bookmarked_page_ids") == [self.pages[2]],
        }

    def baseline(self, base_url):
        self._bind(base_url)
        return result(self._checks(self._read_book()))

    def interrupt(self, base_url, case, kill):
        self._bind(base_url)
        self._local_profile()
        require(case in ("chat", "book"), "unknown_case")
        self.provider.hold("chat_2" if case == "chat" else "chapter_2")
        try:
            if case == "chat":
                self._chat(kill)
            else:
                self._request("books/resume", {"book_id": self.book})
                require(self.provider.started.wait(45), "no_book_stream")
                chapter = self._request(f"books/{self.book}/pages/{self.pages[2]}")["page"]
                require(chapter["status"] == "generating" and not bodies(chapter),
                        "chapter_not_in_flight")
                kill()
        finally:
            self.provider.resume()

    def verify(self, base_url, case):
        self._bind(base_url)
        detail = self._read_book()  # 読者が開いた時点で中断中の章が再開される。
        checks = self._checks(detail)
        if case == "book":
            deadline = time.monotonic() + 60
            while detail.get("book", {}).get("status") == "compiling" and time.monotonic() < deadline:
                time.sleep(0.3)
                detail = self._read_book()
            checks.update({"reopened_" + k: v for k, v in self._checks(detail).items()})
            page = next((p for p in detail.get("pages", []) if p["id"] == self.pages[2]), {})
            checks["chapter_resumed"] = (
                detail.get("book", {}).get("status") == page.get("status") == "ready"
                and bodies(page) == ["### Observation\n\n" + self.provider.paragraphs[1]]
            )
            checks["one_interrupted_one_resumed"] = self.provider.calls["chapter_2"] == 2
        elif case == "chat":
            session = self._request("sessions/" + self.interrupted_session, saved=True)
            messages = session.get("messages", [])
            checks["checkpoint_before_kill"] = self.saved_before_kill
            checks["partial_text_once"] = [(m["role"], m["content"]) for m in messages] == [
                ("user", self.provider.prompts[1]), ("assistant", self.provider.replies[1])]
            checks["no_stuck_turn"] = session.get("active_turns") == []
            checks["interrupted_not_completed"] = self._sql(
                "SELECT id, status, failure_code FROM turns WHERE session_id=?",
                (self.interrupted_session,),
            ) == [(self.turn, "failed", "worker_lost")]
            checks["not_resent"] = self.provider.calls["chat_2"] == 1
        else:
            raise ValueError("unknown_case")
        return {**result(checks), "fixture_requests": dict(self.provider.calls)}
