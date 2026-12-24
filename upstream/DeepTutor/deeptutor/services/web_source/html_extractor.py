"""What a web page says besides its text: its links, its navigation, its headings, its language.

The text itself is written down by ``page_text.py``.
"""

from __future__ import annotations

import re
from urllib.parse import urldefrag, urljoin, urlparse

from lxml import etree

from deeptutor.services.web_source.page_text import page_markdown, parse_page

# ── Navigation extraction ────────────────────────────────────────────

# XPath selectors for sidebar / navigation containers, in priority order.
_SIDEBAR_XPATHS = [
    # Docusaurus / Starlight
    "//nav[contains(@class, 'theme-doc-sidebar-menu')]",
    "//div[contains(@class, 'theme-doc-sidebar-container')]//nav",
    "//nav[contains(@class, 'sidebar')]//nav",
    # MkDocs
    "//div[contains(@class, 'md-sidebar--primary')]//nav",
    "//nav[contains(@class, 'md-nav--primary')]",
    # GitBook
    "//div[contains(@class, 'book-summary')]",
    "//nav[contains(@class, 'navigation-sidebar')]",
    # ReadTheDocs / Sphinx
    "//div[contains(@class, 'wy-nav-side')]//ul",
    "//div[contains(@class, 'sphinxsidebar')]",
    # VuePress / VitePress
    "//div[contains(@class, 'sidebar')]//nav",
    # Generic fallbacks (nav before aside — aside often matches right-side TOC)
    "//nav[contains(@class, 'sidebar')]",
    "//aside[contains(@class, 'sidebar')]",
    "//div[contains(@class, 'toc-tree')]",
]


# Tags whose subtrees _walk should NOT descend into.  Any element not in
# this set gets recursed into, catching custom-element components from
# Astro/Starlight, web-components, etc. that a static tag-allowlist would miss.
_WALK_SKIP_TAGS = frozenset(
    {
        "script",
        "style",
        "svg",
        "input",
        "button",
        "form",
        "meta",
        "link",
        "br",
        "hr",
        "img",
    }
)


def extract_navigation(raw_html: str, base_url: str) -> list[dict]:
    """Extract navigation links from a doc-site page sidebar.

    Returns a flat ordered list of ``{title, url, path, depth}`` dicts,
    preserving the sidebar's visual order and nesting depth.  Falls back
    to an empty list when no sidebar container is found.
    """
    try:
        tree = parse_page(raw_html)
    except (etree.LxmlError, ValueError):
        return []

    # Try each selector until we extract enough links from one.
    # A selector might match the wrong container (e.g. right-side TOC)
    # and yield no usable links — keep trying the next one.
    links: list[dict] = []
    seen: set[str] = set()

    def _walk(el, depth: int):
        """Recursively walk sidebar DOM, emitting links with depth info."""
        for child in el:
            tag = _tag_name(child)
            if not tag:
                continue

            # Anchor: emit a navigation entry.
            if tag == "a":
                href = (child.get("href") or "").strip()
                title = child.text_content().strip()
                if not href or not title or href.startswith("#"):
                    _walk(child, depth)
                    continue
                lower = href.lower()
                if lower.startswith(("javascript:", "mailto:", "tel:", "data:")):
                    continue
                absolute = urljoin(base_url, href.split("#")[0])
                parsed = urlparse(absolute)
                if parsed.scheme.lower() not in ("http", "https"):
                    continue
                if absolute in seen:
                    continue
                seen.add(absolute)
                links.append(
                    {
                        "title": title,
                        "url": absolute,
                        "path": parsed.path,
                        "depth": depth,
                    }
                )

            elif tag in ("ul", "ol"):
                _walk(child, depth + 1)
            elif tag not in _WALK_SKIP_TAGS:
                # Descend into any container we don't explicitly skip.
                # This catches custom-element components (Astro/Starlight,
                # web-components) that would be missed by a static tag list.
                _walk(child, depth)

    for xp in _SIDEBAR_XPATHS:
        found = tree.xpath(xp)
        if not found:
            continue
        # Walk the first matched element.
        links.clear()
        seen.clear()
        _walk(found[0], -1)
        if len(links) >= 2:
            break  # got a real sidebar

    if len(links) < 2:
        return []

    # Normalize depths so the shallowest link is at depth 0.
    min_depth = min(lnk["depth"] for lnk in links)
    if min_depth > 0:
        for lnk in links:
            lnk["depth"] -= min_depth

    return links


