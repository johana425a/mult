"""A failed trial of a service says what kind of failure it was, and nothing more."""
import asyncio
import json
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from deeptutor.services.settings.service_preview import preview_events


def trial(base_url, binding="searxng", api_key=""):
    catalog = {
        "connections": [{"id": "c", "name": "x", "provider": binding, "binding": binding, "api_key": api_key, "base_url": base_url, "source_service": "search"}],
        "services": {"search": {"active_profile_id": "p", "active_model_id": None, "profiles": [
            {"id": "p", "name": "x", "provider": binding, "provider_ref": {"connection_id": "c"}, "models": []}]}},
    }

    async def collect():
        return [event async for event in preview_events(catalog, "search", "p", None, "线粒体")]

    return asyncio.run(collect())


def picture(base_url):
    catalog = {
        "connections": [{"id": "c", "name": "x", "provider": "custom", "source_service": "imagegen",
                         "base_url": base_url, "api_key": "secret-key"}],
        "services": {"imagegen": {"active_profile_id": "p", "active_model_id": "m", "profiles": [
            {"id": "p", "name": "x", "binding": "custom", "provider_ref": {"connection_id": "c", "binding": "custom"},
             "models": [{"id": "m", "name": "gpt-image-1", "model": "gpt-image-1"}]}]}},
    }

    async def collect():
        from deeptutor.services.config import get_model_catalog_service

        resolved = get_model_catalog_service().resolve_connections(catalog)
        return [event async for event in preview_events(resolved, "imagegen", "p", "m", "线粒体")]

    return asyncio.run(collect())


@contextmanager
def answering(status, body):
    """A provider that refuses every request in the same way."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1"
    finally:
        server.shutdown()
        server.server_close()


class ServicePreviewReasonTests(unittest.TestCase):
    def test_a_missing_address_and_a_missing_key_are_named(self):
        self.assertEqual("address_missing", trial("")[-1]["reason"])
        self.assertEqual("key_missing", trial("", binding="brave")[-1]["reason"])

    def test_an_unreachable_address_is_named_without_its_text(self):
        last = trial("http://127.0.0.1:9/private-path", api_key="secret-key")[-1]
        self.assertEqual({"type": "error", "code": "failed", "reason": "model_connection_failed"}, last)
        self.assertNotIn("private-path", json.dumps(last))

    def test_a_picture_service_names_its_problem_too(self):
        self.assertEqual("address_missing", picture("")[-1]["reason"])
        self.assertEqual("model_connection_failed", picture("http://127.0.0.1:9/v1")[-1]["reason"])
        for status, body, reason in (
            (401, '{"error": "bad secret-key"}', "account_sign_in_required"),
            (404, '{"error": {"code": "model_not_found"}}', "model_not_found"),
            (429, '{"error": "slow down"}', "model_rate_or_quota_limit"),
        ):
            with self.subTest(status=status), answering(status, body) as address:
                last = picture(address)[-1]
                self.assertEqual({"type": "error", "code": "failed", "reason": reason}, last)


if __name__ == "__main__":
    unittest.main()
