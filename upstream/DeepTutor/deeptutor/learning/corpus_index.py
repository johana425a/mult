"""Deterministic corpus index for mastery teaching material.

The learner may keep a textbook as one file or as one file per chapter. This
module treats every file as a source document and builds a stable
document -> chapter -> chunk tree. It never asks a model to decide what the
corpus contains.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
from functools import lru_cache
from pathlib import Path
import re
from typing import Any, Iterable

TEXT_SUFFIXES = {".md", ".markdown", ".txt"}
SKIP_DIRS = {".deeptutor", ".git", "outputs", "node_modules", "__pycache__"}
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
CJK_CHAPTER_RE = re.compile(
    r"^\s*(第[一二三四五六七八九十百千0-9]+[章节篇部]|附录[A-Za-z0-9一二三四五六七八九十]*)\b"
)
CHUNK_TARGET_CHARS = 700
CHUNK_MAX_CHARS = 1200
DATA_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(data:[^)]+\)", re.I)
HTML_IMG_RE = re.compile(r"<img\b[^>]*>", re.I)


def _clean_text(text: str) -> str:
    """Drop embedded base64 images; they are bytes, not teachable prose."""
    cleaned = DATA_IMAGE_RE.sub("", text)
    cleaned = HTML_IMG_RE.sub("", cleaned)
    return re.sub(r"\n{3,}", "\n\n", cleaned)


@dataclass(frozen=True)
class SourceDocument:
    source_id: str
    path: str
    title: str
    order: int
    sha256: str
    char_len: int


@dataclass(frozen=True)
class Chapter:
    chapter_id: str
    source_id: str
    title: str
    heading_path: tuple[str, ...]
    order: int
    start_line: int
    end_line: int


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    chapter_id: str
    source_id: str
    heading_path: tuple[str, ...]
    order: int
    start_line: int
    end_line: int
    text: str


@dataclass
class CorpusManifest:
    corpus_id: str
    root: str
    documents: list[SourceDocument] = field(default_factory=list)
    chapters: list[Chapter] = field(default_factory=list)
    chunks: list[Chunk] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "corpus_id": self.corpus_id,
            "root": self.root,
            "documents": [asdict(item) for item in self.documents],
            "chapters": [asdict(item) for item in self.chapters],
            "chunks": [asdict(item) for item in self.chunks],
        }


def _stable_id(prefix: str, value: str, length: int = 10) -> str:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:length]
    return f"{prefix}_{digest}"


def _iter_text_files(root: Path) -> Iterable[Path]:
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts[:-1]):
            continue
        yield path


def _natural_key(path: Path) -> tuple[Any, ...]:
    parts = re.split(r"(\d+)", str(path))
    return tuple(int(part) if part.isdigit() else part.lower() for part in parts)


def _heading(line: str) -> tuple[int, str] | None:
    match = HEADING_RE.match(line)
    if match:
        return len(match.group(1)), match.group(2).strip()
    if CJK_CHAPTER_RE.match(line):
        return 1, line.strip()
    return None


def _split_chapter_lines(lines: list[str]) -> list[tuple[str, tuple[str, ...], int, int]]:
    """Return (title, heading_path, start_line, end_line), 1-based inclusive."""
    starts: list[tuple[int, int, str, tuple[str, ...]]] = []
    stack: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        found = _heading(line)
        if found is None:
            continue
        level, title = found
        stack = [(lvl, text) for lvl, text in stack if lvl < level]
        stack.append((level, title))
        starts.append((index, level, title, tuple(text for _, text in stack)))
    if not starts:
        return [("", (), 1, max(1, len(lines)))]

    chapters: list[tuple[str, tuple[str, ...], int, int]] = []
    if starts[0][0] > 0:
        first = starts[0][0]
        chapters.append(("", (), 1, first))
    for position, (start, _level, title, path) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
        chapters.append((title, path, start + 1, max(start + 1, end)))
    return chapters


def _chunk_text(text: str) -> list[str]:
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]
    expanded: list[str] = []
    for block in blocks:
        if len(block) <= CHUNK_MAX_CHARS:
            expanded.append(block)
            continue
        for start in range(0, len(block), CHUNK_MAX_CHARS):
            expanded.append(block[start : start + CHUNK_MAX_CHARS])
    blocks = expanded
    if not blocks:
        return []
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for block in blocks:
        if current and size + len(block) + 2 > CHUNK_TARGET_CHARS:
            chunks.append("\n\n".join(current))
            current = [block]
            size = len(block)
            continue
        current.append(block)
        size += len(block) + 2
        if size >= CHUNK_MAX_CHARS:
            chunks.append("\n\n".join(current))
            current = []
            size = 0
    if current:
        chunks.append("\n\n".join(current))
    return chunks


def _fingerprint(root_path: Path) -> tuple[tuple[str, int, int], ...]:
    return tuple(
        (path.relative_to(root_path).as_posix(), path.stat().st_mtime_ns, path.stat().st_size)
        for path in sorted(_iter_text_files(root_path), key=_natural_key)
    )


@lru_cache(maxsize=8)
def _build_cached(root: str, fingerprint: tuple[tuple[str, int, int], ...]) -> CorpusManifest:
    return _build_corpus_manifest(Path(root))


def build_corpus_manifest(root: str | Path) -> CorpusManifest:
    """Return a cached manifest; any source edit changes the fingerprint."""
    root_path = Path(root).resolve()
    return _build_cached(str(root_path), _fingerprint(root_path))


def _build_corpus_manifest(root_path: Path) -> CorpusManifest:
    """Scan ``root`` and build a stable document/chapter/chunk manifest."""
    files = sorted(_iter_text_files(root_path), key=_natural_key)
    documents: list[SourceDocument] = []
    chapters: list[Chapter] = []
    chunks: list[Chunk] = []

    for order, path in enumerate(files, start=1):
        rel = path.relative_to(root_path).as_posix()
        text = _clean_text(
            path.read_text(encoding="utf-8", errors="replace")
        )
        lines = text.splitlines()
        source_id = _stable_id("src", rel)
        title = next((line.lstrip("# ").strip() for line in lines if line.strip()), path.stem)
        documents.append(
            SourceDocument(
                source_id=source_id,
                path=rel,
                title=title[:200],
                order=order,
                sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                char_len=len(text),
            )
        )

        for chapter_order, (chapter_title, heading_path, start, end) in enumerate(
            _split_chapter_lines(lines), start=1
        ):
            chapter_id = f"{source_id}_ch{chapter_order:03d}"
            chapter_lines = lines[start - 1 : end]
            chapter_title = chapter_title or documents[-1].title
            chapters.append(
                Chapter(
                    chapter_id=chapter_id,
                    source_id=source_id,
                    title=chapter_title[:200],
                    heading_path=heading_path,
                    order=chapter_order,
                    start_line=start,
                    end_line=end,
                )
            )
            cursor = start
            for chunk_order, chunk_text in enumerate(
                _chunk_text("\n".join(chapter_lines)), start=1
            ):
                line_count = max(1, chunk_text.count("\n") + 1)
                chunk_start = cursor
                chunk_end = min(end, cursor + line_count - 1)
                chunks.append(
                    Chunk(
                        chunk_id=f"{chapter_id}_c{chunk_order:03d}",
                        chapter_id=chapter_id,
                        source_id=source_id,
                        heading_path=heading_path,
                        order=chunk_order,
                        start_line=chunk_start,
                        end_line=chunk_end,
                        text=chunk_text,
                    )
                )
                cursor = chunk_end + 1

    corpus_seed = "|".join(f"{doc.path}:{doc.sha256}" for doc in documents)
    return CorpusManifest(
        corpus_id=_stable_id("corpus", corpus_seed),
        root=str(root_path),
        documents=documents,
        chapters=chapters,
        chunks=chunks,
    )
