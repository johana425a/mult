"""Deterministic workspace source retrieval for mastery teaching turns.

The model must not decide whether to read the learner's textbook.  This module
builds a bounded, located source context before the tutor's first token, and the
adapter appends the same references once at the end of the visible answer.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

_TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".text"}
_DOC_SUFFIXES = {".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".epub", ".html", ".htm"}
_SKIP_DIRS = {".git", "node_modules", ".deeptutor", "outputs", "logs", "cache", ".next", "__pycache__"}
_CHUNK_CHARS = 1600
_OVERLAP = 200
_cache: dict[tuple[str, int, int], list[dict[str, Any]]] = {}


def _terms(query: str) -> list[str]:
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


def _split_text(text: str, source: str, locator: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    lines = text.splitlines()
    start = 0
    for index, line in enumerate(lines):
        heading = bool(re.match(r"^\s{0,3}(#{1,4}\s|第[一二三四五六七八九十百0-9]+[章节]|第[一二三四五六七八九十百0-9]+部分)", line))
        length = sum(len(item) + 1 for item in lines[start:index + 1])
        if heading and index > start or length >= _CHUNK_CHARS:
            chunk = "\n".join(lines[start:index + 1]).strip()
            if chunk:
                rows.append({"source": source, "locator": f"行 {start + 1}–{index + 1}", "text": chunk})
            start = index + 1
    tail = "\n".join(lines[start:]).strip()
    if tail:
        rows.append({"source": source, "locator": f"行 {start + 1}–{len(lines)}", "text": tail})
    return rows


def _read_text_file(path: Path) -> list[dict[str, Any]]:
    return _split_text(path.read_text("utf-8", errors="replace"), path.name, "")


def _read_document(path: Path) -> list[dict[str, Any]]:
    try:
        from integration.shared_document_extraction import extract_document
        result = extract_document(path, include_assets=False)
    except Exception:
        return []
    rows: list[dict[str, Any]] = []
    for unit in result.get("units") or []:
        if not isinstance(unit, dict):
            continue
        text = str(unit.get("text") or "").strip()
        if not text:
            continue
        locator = unit.get("locator") or {}
        if "page" in locator:
            label = f"第 {locator['page']} 页"
        elif "slide" in locator:
            label = f"幻灯片 {locator['slide']}"
        elif "sheet" in locator:
            label = f"工作表 {locator['sheet']}"
        else:
            label = "、".join(f"{k}={v}" for k, v in locator.items()) or "文档片段"
        rows.append({"source": path.name, "locator": label, "text": text})
    return rows


def _file_chunks(path: Path) -> list[dict[str, Any]]:
    try:
        stat = path.stat()
    except OSError:
        return []
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    suffix = path.suffix.lower()
    if suffix in _TEXT_SUFFIXES:
        rows = _read_text_file(path)
    elif suffix in _DOC_SUFFIXES:
        rows = _read_document(path)
    else:
        rows = []
    _cache[key] = rows
    return rows


def _score(row: dict[str, Any], terms: list[str]) -> int:
    text = (row.get("source", "") + "\n" + row.get("text", "")).lower()
    score = 0
    for term in terms:
        score += min(8, text.count(term)) * max(1, len(term))
    return score


def retrieve(workspace_root: str | Path, query: str, *, max_chars: int = 10000, max_chunks: int = 8) -> tuple[str, list[dict[str, str]], bool]:
    root = Path(workspace_root)
    terms = _terms(query)
    candidates: list[dict[str, Any]] = []
    for path in root.rglob("*"):
        if not path.is_file() or any(part in _SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in _TEXT_SUFFIXES | _DOC_SUFFIXES:
            continue
        chunks = _file_chunks(path)
        for index, row in enumerate(chunks):
            score = _score(row, terms)
            if score > 0:
                candidates.append({**row, "score": score, "index": index, "path": path})
    if not candidates:
        block = (
            "[Workspace Source]\n"
            f"未找到与「{query}」匹配的教材原文。以下回答为通用知识讲解。\n"
        )
        return block, [], False
    candidates.sort(key=lambda item: item["score"], reverse=True)
    selected: list[dict[str, Any]] = []
    used: set[tuple[str, int]] = set()
    chars = 0
    for item in candidates:
        if len(selected) >= max_chunks or chars >= max_chars:
            break
        key = (str(item["path"]), item["index"])
        if key in used:
            continue
        used.add(key)
        selected.append(item)
        chars += len(item["text"])
    lines = ["[Workspace Source]", f"为当前知识点检索到以下教材片段（目标：{query}）："]
    refs: list[dict[str, str]] = []
    for item in selected:
        excerpt = item["text"][:2000]
        ref = {"path": item["path"].name, "locator": str(item["locator"]), "text": excerpt}
        refs.append(ref)
        lines.append(f"\n---\n文件：{ref['path']} · {ref['locator']}\n{excerpt}")
    lines.append(
        "\n[OCR note] 这些片段来自本地教材/OCR。明显错字按学科知识纠正；"
        "关键数字、公式或术语无法确认时，明确告诉学习者原文疑似 OCR 错误。"
    )
    return "\n".join(lines), refs, True


def footer(refs: list[dict[str, str]], found: bool, query: str) -> str:
    if not found:
        return f"---\n教材依据：未找到与「{query}」匹配的原文；以上为通用知识讲解。"
    lines = ["---", "教材依据："]
    for ref in refs:
        lines.append(f"- {ref['path']} · {ref['locator']}")
    lines.append("（教材为本地 OCR 文本，明显错字已按学科知识纠正。）")
    return "\n".join(lines)