def extract_links(raw_html: str, base_url: str) -> list[str]:
    """Every address a page leads to, also through its frames, as a browser would open it."""
    try:
        tree = parse_page(raw_html)
    except (etree.LxmlError, ValueError):
        return []
    base = urljoin(base_url, tree.xpath("string(//base/@href)").strip())
    links: dict[str, None] = {}
    for value in tree.xpath("//a/@href | //area/@href | //frame/@src | //iframe/@src"):
        value = re.sub(r"[\t\r\n]", "", value).strip()
        if not value or value.startswith("#"):
            continue
        try:
            address = urldefrag(urljoin(base, value)).url
            if urlparse(address).scheme.lower() in {"http", "https"}:
                links[address] = None
        except ValueError:  # "http://[" and the like
            continue
    return list(links)


def extract_headings(markdown: str) -> list[dict]:
    """Extract ATX-style headings from markdown text.

    Returns a list of ``{level, text, slug}`` dicts.  Code-fence aware:
    ``#`` characters inside fenced blocks are ignored.

    Used for the current-page table of contents.
    """
    headings: list[dict] = []
    in_fence = False

    for line in markdown.split("\n"):
        stripped = line.lstrip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^(#{1,6})\s+(.+)$", line)
        if m:
            level = len(m.group(1))
            text = m.group(2).strip()
            # Remove trailing markdown (links, formatting)
            clean = re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", text)
            clean = re.sub(r"[*`_~]", "", clean).strip()
            slug = re.sub(r"[^a-z0-9\s-]", "", clean.lower())
            slug = re.sub(r"\s+", "-", slug).strip("-")
            headings.append({"level": level, "text": clean, "slug": slug})

    return headings


def _tag_name(el) -> str:
    """Return a lower-case HTML tag, or ``""`` for comments/PI nodes.

    lxml represents comments with a callable sentinel in ``node.tag``.  Treating
    it as a string raises during conversion; callers then fell back to a regex
    text dump that flattened every heading and retained the whole page chrome.
    """
    tag = getattr(el, "tag", "")
    return tag.lower() if isinstance(tag, str) else ""


def extract_page_language_and_alternates(
    raw_html: str,
    base_url: str = "",
) -> tuple[str, dict[str, str]]:
    """Extract page language attribute and alternate hreflang URLs.

    Returns:
        tuple of (language_code, {normalized_hreflang: absolute_url})
    """
    from deeptutor.services.web_source.bilingual import normalize_language

    language = ""
    alternates: dict[str, str] = {}

    if not raw_html:
        return language, alternates

    try:
        tree = parse_page(raw_html)
    except (etree.LxmlError, ValueError):
        return language, alternates

    # 1. Page language from <html lang="..."> or <html xml:lang="...">
    html_lang = tree.get("lang") or tree.get("xml:lang") or ""
    if html_lang:
        language = normalize_language(html_lang)

    # 2. Fall back to <meta http-equiv="content-language" content="..."> or <meta name="language" content="...">
    if not language:
        meta_nodes = tree.xpath("//meta[@http-equiv or @name]")
        for meta in meta_nodes:
            equiv = (meta.get("http-equiv") or meta.get("name") or "").strip().lower()
            if equiv in ("content-language", "language"):
                content = (meta.get("content") or "").strip()
                if content:
                    language = normalize_language(content)
                    break

    # 3. Alternate links: <link rel="alternate" hreflang="..." href="...">
    link_nodes = tree.xpath("//link[contains(@rel, 'alternate') and @hreflang and @href]")
    for link in link_nodes:
        hreflang = (link.get("hreflang") or "").strip()
        href = (link.get("href") or "").strip()
        if not hreflang or not href or hreflang.lower() in ("x-default", "default"):
            continue
        norm_lang = normalize_language(hreflang)
        if not norm_lang:
            continue
        href, _ = urldefrag(href)
        if base_url:
            resolved = urljoin(base_url, href)
        else:
            resolved = href
        alternates[norm_lang] = resolved

    return language, alternates


# The name under which the original project and its other files know it.
extract_article_markdown = page_markdown
