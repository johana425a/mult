"""Deterministic objective -> teaching excerpts selection.

Given the corpus manifest, pick a small set of chunks that cover the current
objective. The model never searches the textbook itself; it receives this
brief and either uses it or marks its own knowledge as model-supplemented.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import re
from typing import Iterable

from deeptutor.learning.corpus_index import Chunk, CorpusManifest

STOP_TERMS = {
    "的",
    "与",
    "及",
    "和",
    "或",
    "在",
    "对",
    "中",
    "其",
    "以",
    "为",
    "是",
    "一个",
    "一种",
}


@dataclass(frozen=True)
class LessonExcerpt:
    source_id: str
    path: str
    chapter: str
    heading_path: tuple[str, ...]
    start_line: int
    end_line: int
    text: str
    score: float


@dataclass(frozen=True)
class LessonBrief:
    objective_id: str
    objective_name: str
    coverage: str
    excerpts: tuple[LessonExcerpt, ...]
    missing: tuple[str, ...]
    brief_hash: str

    def to_dict(self) -> dict:
        return {
            "objective_id": self.objective_id,
            "objective_name": self.objective_name,
            "coverage": self.coverage,
            "excerpts": [asdict(item) for item in self.excerpts],
            "missing": list(self.missing),
            "brief_hash": self.brief_hash,
        }


def _terms(text: str) -> list[str]:
    parts = re.split(
        r"[，。；、：:（）()\s/“”\"'‘’]+|与|及|和",
        str(text or ""),
    )
    terms: list[str] = []
    for part in parts:
        part = part.strip()
        if len(part) < 2 or part in STOP_TERMS:
            continue
        terms.append(part)
        if len(part) > 4:
            # Keep long CJK names searchable by their head noun too.
            for index in range(0, len(part) - 1, 2):
                piece = part[index : index + 2]
                if piece not in STOP_TERMS:
                    terms.append(piece)
    return list(dict.fromkeys(terms))


def _score(chunk: Chunk, terms: list[str], objective_name: str) -> float:
    text = chunk.text
    heading = " ".join(chunk.heading_path)
    score = 0.0
    for term in terms:
        score += min(text.count(term), 3) * 2.0
        score += min(heading.count(term), 2) * 4.0
    if objective_name and objective_name in heading:
        score += 12.0
    if objective_name and objective_name in text:
        score += 8.0
    return score / (1.0 + len(text) / 800.0)


def _neighbors(chunks: list[Chunk], selected: Chunk) -> Iterable[Chunk]:
    for candidate in chunks:
        if candidate.chapter_id != selected.chapter_id:
            continue
        if abs(candidate.order - selected.order) == 1:
            yield candidate


def build_lesson_brief(
    manifest: CorpusManifest,
    *,
    objective_id: str,
    objective_name: str,
    keywords: list[str] | None = None,
    max_excerpts: int = 5,
    max_chars: int = 3000,
) -> LessonBrief:
    """Select 3-5 chunks (up to ``max_excerpts``) for one objective."""
    terms = (
        list(dict.fromkeys(keywords))
        if keywords
        else _terms(objective_name)
    )
    scored = [
        (chunk, _score(chunk, terms, objective_name))
        for chunk in manifest.chunks
    ]
    scored.sort(key=lambda item: (-item[1], item[0].source_id, item[0].start_line))

    selected: list[Chunk] = []
    seen: set[str] = set()
    used_chars = 0

    def add(chunk: Chunk) -> bool:
        nonlocal used_chars
        if chunk.chunk_id in seen or len(selected) >= max_excerpts:
            return False
        if used_chars + len(chunk.text) > max_chars and selected:
            return False
        selected.append(chunk)
        seen.add(chunk.chunk_id)
        used_chars += len(chunk.text)
        return True

    for chunk, score in scored:
        if score <= 0:
            break
        if add(chunk):
            # One neighbor on each side keeps a definition from being cut off.
            for neighbor in _neighbors(manifest.chunks, chunk):
                add(neighbor)
        if len(selected) >= max_excerpts:
            break

    if not selected:
        return LessonBrief(
            objective_id=objective_id,
            objective_name=objective_name,
            coverage="none",
            excerpts=(),
            missing=tuple(terms),
            brief_hash=hashlib.sha256(objective_id.encode()).hexdigest()[:16],
        )

    excerpt_text = "\n".join(chunk.text for chunk in selected)
    coverage_terms = list(dict.fromkeys(keywords or terms))
    missing = tuple(term for term in coverage_terms if term not in excerpt_text)
    hit_ratio = 1.0 - (len(missing) / max(1, len(coverage_terms)))
    if hit_ratio >= 0.8:
        coverage = "full"
    elif hit_ratio > 0 or selected:
        coverage = "partial"
    else:
        coverage = "none"

    chapters = {chunk.chapter_id: chunk for chunk in manifest.chunks}
    documents = {doc.source_id: doc.path for doc in manifest.documents}
    excerpts = tuple(
        LessonExcerpt(
            source_id=chunk.source_id,
            path=documents.get(chunk.source_id, ""),
            chapter=chapters.get(chunk.chapter_id, chunk).heading_path[-1]
            if chunk.heading_path
            else "",
            heading_path=chunk.heading_path,
            start_line=chunk.start_line,
            end_line=chunk.end_line,
            text=chunk.text,
            score=round(_score(chunk, terms, objective_name), 3),
        )
        for chunk in selected
    )
    seed = "|".join([objective_id, *[chunk.chunk_id for chunk in selected]])
    return LessonBrief(
        objective_id=objective_id,
        objective_name=objective_name,
        coverage=coverage,
        excerpts=excerpts,
        missing=missing,
        brief_hash=hashlib.sha256(seed.encode()).hexdigest()[:16],
    )


def render_lesson_brief(brief: LessonBrief) -> str:
    """Render the brief for the tutor prompt; this is the only material it sees."""
    lines = [
        "[Lesson brief — the program selected this material for the current objective]",
        f"objective: {brief.objective_name or brief.objective_id}",
        f"coverage: {brief.coverage}",
    ]
    if brief.missing:
        lines.append("not found in these excerpts: " + "、".join(brief.missing))
    for index, excerpt in enumerate(brief.excerpts, start=1):
        where = f"{excerpt.path}:{excerpt.start_line}-{excerpt.end_line}"
        if excerpt.chapter:
            where += f" · {excerpt.chapter}"
        lines.append(f"\n[excerpt {index}] {where}\n{excerpt.text}")
    lines.append(
        "\nUse only these excerpts as textbook evidence. "
        "If a point is not covered, say it is model-supplemented; "
        "never invent citations, line numbers, or page numbers."
    )
    return "\n".join(lines)
