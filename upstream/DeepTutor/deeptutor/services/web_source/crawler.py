"""Async documentation-site crawler.

Fetches pages from a base URL, extracts readable text + internal links,
and follows links BFS up to a configurable depth / page count.  Designed
for documentation sites (Docusaurus, MkDocs, GitBook, readthedocs, …)
where the content is in the server-rendered HTML.

Security: every page comes through ``web_fetch.py``, which checks each
address, so a malicious base URL can't be used to scan an internal network.

Output is a list of :class:`CrawledPage` objects — one per discovered
page with ``url``, ``title``, ``markdown``, and ``content_hash``.

An update takes a page away only when the website itself says that it is gone
(ADR 0046): the network can fail in the middle, or ask for a sign-in first.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import dataclass, field
import hashlib
import logging
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote, unquote, urlparse

import httpx

from deeptutor.services.web_source.html_extractor import (
    extract_headings,
    extract_links,
    extract_navigation,
    extract_page_language_and_alternates,
)
from deeptutor.services.web_source.markdown import strip_leading_snapshot_provenance
from deeptutor.services.web_source.robots import CrawlAccess
from deeptutor.tools.web_answers import NotAPage, refuse_a_page_without_text

# Reuse the SSRF guard and HTML extraction from web_fetch
from deeptutor.tools.web_fetch import (
    DEFAULT_TIMEOUT_S,
    DEFAULT_USER_AGENT,
    _extract_readable,
    page_behind,
)

logger = logging.getLogger(__name__)

DEFAULT_MAX_DEPTH = 3
DEFAULT_MAX_PAGES = 200
MAX_CRAWL_DEPTH = 5
MAX_CRAWL_PAGES = DEFAULT_MAX_PAGES
MAX_PAGE_CHARS = 500_000
DEFAULT_CONCURRENCY = 8
#: Before a page that failed is asked for again, and again.
_PAUSES_S = (0.5, 1.0)
#: So many failures in a row mean that the website or the network is away.
_AWAY_AFTER = 16
#: A link to one of these costs a request and never leads to a page.
_A_FILE = re.compile(
    r"\.(?:7z|apk|avi|bmp|css|csv|dmg|docx?|epub|exe|flv|gif|gz|ico|iso|jpe?g|js|json|m4[av]|mov"
    r"|mp[34]|mpe?g|msi|og[gv]|pdf|png|pptx?|rar|rss|svg|tar|tgz|ttf|wav|web[mp]|wmv|woff2?|xlsx?"
    r"|xml|zip)$",
    re.IGNORECASE,
)

#: Why no page of a website could be read, for the learner.
_WHY_NOTHING = {
    "gone": "There is no page at this address any more, or it was mistyped.",
    "file": "This address leads to a file, not to a website.",
    "empty": "This website shows its text only in a browser, so no page could be read.",
    "refused": "The website does not let programs read its pages.",
    "busy": "The website is having trouble right now. Try again later.",
    "unreachable": (
        "The website could not be reached. Check the address and your network, then try again."
    ),
    "private": "Only public web pages can be read, not addresses in your own network.",
    "elsewhere": "This address leads to another website now. Your pages were left as they are.",
}


@dataclass(frozen=True)
class CrawledPage:
    """One crawled documentation page."""

    url: str
    title: str
    markdown: str
    content_hash: str
    headings: list[dict] = field(default_factory=list)
    language: str = ""
    alternate_links: dict[str, str] = field(default_factory=dict)


@dataclass
class CrawlResult:
    """Outcome of a single :func:`crawl_docs_site` invocation."""

    pages: list[CrawledPage] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # Site-wide navigation extracted from sidebar elements.
    navigation_links: list[dict] = field(default_factory=list)
    # How navigation was obtained: "original", "inferred", or "" (none).
    navigation_kind: str = ""
    # Addresses that gave no page, although the website did not say that there is none.
    unread: set[str] = field(default_factory=set)

    @property
    def ok(self) -> bool:
        return len(self.pages) > 0


def _is_internal(url: str, base_host: str, base_path_prefix: str) -> bool:
    """Return True if *url* belongs to the same site under the prefix."""
    parsed = urlparse(url)
    if parsed.hostname != base_host:
        return False
    path = parsed.path.rstrip("/") or "/"
    prefix = base_path_prefix.rstrip("/") or "/"
    # Root prefix: every path on the host is internal.
    if prefix == "/":
        return True
    return path == prefix or path.startswith(prefix + "/")


def _to_filename(url: str, base_path_prefix: str) -> str:
    """Derive a stable ``.md`` filename from a page URL.

    Uses the full URL path (preserving directory structure) so pages from
    different sources sharing the same ``raw/`` directory never collide:

    ``/docs/getting-started/`` → ``docs/getting-started.md``
    ``/zh-cn/docs/intro``      → ``zh-cn/docs/intro.md``
    ``/``                      → ``index.md``

    ``base_path_prefix`` is accepted for signature compatibility but no
    longer stripped — the full path is what makes filenames unique.
    """
    parsed = urlparse(url)
    path = parsed.path.strip("/")
    if not path:
        filename = "index"
    else:
        # Decode one URL component at a time, then quote it back into one
        # filesystem-safe component. Encoded slashes and dot segments must
        # never turn into traversal below the KB's ``raw/`` directory.
        segments: list[str] = []
        for raw_segment in path.split("/"):
            if not raw_segment:
                continue
            decoded = unquote(raw_segment)
            safe = quote(decoded, safe="-_.~")
            if decoded in {".", ".."} or safe in {".", ".."}:
                safe = f"segment-{hashlib.sha256(raw_segment.encode()).hexdigest()[:10]}"
            segments.append(safe or "segment")
        filename = "/".join(segments) or "index"

    # Query-backed documentation routes may share a path while rendering
    # different pages. Keep them distinct without exposing raw query data.
    if parsed.query:
        filename += f"-q-{hashlib.sha256(parsed.query.encode()).hexdigest()[:10]}"
    return filename + ".md"


def _source_filename(source: dict, page_url: str, base_path_prefix: str) -> str:
    """Namespace a page so independent web sources cannot overwrite it."""
    identity = str(source.get("url") or source.get("id") or "")
    namespace = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    return f"_web/{namespace}/{_to_filename(page_url, base_path_prefix)}"


def _contained_path(root: Path, relative: str) -> Path | None:
    """Resolve *relative* below *root*, rejecting legacy traversal metadata."""
    root_resolved = root.resolve()
    candidate = (root_resolved / relative).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        return None
    return candidate


@dataclass
class _Outcome:
    """What one address gave: a page, unless only a browser shows its text, and its links."""

    page: CrawledPage | None
    final_url: str
    links: list[str]
    nav: list[dict]


async def _process_page(
    url: str,
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    access: CrawlAccess,
) -> _Outcome:
    """Fetch and read one page. A busy website or a lost connection is tried again.

    Raises :class:`NotAPage`, whose ``reason`` says what came instead.
    """
    async with sem:
        for pause in (*_PAUSES_S, None):
            try:
                source, final_url, plain = await page_behind(
                    url,
                    client_factory=lambda **_: nullcontext(client),
                    permits=access.permits_request,
                )
                break
            except NotAPage as exc:
                if pause is None or exc.reason not in {"busy", "unreachable"}:
                    raise
                logger.debug("Crawl: %s Trying again in %.1fs", exc, pause)
                await asyncio.sleep(pause)
    return await asyncio.to_thread(_read, source, final_url, plain)


def _read(source: str, url: str, plain: bool) -> _Outcome:
    title, body = _extract_readable(source, url, plain=plain)
    language, alternates = extract_page_language_and_alternates("" if plain else source, url)
    page: CrawledPage | None = CrawledPage(
        url=url,
        title=title,
        markdown=body[:MAX_PAGE_CHARS],
        content_hash=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        headings=extract_headings(body),
        language=language,
        alternate_links=alternates,
    )
    try:
        refuse_a_page_without_text(title, body, url)
    except NotAPage:
        page = None
    return _Outcome(
        page=page,
        final_url=url,
        links=[] if plain else extract_links(source, url),
        nav=[] if plain else extract_navigation(source, url),
    )


def _directory(address: str) -> tuple[str, str]:
    """The host of an address and the part of it that the address stands for.

    /intro/home stands for /intro/*, a root URL for the whole host. Pure URL-path rules (not
    pathlib): Path("/intro/").parent is "/", which would silently widen a section to the
    entire host, and WindowsPath writes its separators as a backslash.
    """
    parsed = urlparse(address)
    path = parsed.path or "/"
    return parsed.hostname or "", path if path.endswith("/") else path.rsplit("/", 1)[0] or "/"


async def crawl_docs_site(
    base_url: str,
    *,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_pages: int = DEFAULT_MAX_PAGES,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    client_factory: Any = None,
    known: Iterable[str] = (),
) -> CrawlResult:
    """Crawl a documentation site starting from *base_url*.

    BFS traversal: fetch *base_url*, extract internal links under the same
    path prefix, follow them up to *max_depth* levels deep and *max_pages*
    total pages. *known* are the pages of the last time. Those that no link
    led to are asked for by their own address at the end.

    Returns a :class:`CrawlResult` with all successfully fetched pages.
    """
    result = CrawlResult()

    # Validate base URL
    try:
        max_depth = int(max_depth)
        max_pages = int(max_pages)
    except (TypeError, ValueError):
        result.errors.append("Crawl depth and page count must be integers")
        return result
    if not 0 <= max_depth <= MAX_CRAWL_DEPTH:
        result.errors.append(f"Crawl depth must be between 0 and {MAX_CRAWL_DEPTH}")
        return result
    if not 1 <= max_pages <= MAX_CRAWL_PAGES:
        result.errors.append(f"Crawl page count must be between 1 and {MAX_CRAWL_PAGES}")
        return result
    parsed = urlparse(base_url)
    if parsed.scheme.lower() not in ("http", "https"):
        result.errors.append(f"Invalid scheme: {parsed.scheme}")
        return result
    if not parsed.hostname:
        result.errors.append("Missing host in base URL")
        return result

    # The hosts and directories whose pages belong to this website.
    scopes = [_directory(base_url)]
    known = remaining = list(known)
    hosts = {_directory(url)[0] for url in known}

    factory = client_factory or (
        lambda: httpx.AsyncClient(
            timeout=timeout_s,
            headers={"User-Agent": DEFAULT_USER_AGENT},
            max_redirects=5,
        )
    )

    visited: set[str] = set()
    queue: deque[tuple[str, int]] = deque([(base_url, 0)])
    concurrency = min(DEFAULT_CONCURRENCY, max_pages)
    sem = asyncio.Semaphore(concurrency)
    failures = 0  # in a row

    async with factory() as client:
        access = CrawlAccess(client)
        # Broken links cost no place among the pages, but they have an end too.
        while failures < _AWAY_AFTER and len(visited) < 5 * max_pages:
            # Dequeue a batch of URLs to process concurrently.
            room = max_pages - len(result.pages) - len(result.unread)
            batch: list[tuple[str, int]] = []
            while (queue or remaining and not batch) and len(batch) < min(concurrency, room):
                if not queue:
                    # No link leads to these, but only their own address can say that they are gone.
                    queue.extend((url, max_depth) for url in remaining)
                    remaining = []
                url, depth = queue.popleft()
                if url not in visited:
                    visited.add(url)
                    batch.append((url, depth))
            if not batch:
                break

            # Fetch and process all pages in the batch concurrently.
            outcomes = await asyncio.gather(
                *(_process_page(url, client, sem, access) for url, _ in batch),
                return_exceptions=True,
            )

            for (url, depth), outcome in zip(batch, outcomes, strict=True):
                if isinstance(outcome, BaseException):
                    expected = isinstance(outcome, NotAPage)
                    logger.log(
                        logging.INFO if expected else logging.WARNING,
                        "Crawl: %s was not read: %s",
                        url,
                        outcome,
                        exc_info=None if expected else outcome,
                    )
                    reason = outcome.reason if isinstance(outcome, NotAPage) else ""
                    if url == base_url:
                        result.errors.append(_WHY_NOTHING.get(reason, str(outcome)))
                        return result
                    failures = failures + 1 if reason in {"busy", "unreachable"} else 0
                    if reason not in {"gone", "file"}:
                        result.unread.add(url)
                    continue
                failures = 0

                # Track redirect target in visited set.
                final_url = outcome.final_url
                visited.add(final_url)
                if url == base_url:
                    host, directory = _directory(final_url)
                    if hosts and host not in hosts:
                        # A network that asks for a sign-in first answers for every website.
                        result.errors.append(_WHY_NOTHING["elsewhere"])
                        return result
                    # The page above a section does not stand for the section.
                    if directory == scopes[0][1] or not scopes[0][1].startswith(directory):
                        scopes.append((host, directory))
                if outcome.page is None or url != base_url and not _belongs(final_url, scopes):
                    result.unread.add(url)
                elif all(page.url != final_url for page in result.pages):
                    result.pages.append(outcome.page)

                # Update navigation (keep the result with the most links). It is
                # most complete on shallow pages.
                if depth <= 1 and len(outcome.nav) > len(result.navigation_links):
                    result.navigation_links = outcome.nav
                    result.navigation_kind = "original"

                # Enqueue discovered links.
                for link in outcome.links if depth < max_depth else ():
                    if link not in visited and _belongs(link, scopes):
                        queue.append((link, depth + 1))

    if not result.pages:
        result.errors.append(_WHY_NOTHING["empty"])
    if result.unread:
        # The crawl may have ended before it came to these.
        result.unread.update(url for url in known if url not in visited)

    # If no sidebar navigation was found, infer a simple hierarchy from
    # the URL paths of all crawled pages.
    if not result.navigation_links and result.pages:
        result.navigation_links = _infer_navigation(result.pages, base_url)
        result.navigation_kind = "inferred" if result.navigation_links else ""

    logger.info(
        "Crawled %s: %d pages (%d not read), nav=%s (%d links)",
        base_url,
        len(result.pages),
        len(result.unread),
        result.navigation_kind,
        len(result.navigation_links),
    )
    return result


def _belongs(url: str, scopes: list[tuple[str, str]]) -> bool:
    """Whether an address can be a page of this website."""
    return not _A_FILE.search(urlparse(url).path) and any(
        _is_internal(url, host, directory) for host, directory in scopes
    )


def _infer_navigation(pages: list[CrawledPage], base_url: str) -> list[dict]:
    """Build a flat navigation list from crawled page URLs.

    Pages are sorted by URL path, and depth is inferred from the number
    of path segments.  This produces a usable (if not perfect) tree when
    the site has no detectable sidebar.
    """
    from urllib.parse import urlparse

    result: list[dict] = []
    seen: set[str] = set()

    for page in sorted(pages, key=lambda p: p.url):
        parsed = urlparse(page.url)
        path = parsed.path.rstrip("/")
        if not path:
            path = "/"
        if path in seen:
            continue
        seen.add(path)

        segments = [s for s in path.split("/") if s]
        # Depth: index page = 0, /docs/ = 1, /docs/intro = 2, etc.
        depth = len(segments)

        title = page.title or segments[-1] if segments else "Home"
        result.append(
            {
                "title": title,
                "url": page.url,
                "path": parsed.path,
                "depth": depth if depth > 0 else 0,
            }
        )

    return result


# ── shared crawl-diff-write pipeline ─────────────────────────────────


@dataclass
class CrawlDiff:
    """Result of crawling a source, diffing against stored hashes, and writing.

    :func:`sync_source` uses this to keep crawl, hash, diff, write, removal,
    and navigation behavior in one bounded implementation.
    """

    ok: bool = True
    error: str = ""
    url: str = ""
    page_hashes: dict[str, str] = field(default_factory=dict)
    page_files: list[str] = field(default_factory=list)
    page_urls: dict[str, str] = field(default_factory=dict)
    pages_added: list[str] = field(default_factory=list)
    pages_updated: list[str] = field(default_factory=list)
    pages_unchanged: list[str] = field(default_factory=list)
    pages_removed: list[str] = field(default_factory=list)
    # Could not be read this time. What was read of them before stays.
    pages_kept: list[str] = field(default_factory=list)
    changed_paths: list[str] = field(default_factory=list)
    navigation: dict = field(default_factory=dict)
    pairings: list[dict] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.page_hashes)

    @property
    def changed_names(self) -> list[str]:
        return self.pages_added + self.pages_updated


async def crawl_and_diff(
    source: dict,
    raw_dir: Path,
    *,
    max_depth: int | None = None,
    max_pages: int | None = None,
) -> CrawlDiff:
    """Crawl one source, diff against stored hashes, write changed pages.

    This shared pipeline is used by ``sync_source``.  It handles:

    1. Crawl the site.
    2. Build ``{filename: content_hash}`` for every page.
    3. Compare with ``source["page_hashes"]`` to compute added/updated/kept/removed.
    4. Write new/changed pages to ``raw_dir``.
    5. Report deleted pages for the caller to remove from raw storage and index.
    6. Build a navigation manifest.

    The caller is responsible for indexing and metadata persistence.
    """
    url = source["url"]
    depth = max_depth if max_depth is not None else source.get("max_depth", DEFAULT_MAX_DEPTH)
    pages = max_pages if max_pages is not None else source.get("max_pages", DEFAULT_MAX_PAGES)

    # 1. Crawl
    try:
        result = await crawl_docs_site(
            url, max_depth=depth, max_pages=pages, known=(source.get("page_urls") or {}).values()
        )
    except Exception as exc:
        logger.exception("Crawl failed for %s", url)
        return CrawlDiff(ok=False, error=str(exc), url=url)

    if not result.ok:
        return CrawlDiff(ok=False, error=result.errors[0], url=url)
    return await asyncio.to_thread(_compare_and_write, source, result, raw_dir)


def _compare_and_write(source: dict, result: CrawlResult, raw_dir: Path) -> CrawlDiff:
    """Steps 2 to 6 of :func:`crawl_and_diff`."""
    from deeptutor.services.web_source.navigation import build_navigation_manifest

    url = source["url"]
    base_path_prefix = urlparse(url).path or "/"
    old_hashes: dict[str, str] = source.get("page_hashes", {})
    # Earlier versions did not remember the addresses.
    old_urls: dict[str, str] = source.get("page_urls") or {}

    # 2. Build current page set
    current: dict[str, str] = {}
    page_contents: dict[str, str] = {}
    page_urls: dict[str, str] = {}
    page_files: list[str] = []

    for page in result.pages:
        fname = _source_filename(source, page.url, base_path_prefix)
        current[fname] = page.content_hash
        page_contents[fname] = page.markdown
        page_urls[fname] = page.url
        page_files.append(fname)

    # 3. Compute changes
    added: list[str] = []
    updated: list[str] = []
    unchanged: list[str] = []
    removed: list[str] = []
    kept: list[str] = []
    unread = {_source_filename(source, address, base_path_prefix) for address in result.unread}

    for fname, chash in current.items():
        old = old_hashes.get(fname)
        if old is None:
            added.append(fname)
        elif old != chash:
            updated.append(fname)
        else:
            target = _contained_path(raw_dir, fname)
            if target is not None and target.is_file():
                unchanged.append(fname)
            else:
                # Metadata can outlive a manually removed/corrupt raw file.
                # Re-stage it even though the remote content hash is stable.
                updated.append(fname)

    for fname in old_hashes:
        if fname in current:
            continue
        target = _contained_path(raw_dir, fname)
        nobody_knows = fname in unread or bool(unread) and fname not in old_urls
        if nobody_knows and target is not None and target.is_file():
            kept.append(fname)
        else:
            removed.append(fname)
    current |= {fname: old_hashes[fname] for fname in kept}
    page_urls |= {fname: old_urls[fname] for fname in kept if fname in old_urls}

    # 4. Write new/changed pages
    changed_paths: list[str] = []
    for fname in added + updated:
        content = page_contents.get(fname, "")
        full_content = strip_leading_snapshot_provenance(content)
        dest = _contained_path(raw_dir, fname)
        if dest is None:
            return CrawlDiff(ok=False, error=f"Unsafe page filename: {fname}", url=url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(full_content, encoding="utf-8")
        changed_paths.append(str(dest))

    # 5. Build navigation manifest. Deletions are deliberately left to the
    # caller, which must purge both the raw file and the retrieval index.
    nav_manifest = build_navigation_manifest(
        result.navigation_links,
        result.navigation_kind,
        page_urls,
    )
    if kept and source.get("navigation"):
        # The one that was made from all pages.
        nav_manifest = source["navigation"]

    # 6. Detect bilingual page pairings across discovered pages
    from deeptutor.services.web_source.bilingual import detect_bilingual_pairings

    page_file_map = {page.url: fname for page, fname in zip(result.pages, page_files)}
    pairings = detect_bilingual_pairings(result.pages, page_file_map)
    if kept:
        earlier = source.get("bilingual_pairings") or []
        pairings += [pairing for pairing in earlier if pairing not in pairings]

    return CrawlDiff(
        ok=True,
        url=url,
        page_hashes=current,
        page_files=page_files + kept,
        page_urls=page_urls,
        pages_added=added,
        pages_updated=updated,
        pages_unchanged=unchanged,
        pages_removed=removed,
        pages_kept=kept,
        changed_paths=changed_paths,
        navigation=nav_manifest,
        pairings=pairings,
    )
