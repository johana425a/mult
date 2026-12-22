"""How a mastery question is put in front of the learner.

A mastery question is not a clarifying question. It is a graded artefact: it
has an objective it is testing, a stable id the gate is keyed on, an expected
answer held server-side, a difficulty, and a place in a run of attempts on the
same objective. ``ask_user`` — the generic "I am blocked, decide this for me"
card — carries none of that, so posing a mastery question through it meant
translating the question into a shape that could not hold it, and asking the
model to keep the two in sync by hand.

The tutor now poses the question in one call and this module owns the shape it
travels in, which is the point: the card the learner sees is derived from the
persisted question rather than re-stated alongside it, so the two cannot drift.

That shape is this course's own, on its own event key
(:data:`QUESTION_CARD_KEY`). It used to *also* satisfy the ``ask_user``
structural contract, because the pause/resume machinery and the answer
substitution were written against it — but a posed question no longer pauses
its turn (the answer arrives as the next message, on ``mastery_answer``), so
nothing on the answer path reads that contract any more. What was left was a
card riding a channel meant for something else, marked with a ``kind`` every
reader had to branch on — and the one reader that forgot to branch left every
composer convinced the learner owed a same-turn reply. Cards posed before this
change still carry the old shape, so the surfaces that read them keep a path
for it.
"""

from __future__ import annotations

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from deeptutor.learning.models import LearningProgress, PendingQuestion
from deeptutor.learning.pending import public_pending_question

_TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".text"}
_DOC_SUFFIXES = {".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".epub", ".html", ".htm"}
_SKIP_PARTS = {".git", "node_modules", ".deeptutor", "outputs", "logs", "cache", ".next", "__pycache__"}
_SOURCE_CACHE: dict[tuple[str, int, int], list[dict[str, Any]]] = {}

_GLOBAL_OCR_CONFUSIONS = {
    "鞣能同多糖": "糖胺聚糖",
    "糖胺同多糖": "糖胺聚糖",
    "糖鞍聚糖": "糖胺聚糖",
}


def _edit_distance_one(a: str, b: str) -> bool:
    if a == b:
        return False
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    short, long = (a, b) if len(a) < len(b) else (b, a)
    i = j = 0
    skipped = False
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
        elif skipped:
            return False
        else:
            skipped = True
            j += 1
    return True


def glossary_warnings(workspace_root: str | Path, texts: list[str]) -> tuple[list[dict[str, str]], str]:
    """Return suspected OCR terms for the learner to confirm."""
    root = Path(workspace_root)
    scope = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:16]
    terms: list[dict[str, Any]] = []
    paths = [root / ".deeptutor" / "glossary.json"]
    try:
        from deeptutor.services.path_service import get_path_service
        paths.append(get_path_service().user_data_dir / "glossary" / f"{scope}.json")
    except Exception:
        pass
    for path in paths:
        try:
            if path.is_file():
                value = json.loads(path.read_text("utf-8"))
                terms.extend(value.get("terms") or [] if isinstance(value, dict) else [])
        except (OSError, ValueError, TypeError):
            continue
    warnings: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in texts:
        text = str(raw or "")
        for wrong, right in _GLOBAL_OCR_CONFUSIONS.items():
            if wrong in text and wrong not in seen:
                seen.add(wrong)
                warnings.append({"term": wrong, "canonical": right, "reason": "known OCR confusion"})
        for entry in terms:
            if not isinstance(entry, dict):
                continue
            canonical = str(entry.get("canonical") or "").strip()
            if not canonical:
                continue
            variants = [str(v) for v in (entry.get("variants") or []) if str(v).strip()]
            ignored = {str(v) for v in (entry.get("ignored") or [])}
            for variant in variants:
                if variant in text and variant not in seen and variant not in ignored:
                    seen.add(variant)
                    warnings.append({"term": variant, "canonical": canonical, "reason": "accepted variant"})
            if canonical in text or len(canonical) < 3:
                continue
            for needle in {part for part in re.findall(r"[\u4e00-\u9fff]{3,}", text) if part != canonical}:
                if needle in seen or needle in ignored:
                    continue
                if _edit_distance_one(needle, canonical):
                    seen.add(needle)
                    warnings.append({"term": needle, "canonical": canonical, "reason": "near canonical term"})
    return warnings, scope


