"""A response that is written little by little reaches the page little by little."""

import unittest
from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from deeptutor.api.utils.live_streams import LiveStreamMiddleware

MAIN = Path(__file__).parents[1] / "upstream/DeepTutor/deeptutor/api/main.py"


def stream(media_type, headers=None):
    return lambda _request: StreamingResponse(
        iter(["data: 1\n\n"]), media_type=media_type, headers=headers)


class LiveStreams(unittest.TestCase):
    def setUp(self):
        app = Starlette(routes=[
            Route("/events", stream("text/event-stream")),
            Route("/lines", stream("application/x-ndjson", {"Cache-Control": "no-cache"})),
            Route("/private", stream("text/event-stream", {"Cache-Control": "no-store"})),
            Route("/data", lambda _request: JSONResponse({"ok": True})),
        ])
        app.add_middleware(LiveStreamMiddleware)
        self.client = TestClient(app)

    def cache_control(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        return response.headers.get("cache-control")

    def test_no_hop_may_hold_a_stream_back(self):
        self.assertEqual(self.cache_control("/events"), "no-cache, no-transform")
        self.assertEqual(self.cache_control("/lines"), "no-cache, no-transform")
        self.assertEqual(self.client.get("/events").text, "data: 1\n\n")

    def test_what_a_route_asked_for_is_kept(self):
        self.assertEqual(self.cache_control("/private"), "no-store, no-transform")

    def test_other_answers_are_left_alone(self):
        self.assertIsNone(self.cache_control("/data"))

    def test_the_server_uses_it(self):
        self.assertIn("app.add_middleware(LiveStreamMiddleware)", MAIN.read_text("utf-8"))


if __name__ == "__main__":
    unittest.main()
