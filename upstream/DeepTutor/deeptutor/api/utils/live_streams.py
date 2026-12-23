"""Deliver a live response to the page while it is being written."""

from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

LIVE_TYPES = ("text/event-stream", "application/x-ndjson")


class LiveStreamMiddleware:
    """Ask every hop between the server and the page to pass a stream on at once.

    The web server in front of this API compresses text. A compressor waits until
    it has enough to work with, so progress lines stayed there, unseen, until the
    whole run was over. ``no-transform`` keeps it from compressing the response.
    Setting this here covers every route that streams, also the next one.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def start_live(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if headers.get("content-type", "").startswith(LIVE_TYPES):
                    rules = [rule.strip() for rule in headers.get("cache-control", "").split(",")]
                    if "no-store" not in rules:
                        rules.append("no-cache")
                    rules.append("no-transform")
                    headers["cache-control"] = ", ".join(dict.fromkeys(filter(None, rules)))
                    headers["x-accel-buffering"] = "no"
            await send(message)

        await self.app(scope, receive, start_live)