def _source_terms(query: str) -> list[str]:
    raw = re.findall(r"[A-Za-z0-9_+./-]{2,}|[\u4e00-\u9fff]{2,}", str(query or ""))
    terms: list[str] = []
    for item in raw:
        item = item.strip().lower()
        if not item:
            continue
        terms.append(item)
        if len(item) > 6 and re.fullmatch(r"[\u4e00-\u9fff]+", item):
            terms.extend(item[i:j] for i in range(0, len(item) - 1) for j in (i + 2, i + 3) if j <= len(item))
    return list(dict.fromkeys(terms))[:80]


def _source_rows(path: Path) -> list[dict[str, Any]]:
    try:
        stat = path.stat()
    except OSError:
        return []
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key in _SOURCE_CACHE:
        return _SOURCE_CACHE[key]
    rows: list[dict[str, Any]] = []
    try:
        if path.suffix.lower() in _TEXT_SUFFIXES:
            text = path.read_text("utf-8", errors="replace")
            lines = text.splitlines()
            start = 0
            for index, line in enumerate(lines):
                if re.match(r"^\s{0,3}(#{1,4}\s|第[一二三四五六七八九十百0-9]+[章节])", line) and index > start or sum(len(v) + 1 for v in lines[start:index + 1]) >= 1600:
                    rows.append({"source": path.name, "locator": f"行 {start + 1}–{index + 1}", "text": "\n".join(lines[start:index + 1])})
                    start = index + 1
            if start < len(lines):
                rows.append({"source": path.name, "locator": f"行 {start + 1}–{len(lines)}", "text": "\n".join(lines[start:])})
        elif path.suffix.lower() in _DOC_SUFFIXES:
            from integration.shared_document_extraction import extract_document
            result = extract_document(path, include_assets=False)
            for unit in result.get("units") or []:
                if not isinstance(unit, dict) or not str(unit.get("text") or "").strip():
                    continue
                loc = unit.get("locator") or {}
                if "page" in loc:
                    label = f"第 {loc['page']} 页"
                elif "slide" in loc:
                    label = f"幻灯片 {loc['slide']}"
                elif "sheet" in loc:
                    label = f"工作表 {loc['sheet']}"
                else:
                    label = "、".join(f"{k}={v}" for k, v in loc.items()) or "文档片段"
                rows.append({"source": path.name, "locator": label, "text": str(unit["text"])})
    except Exception:
        rows = []
    _SOURCE_CACHE[key] = rows
    return rows


def teaching_sources(workspace_root: str | Path, teaching_text: str, *, max_chars: int = 10000, max_chunks: int = 8) -> tuple[list[dict[str, str]], str]:
    """Return sources that actually overlap the lesson, plus its footer."""
    text = str(teaching_text or "").strip()
    terms = _source_terms(text)
    if not text or not terms:
        return [], ""
    root = Path(workspace_root)
    candidates: list[dict[str, Any]] = []
    for path in root.rglob("*"):
        if not path.is_file() or any(part in _SKIP_PARTS for part in path.parts):
            continue
        if path.suffix.lower() not in _TEXT_SUFFIXES | _DOC_SUFFIXES:
            continue
        for index, row in enumerate(_source_rows(path)):
            haystack = (row["source"] + "\n" + row["text"]).lower()
            hit_terms = {term for term in terms if term in haystack}
            title = (row["text"].splitlines() or [""])[0].lower()
            structural_hit = any(term in path.name.lower() or term in title for term in terms)
            if len(hit_terms) < 3 or (not structural_hit and len(hit_terms) < 4):
                continue
            score = sum(min(8, haystack.count(term)) * max(1, len(term)) for term in hit_terms)
            if score > 0:
                candidates.append({**row, "score": score, "coverage": len(hit_terms), "index": index})
    # Prefer the chunk that covers more distinct query terms; a long generic
    # section that repeats one word must not outrank the exact recipe section.
    candidates.sort(key=lambda item: (item["coverage"], item["score"]), reverse=True)
    selected: list[dict[str, str]] = []
    used: set[tuple[str, int]] = set()
    chars = 0
    for item in candidates:
        key = (item["source"], item["index"])
        if key in used or len(selected) >= max_chunks or chars >= max_chars:
            continue
        used.add(key)
        selected.append({"path": item["source"], "locator": str(item["locator"])})
        chars += len(item["text"])
    if not selected:
        return [], f"---\n教材依据：未找到与本节内容匹配的原文；以上为通用知识讲解。"
    lines = ["---", "教材依据："]
    for ref in selected:
        lines.append(f"- {ref['path']} · {ref['locator']}")
    lines.append("（以上为检索命中；未列出的行号或教材外程序属于模型补充，需另行核对。）")
    lines.append("（教材为本地 OCR/文档文本，明显错字已按学科知识纠正。）")
    return selected, "\n".join(lines)

