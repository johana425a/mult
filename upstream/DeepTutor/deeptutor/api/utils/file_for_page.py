"""Send a stored file to the page without standing in the way of it."""

from __future__ import annotations

import asyncio
import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import FileResponse, PlainTextResponse
from starlette.types import Receive, Scope, Send

from deeptutor.services.shown_files import ShownFile

_ONE_PART = re.compile(r"bytes=(\d{0,18})-(\d{0,18})")


class FileForPage(FileResponse):
    """A file response with two differences from Starlette's own.

    - It lets go of its file when that is moved or deleted (``services/shown_files.py``).
    - It stops when the page no longer listens. A player asks anew at every jump. The library
      went on reading the old answer to the end of the lecture for nobody.

    A request for several parts at once, which no browser makes for a player, gets the whole file.
    """

    chunk_size = 256 * 1024

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            shown = await asyncio.to_thread(ShownFile, self.path)
        except FileNotFoundError:
            await PlainTextResponse("File not found", status_code=404)(scope, receive, send)
            return
        gone = asyncio.ensure_future(_page_is_gone(receive))
        try:
            await self._send(shown, Headers(scope=scope), scope["method"] == "HEAD", gone, send)
        finally:
            gone.cancel()
            shown.close()
        if self.background is not None:
            await self.background()

    async def _send(
        self, shown: ShownFile, asked: Headers, head: bool, gone: asyncio.Future, send: Send
    ) -> None:
        self.set_stat_headers(shown.stat)
        headers = MutableHeaders(raw=list(self.raw_headers))
        size = shown.stat.st_size
        status, start, end = self.status_code, 0, size
        part = _ONE_PART.fullmatch(asked.get("range", "").strip().lower())
        current = asked.get("if-range") in (None, headers["etag"], headers["last-modified"])
        if part and any(part.groups()) and current:
            first, last = part.groups()
            if first:
                start, end = int(first), min(int(last) + 1 if last else end, end)
            else:
                start = max(end - int(last), 0)
            if start >= end:
                headers["content-range"] = f"bytes */{size}"
                headers["content-length"] = "0"
                await send(
                    {"type": "http.response.start", "status": 416, "headers": headers.raw}
                )
                await send({"type": "http.response.body", "body": b""})
                return
            status = 206
            headers["content-range"] = f"bytes {start}-{end - 1}/{size}"
            headers["content-length"] = str(end - start)
        await send({"type": "http.response.start", "status": status, "headers": headers.raw})
        if head or start == end:
            await send({"type": "http.response.body", "body": b""})
            return
        while start < end and not gone.done():
            chunk = await asyncio.to_thread(shown.read, start, min(self.chunk_size, end - start))
            if not chunk:
                # The file had to move. The connection ends early, and the player asks again.
                return
            start += len(chunk)
            await send(
                {"type": "http.response.body", "body": chunk, "more_body": start < end}
            )


async def _page_is_gone(receive: Receive) -> None:
    while (await receive())["type"] != "http.disconnect":
        pass


__all__ = ["FileForPage"]
