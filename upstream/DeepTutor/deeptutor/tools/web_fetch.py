"""HTTP fetch + readable-content extraction for the chat ``web_fetch`` tool.

Kept deliberately self-contained: a single async entrypoint
:py:func:`fetch_url_as_markdown` that takes a URL and returns either the
extracted text (with a ``url`` field for citation) or a structured error.
The chat pipeline calls it via the thin ``WebFetchTool`` wrapper in
``deeptutor/tools/builtin/__init__.py``; no internal global state, no
hidden side-effects — easy to test by passing a mock httpx client.

Security stance (kept tight on purpose because the model decides
arguments, not a human):

* Only ``http://`` / ``https://`` schemes accepted.
* IP literals and hostnames resolving to **any private / loopback / link-local**
  address are rejected up front. The strict-host check happens both
  pre-flight (against the parsed URL) and post-redirect (against the
  final resolved URL) so a redirect to ``127.0.0.1`` can't slip past.
* Response size is hard-capped at ``MAX_RESPONSE_BYTES``; we stop reading
  once the body grows past this even before the server finishes.
* Extracted text is truncated to ``max_chars`` (default 50 000 chars,
  caller-overridable) with a ``…[truncated]`` marker.

An address can also lead to a file, or to a page that has no text before a
browser has run its scripts. Both are said, never passed on as the text of a
page (``web_answers.py``). :py:func:`download_file` saves a file under the same
checks.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import lru_cache
import ipaddress
import logging
from pathlib import Path
import re
import socket
import time
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import getproxies

import httpx

from deeptutor.tools.web_answers import (
    FIRST_BYTES,
    NotAPage,
    is_plain,
    leads_on_to,
    refuse_a_file,
    refuse_a_page_without_text,
)
from deeptutor.utils.text_encoding import decode_page

logger = logging.getLogger(__name__)

DEFAULT_MAX_CHARS = 50_000
MAX_RESPONSE_BYTES = 4 * 1024 * 1024  # 4 MB — safety cap on raw download
DEFAULT_TIMEOUT_S = 15.0
PAGE_TIMEOUT_S = 60.0  # for the whole of a page that arrives drop by drop
FILE_TIMEOUT_S = 1800.0  # for the whole of a file
DEFAULT_USER_AGENT = "DeepTutor/1.0 (+https://hkuds.dev/deeptutor)"
ALLOWED_SCHEMES = {"http", "https"}
MAX_REDIRECTS = 5

# Clash, sing-box and others that take the whole computer (TUN) answer every name
# with an address of this range, which belongs to nobody (RFC 2544), and look up
# the real one themselves. The Host has the same rule (public_web_fetch.mjs).
_STAND_INS = ipaddress.ip_network("198.18.0.0/15")
# Services that answer under an address of their own, so that nobody has to look
# up theirs. The last one is in China.
_NAME_SERVICES = (
    "https://1.1.1.1/dns-query",
    "https://8.8.8.8/resolve",
    "https://223.5.5.5/resolve",
)

# Cheap inline HTML → text. Good enough for blog / docs / arxiv abstract
# pages. For JS-heavy SPAs the tool will return the bare HTML scaffold —
# the docstring tells the model it may fail in that case, so it won't
# fabricate around an empty result.
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.DOTALL | re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"[ \t]+")
_BLANK_LINE_RE = re.compile(r"\n{3,}")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class FetchOutcome:
    """Result of a single ``web_fetch`` invocation.

    ``ok=True`` paths populate ``markdown`` and ``url`` (the final
    resolved URL after redirects). ``ok=False`` paths populate ``error``
    with a one-line description suitable to surface back to the model, and
    ``reason`` with a word for those who tell a person: ``gone``, ``refused``,
    ``busy``, ``unreachable``, ``private``, ``empty``, ``too_large`` or ``file``.
    The last comes with the ``filename``, whose ending says what the file is.
    """

    ok: bool
    markdown: str = ""
    url: str = ""
    title: str = ""
    truncated: bool = False
    error: str = ""
    reason: str = ""
    filename: str = ""


async def fetch_url_as_markdown(
    url: str,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    user_agent: str = DEFAULT_USER_AGENT,
    client_factory: Any = None,
    host_validator: Any = None,
) -> FetchOutcome:
    """Fetch ``url`` and extract readable text.

    ``client_factory`` accepts a no-arg callable returning an
    ``httpx.AsyncClient``-compatible context manager. ``host_validator``
    is a ``(host: str) -> bool`` that returns ``True`` iff the host
    should be **rejected** as private/loopback — defaults to
    :py:func:`_is_disallowed_host`. Both default to real production
    behaviour; tests inject stubs to bypass DNS or network I/O.
    """
    try:
        raw, final_url, plain = await page_behind(
            url,
            timeout_s=timeout_s,
            user_agent=user_agent,
            client_factory=client_factory,
            host_validator=host_validator,
        )
        # A large page takes half a second, and nothing else would answer meanwhile.
        title, body = await asyncio.to_thread(_extract_readable, raw, final_url, plain=plain)
        refuse_a_page_without_text(title, body, final_url)
        if plain:
            title = Path(unquote(urlsplit(final_url).path)).name
    except NotAPage as exc:
        return _nothing(exc)
    except Exception as exc:  # pragma: no cover — defensive
        return FetchOutcome(ok=False, error=f"Unexpected fetch failure: {exc}")

    truncated = False
    if len(body) > max_chars:
        body = body[:max_chars].rstrip() + "\n…[truncated]"
        truncated = True
    return FetchOutcome(ok=True, markdown=body, url=final_url, title=title, truncated=truncated)


async def download_file(
    url: str,
    target: Path,
    *,
    max_bytes: int,
    timeout_s: float = PAGE_TIMEOUT_S,
    user_agent: str = DEFAULT_USER_AGENT,
    client_factory: Any = None,
    host_validator: Any = None,
) -> FetchOutcome:
    """Save what is behind a public address as ``target``, byte for byte."""
    try:
        async with (
            asyncio.timeout(FILE_TIMEOUT_S),
            _answer_of(
                url,
                accept="*/*",
                timeout_s=timeout_s,
                user_agent=user_agent,
                client_factory=client_factory,
                host_validator=host_validator,
            ) as (response, final_url),
        ):
            size = 0
            with target.open("wb") as sink:
                async for piece in response.aiter_bytes(1024 * 1024):
                    size += len(piece)
                    if size > max_bytes:
                        raise NotAPage(
                            "too_large",
                            f"The file at {final_url} is larger than {max_bytes // 1024**2} MB.",
                            url=final_url,
                        )
                    await asyncio.to_thread(sink.write, piece)
    except NotAPage as exc:
        return _nothing(exc)
    except TimeoutError:
        return FetchOutcome(
            ok=False, url=url, error=f"The file at {url} arrives too slowly.", reason="too_large"
        )
    return FetchOutcome(ok=True, url=final_url)


async def page_behind(
    url: str,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    user_agent: str = DEFAULT_USER_AGENT,
    client_factory: Any = None,
    host_validator: Any = None,
    permits: Callable[[str], Awaitable[bool]] | None = None,
) -> tuple[str, str, bool]:
    """The source of a page, its own address, and whether it is plain text.

    ``permits`` is asked before every request. Raises :class:`NotAPage`, whose ``reason``
    says what came instead.
    """
    for _ in range(3):
        async with _answer_of(
            url,
            accept="text/html,application/xhtml+xml,*/*;q=0.5",
            timeout_s=timeout_s,
            user_agent=user_agent,
            client_factory=client_factory,
            host_validator=host_validator,
            permits=permits,
        ) as (response, final_url):
            page = await _read_page(response, final_url)
            plain = is_plain(response, page)
        url = "" if plain else leads_on_to(page, final_url)
        if not url:
            return page, final_url, plain
    raise NotAPage("refused", f"The page at {final_url} only leads on to others.", url=final_url)


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _nothing(exc: NotAPage) -> FetchOutcome:
    return FetchOutcome(
        ok=False, url=exc.url, error=str(exc), reason=exc.reason, filename=exc.filename
    )


@asynccontextmanager
async def _answer_of(
    url: str,
    *,
    accept: str,
    timeout_s: float,
    user_agent: str,
    client_factory: Any,
    host_validator: Any,
    permits: Callable[[str], Awaitable[bool]] | None = None,
) -> AsyncIterator[tuple[httpx.Response, str]]:
    """The answer behind a public address, and the address that gave it.

    Redirects are followed by hand so that every hop is validated *before* it
    is contacted. ``follow_redirects=True`` only lets us inspect the final URL,
    by which point the client has already connected to each intermediate host.
    """
    current_url = (url or "").strip().strip("`\"'")
    factory = client_factory or _default_client_factory
    async with _told_as_unreachable(), factory(timeout=timeout_s, user_agent=user_agent) as client:
        for hop in range(MAX_REDIRECTS + 1):
            current = urlsplit(current_url)
            host = (current.hostname or "").strip()
            if current.scheme.lower() not in ALLOWED_SCHEMES or not host:
                raise NotAPage("refused" if hop else "", _not_an_address(current.scheme, hop))
            # Looking up a name can take many seconds, and nothing else would answer meanwhile.
            if barred := await asyncio.to_thread(host_validator or _why_not, host):
                if barred == "unreachable":
                    raise NotAPage(
                        "unreachable",
                        f"The name {host} has no address: there is no such website, "
                        "or this computer has no network.",
                    )
                raise NotAPage(
                    "private",
                    f"Redirect to private/loopback host blocked: {host}."
                    if hop
                    else f"Refusing to fetch private/loopback host: {host}.",
                )
            if permits is not None and not await permits(current_url):
                raise NotAPage(
                    "refused",
                    f"The robots.txt of {host} does not allow {current_url}.",
                    url=current_url,
                )
            async with client.stream(
                "GET",
                current_url,
                headers={"User-Agent": user_agent, "Accept": accept},
                follow_redirects=False,
            ) as response:
                location = response.headers.get("location", "")
                if response.status_code in {301, 302, 303, 307, 308} and location:
                    current_url = urljoin(current_url, location)
                    continue
                final_url = str(response.url) or current_url
                if response.status_code >= 400:
                    raise NotAPage(
                        _meaning_of(response.status_code),
                        f"HTTP {response.status_code} from {final_url}.",
                        url=final_url,
                    )
                yield response, final_url
                return
    raise NotAPage("refused", "Too many HTTP redirects.")


@asynccontextmanager
async def _told_as_unreachable() -> AsyncIterator[None]:
    try:
        yield
    except httpx.HTTPError as exc:
        # Some broken connections come without a word.
        said = str(exc) or type(exc).__name__
        raise NotAPage("unreachable", f"Network error: {said}") from exc


def _not_an_address(scheme: str, hop: int) -> str:
    if hop:
        return "Redirect target is not a valid HTTP URL."
    if scheme.lower() in ALLOWED_SCHEMES:
        return "URL is missing a host."
    return f"Unsupported URL scheme: {scheme or '(empty)'}. Use http:// or https://."


def _meaning_of(status: int) -> str:
    if status in (404, 410):
        return "gone"
    return "busy" if status in (408, 425, 429) or status >= 500 else "refused"


def _default_client_factory(*, timeout: float, user_agent: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=timeout,
        headers={"User-Agent": user_agent},
        max_redirects=5,
    )


def _is_disallowed_host(host: str) -> bool:
    """Block hosts that resolve to private / loopback / link-local IPs.

    Handles both raw IP literals (``127.0.0.1`` / ``[::1]``) and DNS
    names. Every resolved address must be public because the HTTP client later
    connects by hostname and may select any answer. DNS failures and malformed
    answer rows are treated as disallowed so validation fails closed.
    """
    return bool(_why_not(host))


def _why_not(host: str) -> str:
    """``private``, ``unreachable`` for a name without an address, nothing for a public host."""
    candidate = host.strip("[]")
    try:
        return "private" if _is_disallowed_ip(ipaddress.ip_address(candidate)) else ""
    except ValueError:
        pass
    lower = candidate.lower()
    if lower in {"localhost", "ip6-localhost", "ip6-loopback"} or lower.endswith(".local"):
        return "private"
    try:
        addresses = _addresses_of(candidate)
    except (OSError, IndexError, TypeError, ValueError):
        addresses = []
    if not addresses:
        return "unreachable"
    return "private" if any(_is_disallowed_ip(ip) for ip in addresses) else ""


def _addresses_of(name: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """What this computer knows, or a name service where a proxy program stands in between.

    Behind a proxy the names of blocked websites often have no address at all, and
    the proxy finds them all the same. The way to the name services leads through it.
    """
    try:
        found = [ipaddress.ip_address(info[4][0]) for info in socket.getaddrinfo(name, None)]
    except OSError:
        if not getproxies().keys() & {"http", "https", "all"}:
            raise
        found = []
    if found and not any(ip in _STAND_INS for ip in found):
        return found
    real = _real_addresses(name.lower().encode("idna").decode(), int(time.monotonic() // 600))
    return [ipaddress.ip_address(one) for one in real]


@lru_cache(maxsize=256)
def _real_addresses(name: str, _ten_minutes: int) -> tuple[str, ...]:
    """What a name service says: no address for a name that only this network knows."""
    with httpx.Client(timeout=4.0) as client:
        for service in _NAME_SERVICES:
            try:
                answer = client.get(
                    service,
                    params={"name": name, "type": "A"},
                    headers={"Accept": "application/dns-json"},
                ).json()
                return tuple(
                    row["data"] for row in answer.get("Answer") or () if row.get("type") == 1
                )
            except (httpx.HTTPError, ValueError, AttributeError, KeyError):
                continue
    raise OSError(f"no name service can be reached for {name}")


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


async def _read_page(response: httpx.Response, url: str) -> str:
    """A page up to the limit of its size. Raises :class:`NotAPage` at the beginning of a file."""
    page, looked = bytearray(), False
    try:
        async with asyncio.timeout(PAGE_TIMEOUT_S):
            async for piece in response.aiter_bytes():
                page.extend(piece)
                if not looked and len(page) >= FIRST_BYTES:
                    looked = True
                    refuse_a_file(response, url, bytes(page[:FIRST_BYTES]))
                if len(page) >= MAX_RESPONSE_BYTES:
                    break
    except TimeoutError as exc:
        raise NotAPage("busy", f"The page at {url} arrives too slowly.", url=url) from exc
    if not looked:
        refuse_a_file(response, url, bytes(page))
    return decode_page(bytes(page), response.charset_encoding)


async def _bounded_read(response: httpx.Response, limit: int) -> str:
    """Stream-read at most ``limit`` bytes from ``response`` then stop.

    Avoids holding hundreds of MB if a server (or an LLM-supplied URL)
    points at a huge resource.
    """
    buf = bytearray()
    async for chunk in response.aiter_bytes():
        buf.extend(chunk)
        if len(buf) >= limit:
            break
    return decode_page(bytes(buf), response.charset_encoding)


def _extract_readable(
    html_or_text: str, base_url: str = "", *, plain: bool = False
) -> tuple[str, str]:
    """Return ``(title, body_text)`` extracted from an HTML string.

    For non-HTML payloads (plain text, JSON dumps) just normalises
    whitespace and returns the input as-is — the model still gets
    something usable. With ``plain`` its lines stay as they are: a program has
    signs that look like tags, and its indentation means something.
    """
    if plain:
        return "", "\n".join(html_or_text.splitlines()).strip("\n")
    title = ""
    if "<" in html_or_text and ">" in html_or_text:
        # Immersive Reading needs article structure rather than a page-wide
        # text dump. Reuse the product's mature documentation/article extractor
        # when lxml is available; the regex path below remains a lean-install
        # fallback for malformed pages or environments without that dependency.
        try:
            from deeptutor.services.web_source.html_extractor import (
                extract_article_markdown,
            )

            return extract_article_markdown(html_or_text, base_url=base_url)
        except Exception:
            logger.debug("structured HTML extraction failed; using text fallback", exc_info=True)
        title_match = _TITLE_RE.search(html_or_text)
        if title_match:
            title = re.sub(r"\s+", " ", title_match.group(1)).strip()
        stripped = _SCRIPT_STYLE_RE.sub(" ", html_or_text)
        stripped = _TAG_RE.sub(" ", stripped)
        # Decode common entities cheaply (full entity table is overkill).
        stripped = (
            stripped.replace("&nbsp;", " ")
            .replace("&amp;", "&")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&quot;", '"')
            .replace("&#39;", "'")
        )
        body = stripped
    else:
        body = html_or_text
    body = _WHITESPACE_RE.sub(" ", body)
    body = "\n".join(line.strip() for line in body.splitlines())
    body = _BLANK_LINE_RE.sub("\n\n", body).strip()
    if title:
        body = f"# {title}\n\n{body}"
    return title, body


__all__ = [
    "DEFAULT_MAX_CHARS",
    "FetchOutcome",
    "download_file",
    "fetch_url_as_markdown",
    "page_behind",
]
