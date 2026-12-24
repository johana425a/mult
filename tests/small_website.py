"""A small website on this computer for tests: its pages can fail, move, or turn into files."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading


class Website:
    """What ``pages`` holds for a path is what a request gets.

    A text is a page and bytes are a file. A number is an error, ``->address`` a
    redirect, and ``None`` a line that breaks before the answer. A tuple has the
    headers in front of the answer, or only the type of it. The entries of a list
    are the answers to one request after another; the last one stays.
    """

    def __init__(self) -> None:
        self.pages: dict[str, object] = {"/robots.txt": 404}
        self.asked: list[str] = []
        self.headers: dict[str, dict[str, str]] = {}  # of the last request for a path
        site = self

        class Answer(BaseHTTPRequestHandler):
            def do_GET(self):
                site.asked.append(self.path)
                site.headers[self.path] = dict(self.headers)
                headers, page = {}, site._next(self.path)
                if isinstance(page, tuple):
                    headers, page = page
                if isinstance(headers, str):
                    headers = {"Content-Type": headers}
                if page is None:
                    self.close_connection = True
                    return None
                if isinstance(page, int):
                    return self.send_error(page)
                if isinstance(page, str) and page.startswith("->"):
                    headers, page = {"Location": page[2:]}, b""
                body = page if isinstance(page, bytes) else page.encode()
                self.send_response(302 if "Location" in headers else 200)
                for name, value in {"Content-Type": "text/html; charset=utf-8", **headers}.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_said):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
        self.port = self.server.server_address[1]
        self.address = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def _next(self, path: str):
        page = self.pages.get(path, 404)
        if isinstance(page, list):
            return page.pop(0) if len(page) > 1 else page[0]
        return page

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
