"""Dedup mode — iterative line-level merge / delete over the full doc.

Each iteration:
1. Render the full md as a line-numbered view (footnote-stripped).
2. One LLM call returns ``{"edits": [...]}`` (replace + delete only —
   the dedup prompt forbids inserts).
3. Apply in reverse line order.
4. If the LLM returned zero edits, **stop early** (saves tokens).

The configured ``iterations`` is the *upper bound*, not a quota. Which rounds
follow, and when, is said in ``consolidator/tidy_work.py``.
"""

from __future__ import annotations

from typing import Any

from deeptutor.services.memory.consolidator.line_doc import (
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
    today_iso,
)
from deeptutor.services.memory.document import Document

async def dedup_round(
    layer: str,
    key: str,
    number: int,
    rounds: int,
    *,
    language: str,
    user_label: str = "anonymous",
    on_event: OnEvent | None = None,
) -> dict[str, Any]:
    """Look once for repeats. ``over`` says that another look finds nothing more."""
    view = render_view(load_doc(layer, key))
    if not view.entries_in_order:
        return {"applied": 0, "over": True, "no_doc": True}
    await emit(
        on_event,
        {
            "stage": "progress",
            "mode": "dedup",
            "turn": number,
            "total": rounds,
            "lines": len(view.lines),
        },
    )
    prompt = load_prompt("dedup", language)
    raw = await ask_for_items(
        "edits",
        system_prompt=prompt["system"].format(user_label=user_label, today=today_iso()),
        user_prompt=prompt["user"].format(
            doc=_render_with_numbers(view), iteration=number, iterations_total=rounds
        ),
        on_event=on_event,
        turn=number,
        label="dedup",
    )
    edits = parse_edits_payload(raw or "", layer=layer)
    if not edits:
        await emit(on_event, {"stage": "facts_extracted", "turn": number, "edits": 0})
        return {"applied": 0, "over": True, "no_doc": False}

    def join(doc: Document):
        doc, report = apply_edits(doc, edits, seen=view)
        return doc, bool(report.applied), report

    report = await change_doc(
        layer, key, join, on_event=on_event, turn=number, label="dedup", action="apply_edits"
    )
    await emit(
        on_event,
        {
            "stage": "op_applied",
            "turn": number,
            "applied": len(report.applied),
            "rejected": len(report.rejected),
        },
    )
    return {"applied": len(report.applied), "over": False, "no_doc": False}


def _render_with_numbers(view) -> str:
    width = max(2, len(str(len(view.lines))))
    return "\n".join(f"{line.number:>{width}}: {line.text}" for line in view.lines)


__all__ = ["dedup_round"]