#: Tool-metadata key the posed card travels under. Also the discriminator on
#: the older ``ask_user``-shaped payload, for cards posed before the card got
#: its own channel.
QUESTION_CARD_KEY = "mastery_question"

#: Metadata key the graded result travels under, so the card that asked the
#: question can show the verdict instead of leaving it to prose scrollback.
GRADE_META_KEY = "mastery_grade"


def attempt_number(progress: LearningProgress, knowledge_point_id: str) -> int:
    """Which attempt on this objective the next answer will be (1-based).

    Counted from the durable attempt log rather than tracked separately: a
    question posed twice because a turn was interrupted must not inflate it.
    """
    kp_id = str(knowledge_point_id or "")
    if not kp_id:
        return 1
    return sum(1 for attempt in progress.quiz_attempts if attempt.knowledge_point_id == kp_id) + 1


def build_question_card(
    pending: PendingQuestion,
    *,
    objective_name: str = "",
    attempt: int = 1,
    lead_in: str = "",
    teaching_text: str = "",
    source_footer: str = "",
    glossary_warnings: list[dict[str, str]] | None = None,
    glossary_scope: str = "",
) -> dict[str, Any]:
    """The pause payload for one posed mastery question.

    Never carries ``expected_answer`` or ``explanation``: both are withheld
    until the answer is committed, and this payload is rendered to the learner.
    """
    public = public_pending_question(pending)
    from deeptutor.learning.visual_practice import public_visual

    payload = {
        "question_id": public.question_id,
        "prompt": public.prompt,
        "question_type": public.question_type,
        "objective": {
            "id": pending.knowledge_point_id,
            "name": str(objective_name or ""),
        },
        "difficulty": str(pending.difficulty or ""),
        "attempt": max(1, int(attempt)),
        "lead_in": str(lead_in or ""),
        "lead_in_version": 1,
        "teaching_text": str(teaching_text or ""),
        "teaching_after": bool(teaching_text and pending.teaching_after),
        "source_footer": str(source_footer or ""),
        "glossary_warnings": list(glossary_warnings or []),
        "glossary_scope": str(glossary_scope or ""),
        "options": [{"label": option.label, "body": option.body} for option in public.options],
        # Every mastery question takes a typed answer: a learner who can only
        # tap a letter cannot say "I don't know" or show their work.
        "allow_free_text": True,
    }
    if pending.visual_context:
        payload["visual"] = public_visual(pending.visual_context)
    return payload


def build_grade_result(
    *,
    question_id: str,
    is_correct: bool,
    learner_answer: str,
    correct_label: str,
    choice_options: dict[str, str],
    explanation: str,
    result: str = "",
    independent: bool | None = None,
) -> dict[str, Any]:
    """What the answered card shows once the gate has ruled on it.

    Safe to send now and only now: the expected answer and the explanation are
    the answer key, withheld while the question is open and released the moment
    it is graded — which is exactly when they are worth reading.
    """
    label = str(correct_label or "").strip()
    payload = {
        "question_id": str(question_id or ""),
        "is_correct": bool(is_correct),
        "learner_answer": str(learner_answer or ""),
        "correct_label": label,
        "correct_body": str(choice_options.get(label) or "") if label else "",
        "explanation": str(explanation or ""),
    }
    if result:
        payload["result"] = result
    if independent is not None:
        payload["independent"] = independent
    return payload


__all__ = [
    "GRADE_META_KEY",
    "QUESTION_CARD_KEY",
    "attempt_number",
    "build_grade_result",
    "build_question_card",
]
