"""Audit mode — line-level edits checked against raw evidence.

Algorithm
---------
1. Render the target md as a line-numbered, footnote-stripped view
   (:func:`line_doc.render_view`).
2. Chunk the rendered view into ≤ budget pieces; each chunk is a
   contiguous slice of lines whose bullet entries get **annotated with
   their full source content** (no truncation).
3. Per chunk: LLM call → parse edits → apply to the document as it is then.
   All chunks are cut from one view, so every line number means the entry that
   stood there in that view, whatever an earlier chunk has added or removed.
4. Atomic flush after every chunk.

The chunker is deliberately char-based (same as update) so chunk size
behaves predictably alongside the annotation block (which can be much
larger than the bare md). The annotated block fed to the LLM is what
gets counted against the budget.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from deeptutor.services.memory import paths
from deeptutor.services.memory import snapshot as snap
from deeptutor.services.memory.consolidator.chunker import (
    ChunkSpan,
    chunk_with_boundary,
)
from deeptutor.services.memory.consolidator.line_doc import (
    LineView,
    apply_edits,
    parse_edits_payload,
    render_view,
)
from deeptutor.services.memory.consolidator.modes._runtime import (
    OnEvent,
    ask_for_items,
    change_doc,
    emit,
    load_doc,
    load_prompt,
    slot_focus,
    surface_focus,
    today_iso,
)
from deeptutor.services.memory.consolidator.references import (
    annotate_l2_line_with_evidence,
    annotate_l3_line_with_evidence,
)
from deeptutor.services.memory.document import Document, Entry, parse, serialize
from deeptutor.services.memory.settings import load_memory_settings

def begin_audit(layer: str, key: str, budget: int | None) -> dict[str, Any]:
    """What all parts of one audit share, so that it can go on after a restart."""
    if layer == "L3" and key == "preferences":
        raise ValueError("preferences.md is not audited automatically")
    settings = load_memory_settings()
    if budget is None:
        budget = settings.audit.l2_budget if layer == "L2" else settings.audit.l3_budget
    doc = load_doc(layer, key)
    if not doc.all_entries():
        return {"document": None, "budget": budget, "parts": 0, "left": 0}
    document = serialize(doc)
    # Points with long sources can need more parts than the learner allows.
    needed = len(_cut(layer, key, document, budget)[0])
    parts = min(needed, max(1, budget))
    return {
        "document": document,
        "budget": budget,
        "parts": parts,
        "left": needed - parts,
    }


async def audit_part(
    layer: str,
    key: str,
    index: int,
    begun: dict[str, Any],
    *,
    language: str,
    user_label: str = "anonymous",
    on_event: OnEvent | None = None,
) -> dict[str, int]:
    """Check one part against its sources and correct the document."""
    chunks, view = _cut(layer, key, begun["document"], begun["budget"])
    if index >= len(chunks):
        return {"applied": 0, "rejected": 0}  # Sources were deleted since this began.
    chunk, turn = chunks[index], index + 1
    total = min(len(chunks), begun["parts"])
    await emit(on_event, {"stage": "progress", "mode": "audit", "turn": turn, "total": total})
    prompt = load_prompt("audit_l2" if layer == "L2" else "audit_l3", language)
    focus, _sections = (surface_focus if layer == "L2" else slot_focus)(language, key)
    name = "surface" if layer == "L2" else "slot"
    raw = await ask_for_items(
        "edits",
        system_prompt=prompt["system"].format(
            user_label=user_label, focus=focus, today=today_iso(), **{name: key}
        ),
        user_prompt=prompt["user"].format(chunk=chunk.text, **{name: key}),
        on_event=on_event,
        turn=turn,
        chunk_index=index,
        label="audit",
    )
    edits = parse_edits_payload(raw or "", layer=layer)
    if not edits:
        await emit(on_event, {"stage": "facts_extracted", "turn": turn, "edits": 0})
        return {"applied": 0, "rejected": 0}

    def correct(doc: Document):
        doc, report = apply_edits(doc, edits, seen=view)
        return doc, bool(report.applied), report

    report = await change_doc(
        layer, key, correct, on_event=on_event, turn=turn, label="audit", action="apply_edits"
    )
    for stage, results in (("op_applied", report.applied), ("op_rejected", report.rejected)):
        for res in results:
            await emit(
                on_event, {"stage": stage, "turn": turn, "op": res.op.op, "detail": res.detail}
            )
    return {"applied": len(report.applied), "rejected": len(report.rejected)}


def _cut(layer: str, key: str, document: str, budget: int) -> tuple[list[ChunkSpan], LineView]:
    settings, view = load_memory_settings().chunking, render_view(parse(document))
    if layer == "L2":
        entities = {entity.id: entity for entity in snap.read_snapshot(key)}  # type: ignore[arg-type]
        text = _annotated(
            view,
            lambda number, entry: annotate_l2_line_with_evidence(
                number, entry, surface=key, entity_lookup=entities
            ),
        )
    else:
        entries = _build_l2_entry_lookup()
        text = _annotated(
            view,
            lambda number, entry: annotate_l3_line_with_evidence(
                number, entry, l2_entry_lookup=entries
            ),
        )
    chunks = chunk_with_boundary(
        text,
        budget=budget,
        overlap_ratio=settings.overlap_ratio,
        min_chunk_chars=settings.min_chunk_chars,
        max_chunk_chars=settings.max_chunk_chars,
        boundary=settings.boundary,
    )
    return chunks, view


def _annotated(view: LineView, evidence: Callable[[int, Entry], str]) -> str:
    """The numbered lines, then every entry with its full sources."""
    blocks = [
        evidence(line.number, view.entry_by_id[line.entry_id])
        for line in view.lines
        if line.kind == "bullet" and line.entry_id
    ]
    return "\n\n".join([_render_line_index(view), *blocks])


def _render_line_index(view: LineView) -> str:
    width = max(2, len(str(len(view.lines))))
    head = "# Line-numbered view (LLM-facing):\n"
    body = "\n".join(f"{line.number:>{width}}: {line.text}" for line in view.lines)
    return head + body


def _build_l2_entry_lookup() -> dict[str, Entry]:
    out: dict[str, Entry] = {}
    for surface in paths.SURFACES:
        path = paths.l2_file(surface)
        if not path.exists():
            continue
        try:
            doc = parse(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for entry in doc.all_entries():
            out[entry.id] = entry
    return out


__all__ = ["audit_part", "begin_audit"]
