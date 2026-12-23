"""テスト専用のローカル応答器。外部に接続せず、要求や認証ヘッダーを保存しない。"""

from __future__ import annotations

from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
from threading import Event, Thread
import time


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        model = self.server.fixture
        if self.path != "/v1/chat/completions" or not secrets.compare_digest(
            self.headers.get("Authorization", ""), "Bearer " + model.nonce
        ):
            self.send_error(403)
            return
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= 4 * 1024 * 1024:
            self.send_error(413)
            return
        body = json.loads(self.rfile.read(length))
        if body.get("model") != model.name:
            self.send_error(400)
            return

        kind, content = model.answer(body["messages"])
        model.calls[kind] += 1
        common = dict(id="chatcmpl-" + secrets.token_hex(8), model=model.name, created=int(time.time()))
        if not body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            message = {"role": "assistant", "content": content}
            self.wfile.write(json.dumps({
                **common, "object": "chat.completion",
                "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            }).encode())
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        def emit(delta, finish=None):
            payload = {
                **common, "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
            self.wfile.write(("data: " + json.dumps(payload) + "\n\n").encode())
            self.wfile.flush()

        try:
            emit({"role": "assistant"})
            emit({"content": content})
            if kind == model.gate:
                # 生成中の実プロセスを終了するまで最終チャンクを返さない。
                model.started.set()
                model.release.wait(90)
                return
            emit({}, "stop")
            self.wfile.write(b"data: [DONE]\n\n")
        except (ConnectionError, TimeoutError):
            # 強制終了したアプリへの送信が中断されるのは正常。
            pass


class LocalModel:
    name = "offline-interruption-fixture"

    def __init__(self):
        self.nonce = secrets.token_urlsafe(24)
        self.tag = secrets.token_hex(6)
        self.prompts = [f"Station {i} / {self.tag}" for i in (1, 2)]
        self.replies = [f"Reading {i} recorded at midday. Reference {self.tag}." for i in (1, 2)]
        self.chapters = [f"Gauge {i} / {self.tag}" for i in (1, 2)]
        self.paragraphs = [f"Gauge {i} recorded {i * 5} mm of rain. Sample {self.tag}." for i in (1, 2)]
        self.calls = Counter()
        self.gate = None
        self.started, self.release = Event(), Event()

    def __enter__(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.fixture = self
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.resume()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def hold(self, kind):
        self.started.clear()
        self.release = Event()
        self.gate = kind

    def resume(self):
        self.gate = None
        self.release.set()

    def answer(self, messages):
        prompt = "\n".join(str(m.get("content", "")) for m in messages)
        for i, chapter in enumerate(self.chapters):
            if chapter in prompt:
                if "Subsection heading:" in prompt:
                    return f"chapter_{i+1}", self.paragraphs[i]
                if "Section role:" in prompt:
                    return "outline", json.dumps({"subsections": [{"heading": "Observation"}]})
                return "plan", json.dumps({"blocks": [{"type": "section", "focus": "Rain"}]})
        if "estimated_chapters" in prompt:
            return "book", json.dumps({"title": "Rain records", "estimated_chapters": 2})
        for i in (1, 0):
            if self.prompts[i] in prompt:
                return f"chat_{i+1}", self.replies[i]
        return "other", "Field notebook"
