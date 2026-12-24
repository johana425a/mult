"""What came back from an address: a page, a file, or a page without its text (ADR 0099).

A PDF read as a page gave thousands of lines of its code, and a page that only
scripts fill gave a title and nothing else. Both looked like a success, in the
reading library as in what a model was told. Everything here judges an answer
that has arrived; ``web_fetch.py`` asks for it.
"""

from __future__ import annotations

from html import unescape
from pathlib import Path
import re
from urllib.parse import unquote_to_bytes, urljoin, urlsplit

import httpx

#: Enough of an answer to tell a file from a page.
FIRST_BYTES = 4096

_DOCUMENTS = {
    "application/pdf": ".pdf",
    "application/epub+zip": ".epub",
    "application/msword": ".doc",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}
_NAME = re.compile(r"filename\s*=\s*(?:\"([^\"]*)\"|([^;]+))", re.IGNORECASE)
_NAME_WITH_ENCODING = re.compile(r"filename\*\s*=\s*([\w-]*)'[^']*'([^;\s]+)", re.IGNORECASE)
_BEGINS_AS_HTML = re.compile(
    r"\s*(?:<!--.*?-->\s*)*<(?:!doctype\s+html|html|head|body)\b", re.DOTALL | re.IGNORECASE
)

#: A page that only sends its reader on is short.
_FORWARDING_CHARS = 20_000
_ATTRIBUTE = re.compile(r"([\w-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>]+))")
_AT_ONCE = re.compile(r"\s*[0-5](?:\.\d*)?\s*[;,]\s*url\s*=\s*(.+)", re.IGNORECASE)

#: A page that says no more than this may be a notice instead of the page.
_NOTICE_CHARS = 300
_NEEDS_A_BROWSER = re.compile(
    r"\b(?:enable|requires?|needs?|turn on|activate)\b.{0,40}\bjavascript\b"
    r"|n[o']t\b.{0,40}\bwithout javascript\b"
    r"|\bjavascript\b.{0,40}\b(?:enabled|disabled|required|turned off|not supported)\b"
    r"|(?:启用|开启|打开|允许|需要).{0,20}javascript"
    r"|javascript.{0,20}(?:启用|开启|打开|禁用|关闭)"
    r"|^\W*(?:(?:loading|please wait|redirecting)\b"
    r"|(?:页面|正在)?加载中?|请稍候|请稍等|正在跳转).{0,20}$",
    re.IGNORECASE | re.DOTALL,
)
_ASKS_FOR_A_PERSON = re.compile(
    r"captcha|are you (?:a robot|human)|you are (?:not a robot|human)|unusual traffic"
    r"|checking your browser|just a moment|access denied"
    r"|环境异常|完成验证|安全验证|人机验证|滑动验证|访问过于频繁|输入验证码",
    re.IGNORECASE,
)


class NotAPage(Exception):
    """There is no page to read. ``str()`` of it is for a model, ``reason`` for the screens."""

    def __init__(self, reason: str, error: str, *, url: str = "", filename: str = "") -> None:
        super().__init__(error)
        self.reason, self.url, self.filename = reason, url, filename


def refuse_a_file(response: httpx.Response, url: str, first: bytes) -> None:
    """Raise :class:`NotAPage` when ``first``, the beginning of the answer, is that of a file.

    The bytes decide: many servers call a document a page, or do not say what it is.
    """
    if _is_a_file(response, first):
        name = _name_of_the_file(response, url, first)
        raise NotAPage(
            "file",
            f"The address {url} leads to a file ({name}), not to a web page."
            " Its text was not read.",
            url=url,
            filename=name,
        )


def refuse_a_page_without_text(title: str, markdown: str, url: str) -> None:
    """Raise :class:`NotAPage` when a page came as a frame that a browser would have filled."""
    if "![" in markdown:
        return
    text = re.sub(r"^#+ ", "", markdown, flags=re.MULTILINE).replace(title, "").strip()
    notice = markdown if len(text) <= _NOTICE_CHARS else ""
    if _ASKS_FOR_A_PERSON.search(notice):
        raise NotAPage(
            "refused",
            f"The website at {url} asks for a check that only a person can pass.",
            url=url,
        )
    if not re.search(r"\w", text) or notice and _NEEDS_A_BROWSER.search(text):
        raise NotAPage(
            "empty",
            f"The page at {url} came without its text: it shows that only in a browser.",
            url=url,
        )


def leads_on_to(page: str, url: str) -> str:
    """Where a short page sends its reader at once, as the links of a search engine do."""
    if len(page) > _FORWARDING_CHARS:
        return ""
    for tag in re.findall(r"<meta\b[^>]*>", page, re.IGNORECASE):
        said = {name.lower(): a or b or c for name, a, b, c in _ATTRIBUTE.findall(tag)}
        found = _AT_ONCE.match(said.get("content", ""))
        if said.get("http-equiv", "").lower() == "refresh" and found:
            address = urljoin(url, unescape(found[1]).strip("'\" "))
            return address if address != url else ""
    return ""


def is_plain(response: httpx.Response, text: str) -> bool:
    """Whether what looks like a tag belongs to the text, as in the source of a program."""
    kind = _kind(response)
    plain = kind == "application/json" or (
        kind.startswith("text/") and kind != "text/html" and not kind.endswith("xml")
    )
    return plain and not _BEGINS_AS_HTML.match(text)


def _kind(response: httpx.Response) -> str:
    return response.headers.get("content-type", "").split(";")[0].strip().lower()


def _is_a_file(response: httpx.Response, first: bytes) -> bool:
    if _begins(first, b"%PDF-", b"{\\rtf", b"%!PS"):
        return True
    if _kind(response).startswith(("image/", "audio/", "video/", "font/")):
        return True
    # A text holds zero bytes only in two encodings, which name themselves. A single one is a slip.
    wide = (response.charset_encoding or "").lower().startswith(("utf-16", "utf-32"))
    marked = first.startswith((b"\xff\xfe", b"\xfe\xff"))
    return first.count(0) * 500 > len(first) and not wide and not marked


def _begins(first: bytes, *signs: bytes) -> bool:
    return first.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(signs)


def _name_of_the_file(response: httpx.Response, url: str, first: bytes) -> str:
    """The name under which a browser would save it, with the ending that belongs to it."""
    headers = response.headers
    said = headers.get("content-disposition", "")
    said = _spelled(said.encode(getattr(headers, "encoding", None) or "utf-8", "replace"))
    if found := _NAME_WITH_ENCODING.search(said):
        name = _spelled(unquote_to_bytes(found[2]), found[1])
    elif found := _NAME.search(said):
        name = _spelled(unquote_to_bytes(found[1] or found[2] or ""))
    else:
        name = _spelled(unquote_to_bytes(urlsplit(url).path))
    name = name.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].strip() or "file"
    is_pdf = _begins(first, b"%PDF-")
    ending = ".pdf" if is_pdf else _DOCUMENTS.get(_kind(response), "")
    written = Path(name).suffix.lower()
    if written == ending or not is_pdf and written in _DOCUMENTS.values():
        return name
    return name + ending


def _spelled(raw: bytes, encoding: str = "") -> str:
    """A name in the encoding it names, in UTF-8, or as older servers in China write it."""
    for one in (encoding, "utf-8"):
        try:
            return raw.decode(one)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("gb18030", "replace")


__all__ = [
    "FIRST_BYTES",
    "NotAPage",
    "is_plain",
    "leads_on_to",
    "refuse_a_file",
    "refuse_a_page_without_text",
]
