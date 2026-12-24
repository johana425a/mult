"""Update mode — chunk-based incremental fact extraction.

Algorithm
---------
1. Compute "new since last update" by id-set diff against ``*.meta.json``.
2. Concatenate the new inputs by time (oldest first).
3. ``chunk_with_boundary`` cuts the concat into pieces, never truncating
   mid-paragraph (or mid-sentence, per settings). At most ``budget`` of them are
   read; the next run goes on with the rest.
4. For each chunk: LLM call → parse facts → filter by ref pool → append
   to in-memory ``Document``.
5. Atomic flush to disk + update ``*.meta.json`` after every chunk, with only
   the records that were read.

Because of step 5 an update that was broken off is simply begun again: it goes
on with the records that were not read. What follows it (dedup, merge) is said
in ``consolidator/tidy_work.py``.

The append step uses the existing :class:`ops.AddOp` apply path so the
document's invariants (id allocation, validation, footnote rebuild on
serialize) stay centralized.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
import logging

from deeptutor.services.memory import paths
from deeptutor.services.memory import snapshot as snap
from deeptutor.services.memory.consolidator.chunker import (
    ChunkSpan,
    chunk_with_boundary,
)
from deeptutor.services.memory.consolidator.meta import (
    load_l2_meta,
    load_l3_meta,
    save_l2_meta,
    save_l3_meta,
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
from deeptutor.services.memory.consolidator.parse import items_of
from deeptutor.services.memory.consolidator.references import (
    ExtractedFact,
    l2_entries_in_span,
    refs_in_span_l2,
    refs_in_span_l3,
    render_l2_entries_for_concat,
    render_traces_for_concat,
    validate_fact_refs,
)
from deeptutor.services.memory.document import Document, Entry, serialize
from deeptutor.services.memory.ops import AddOp
from deeptutor.services.memory.ops import apply as apply_ops
from deeptutor.services.memory.paths import L3Slot, Surface
from deeptutor.services.memory.settings import load_memory_settings

logger = logging.getLogger(__name__)

Layer = str  # "L2" | "L3"


@dataclass
class UpdateResult:
    layer: Layer
    key: str
    chunks_processed: int
    facts_added: int
    refs_dropped: int
    no_new_input: bool = False


# ── Public entry ────────────────────────────────────────────────────────


async def update_records(
    layer: Layer,
    key: str,
    *,
    language: str = "en",
    user_label: str = "anonymous",
    budget: int | None = None,
    on_event: OnEvent | None = None,
) -> UpdateResult:
    """Read the records that were not read yet, and add what they say."""
    settings = load_memory_settings()
    if layer == "L2":
        read, most = _run_update_l2, settings.update.l2_budget
    elif layer == "L3":
        read, most = _run_update_l3, settings.update.l3_budget
    else:
        raise ValueError(f"unknown layer {layer!r}")
    return await read(
        key,  # type: ignore[arg-type]
        language=language,
        user_label=user_label,
        budget=most if budget is None else budget,
        on_event=on_event,
        settings=settings,
    )


def _within_budget(
    chunks: list[ChunkSpan], budget: int, finishes_one: Callable[[ChunkSpan], bool]
) -> tuple[list[ChunkSpan], int]:
    """The parts this run reads, and how many it leaves to the next one.

    Every part is a paid request, so the learner's number is kept. The next run
    begins with the first record that was not read to its end: a record that is
    longer than the whole budget is read through here, or every run would read
    its beginning again and never get past it.
    """
    take = max(1, budget)
    while take < len(chunks) and not finishes_one(chunks[take - 1]):
        take += 1
    return chunks[:take], max(0, len(chunks) - take)


# ── L2 ──────────────────────────────────────────────────────────────────


async def _run_update_l2(
    surface: Surface,
    *,
    language: str,
    user_label: str,
    budget: int,
    on_event: OnEvent | None,
    settings,
) -> UpdateResult:
    meta = load_l2_meta(surface)
    all_entities = sorted(
        snap.read_snapshot(surface),
        key=lambda e: (e.ts or "", e.id),
    )
    seen = meta.seen_entity_refs
    new_entities = [e for e in all_entities if f"{surface}:{e.id}" not in seen]
    seen_now = {f"{surface}:{e.id}" for e in all_entities}

    await emit(
        on_event,
        {
            "stage": "trace_loaded",
            "surface": surface,
            "total": len(all_entities),
            "new": len(new_entities),
        },
    )

    if not new_entities:
        # Still persist a fresh meta so the "last_update_at" timestamp
        # moves; this signals "we checked, nothing new".
        save_l2_meta(surface, seen_entity_refs=seen_now)
        await emit(on_event, {"stage": "done", "no_new_input": True, "facts_added": 0})
        return UpdateResult(
            layer="L2",
            key=surface,
            chunks_processed=0,
            facts_added=0,
            refs_dropped=0,
            no_new_input=True,
        )

    text = render_traces_for_concat(new_entities, surface=surface)

    def records(start: int, end: int) -> set[str]:
        return refs_in_span_l2(
            new_entities, surface=surface, full_text=text, start=start, end=end
        )

    chunks = chunk_with_boundary(
        text,
        budget=budget,
        overlap_ratio=settings.chunking.overlap_ratio,
        min_chunk_chars=settings.chunking.min_chunk_chars,
        max_chunk_chars=settings.chunking.max_chunk_chars,
        boundary=settings.chunking.boundary,
    )
    everything = records(0, len(text))
    chunks, left = _within_budget(
        chunks, budget, lambda chunk: records(chunk.end, len(text)) != everything
    )
    await emit(
        on_event,
        {
            "stage": "chunked",
            "chunks": len(chunks),
            "left": left,
            "budget": budget,
            "chars": len(text),
        },
    )

    prompt = load_prompt("update_l2", language)
    focus, sections = surface_focus(language, surface)

    facts_added = 0
    refs_dropped = 0
    parts_unread = 0
    unanswered: set[str] = set()

    for chunk in chunks:
        await emit(
            on_event,
            {
                "stage": "progress",
                "mode": "update",
                "turn": chunk.index + 1,
                "total": len(chunks),
                "chunk_start": chunk.start,
                "chunk_end": chunk.end,
            },
        )
        system = prompt["system"].format(
            user_label=user_label,
            surface=surface,
            sections=", ".join(sections) if sections else "(any)",
            focus=focus,
            today=today_iso(),
        )
        allowed = records(chunk.start, chunk.end)
        user = prompt["user"].format(
            surface=surface,
            existing=_render_existing(load_doc("L2", surface)),
            chunk=_chunk_with_ref_header(chunk.text, allowed),
            chunk_index=chunk.index + 1,
            chunk_total=len(chunks),
            chunk_start=chunk.start,
            chunk_end=chunk.end,
        )
        raw = await ask_for_items(
            "facts",
            system_prompt=system,
            user_prompt=user,
            on_event=on_event,
            turn=chunk.index + 1,
            chunk_index=chunk.index,
            label="update",
        )
        if raw is None:
            parts_unread += 1
            unanswered |= allowed
            continue
        facts = _parse_facts(raw)

        kept_in_chunk: list[ExtractedFact] = []
        for fact in facts:
            kept_refs, reject_reason = validate_fact_refs(
                fact,
                allowed=allowed,
                enforce_required=settings.reference.enforce_required,
                drop_invalid=settings.reference.drop_invalid_refs,
            )
            if reject_reason is not None:
                refs_dropped += 1
                await emit(
                    on_event,
                    {
                        "stage": "refs_dropped",
                        "turn": chunk.index + 1,
                        "reason": reject_reason,
                        "text": fact.text[:120],
                    },
                )
                continue
            kept_in_chunk.append(
                ExtractedFact(text=fact.text, refs=kept_refs, section=fact.section)
            )

        added_now = await change_doc(
            "L2",
            surface,
            partial(_with_facts, facts=kept_in_chunk, sections=sections),
            on_event=on_event,
            turn=chunk.index + 1,
            label="update",
            action="append_facts",
        )
        facts_added += len(added_now)
        await emit(
            on_event,
            {
                "stage": "facts_extracted",
                "turn": chunk.index + 1,
                "kept": len(kept_in_chunk),
                "added": len(added_now),
            },
        )
        # Saved part by part: a run that stops here has not read the rest, and
        # the next one must neither skip the rest nor read this part again.
        unread = unanswered | records(chunk.end, len(text))
        save_l2_meta(surface, seen_entity_refs=seen_now - unread)

    await emit(
        on_event,
        {
            "stage": "done",
            "facts_added": facts_added,
            "refs_dropped": refs_dropped,
            "chunks_processed": len(chunks),
            "parts_unread": parts_unread,
        },
    )

    return UpdateResult(
        layer="L2",
        key=surface,
        chunks_processed=len(chunks),
        facts_added=facts_added,
        refs_dropped=refs_dropped,
    )


# ── L3 ──────────────────────────────────────────────────────────────────


async def _run_update_l3(
    slot: L3Slot,
    *,
    language: str,
    user_label: str,
    budget: int,
    on_event: OnEvent | None,
    settings,
) -> UpdateResult:
    if slot == "preferences":
        raise ValueError("preferences.md is not auto-consolidated")

    meta = load_l3_meta(slot)
    l2_docs = _load_all_l2_docs()
    entries_by_surface: dict[str, list[Entry]] = {}
    seen_now: dict[str, set[str]] = {}
    for surface, doc in l2_docs.items():
        all_entries = doc.all_entries()
        seen_now[surface] = {e.id for e in all_entries}
        # Sort by id (ULID) ascending → roughly time-ascending.
        new_entries = sorted(
            (e for e in all_entries if e.id not in meta.seen_l2_entry_ids.get(surface, set())),
            key=lambda e: e.id,
        )
        entries_by_surface[surface] = new_entries

    new_count = sum(len(v) for v in entries_by_surface.values())
    total_count = sum(len(d.all_entries()) for d in l2_docs.values())
    await emit(
        on_event,
        {
            "stage": "trace_loaded",
            "slot": slot,
            "total_l2_entries": total_count,
            "new_l2_entries": new_count,
        },
    )

    if new_count == 0:
        save_l3_meta(slot, seen_l2_entry_ids=seen_now)
        await emit(on_event, {"stage": "done", "no_new_input": True, "facts_added": 0})
        return UpdateResult(
            layer="L3",
            key=slot,
            chunks_processed=0,
            facts_added=0,
            refs_dropped=0,
            no_new_input=True,
        )

    text = render_l2_entries_for_concat(entries_by_surface)
    chunks = chunk_with_boundary(
        text,
        budget=budget,
        overlap_ratio=settings.chunking.overlap_ratio,
        min_chunk_chars=settings.chunking.min_chunk_chars,
        max_chunk_chars=settings.chunking.max_chunk_chars,
        boundary=settings.chunking.boundary,
    )

    def points(start: int, end: int) -> set[tuple[str, str]]:
        found = l2_entries_in_span(entries_by_surface, start=start, end=end)
        return {(surface, entry_id) for surface, ids in found.items() for entry_id in ids}

    chunks, left = _within_budget(
        chunks, budget, lambda chunk: len(points(chunk.end, len(text))) < new_count
    )
    await emit(
        on_event,
        {
            "stage": "chunked",
            "chunks": len(chunks),
            "left": left,
            "budget": budget,
            "chars": len(text),
        },
    )

    prompt = load_prompt("update_l3", language)
    focus, sections = slot_focus(language, slot)

    facts_added = 0
    refs_dropped = 0
    parts_unread = 0
    unanswered: set[tuple[str, str]] = set()

    for chunk in chunks:
        await emit(
            on_event,
            {
                "stage": "progress",
                "mode": "update",
                "turn": chunk.index + 1,
                "total": len(chunks),
                "chunk_start": chunk.start,
                "chunk_end": chunk.end,
            },
        )
        system = prompt["system"].format(
            user_label=user_label,
            slot=slot,
            sections=", ".join(sections) if sections else "(any)",
            focus=focus,
            today=today_iso(),
        )
        # L3 refs are *surface names* (chat / notebook / ...). The pool
        # is whichever surface blocks intersect this chunk; the LLM is
        # told to cite from that list. Per-entry-id provenance was
        # explicitly dropped — L3 points at L2 *files*, not L2 entries,
        # which gives the user a clean 7-footnote chain
        # (L3 → L2 md → L1 raw traces).
        allowed = refs_in_span_l3(
            entries_by_surface=entries_by_surface,
            full_text=text,
            start=chunk.start,
            end=chunk.end,
        )
        user = prompt["user"].format(
            slot=slot,
            existing=_render_existing(load_doc("L3", slot)),
            chunk=_chunk_with_ref_header(chunk.text, allowed),
            chunk_index=chunk.index + 1,
            chunk_total=len(chunks),
        )
        raw = await ask_for_items(
            "facts",
            system_prompt=system,
            user_prompt=user,
            on_event=on_event,
            turn=chunk.index + 1,
            chunk_index=chunk.index,
            label="update",
        )
        if raw is None:
            parts_unread += 1
            unanswered |= points(chunk.start, chunk.end)
            continue
        facts = _parse_facts(raw)

        kept_in_chunk: list[ExtractedFact] = []
        for fact in facts:
            kept_refs, reject_reason = validate_fact_refs(
                fact,
                allowed=allowed,
                enforce_required=settings.reference.enforce_required,
                drop_invalid=settings.reference.drop_invalid_refs,
            )
            if reject_reason is not None:
                refs_dropped += 1
                await emit(
                    on_event,
                    {
                        "stage": "refs_dropped",
                        "turn": chunk.index + 1,
                        "reason": reject_reason,
                        "text": fact.text[:120],
                    },
                )
                continue
            kept_in_chunk.append(
                ExtractedFact(text=fact.text, refs=kept_refs, section=fact.section)
            )

        added_now = await change_doc(
            "L3",
            slot,
            partial(_with_facts, facts=kept_in_chunk, sections=sections),
            on_event=on_event,
            turn=chunk.index + 1,
            label="update",
            action="append_facts",
        )
        facts_added += len(added_now)
        await emit(
            on_event,
            {
                "stage": "facts_extracted",
                "turn": chunk.index + 1,
                "kept": len(kept_in_chunk),
                "added": len(added_now),
            },
        )
        unread = unanswered | points(chunk.end, len(text))
        save_l3_meta(
            slot,
            seen_l2_entry_ids={
                surface: {entry_id for entry_id in ids if (surface, entry_id) not in unread}
                for surface, ids in seen_now.items()
            },
        )

    await emit(
        on_event,
        {
            "stage": "done",
            "facts_added": facts_added,
            "refs_dropped": refs_dropped,
            "chunks_processed": len(chunks),
            "parts_unread": parts_unread,
        },
    )

    return UpdateResult(
        layer="L3",
        key=slot,
        chunks_processed=len(chunks),
        facts_added=facts_added,
        refs_dropped=refs_dropped,
    )


# ── Helpers ─────────────────────────────────────────────────────────────


def _parse_facts(raw: str) -> list[ExtractedFact]:
    """Tolerant JSON parse → list[ExtractedFact]. Empty on any failure."""
    out: list[ExtractedFact] = []
    for item in items_of(raw, "facts") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text", "")).strip()
        section = str(item.get("section", "")).strip()
        refs_raw = item.get("refs", [])
        refs = [str(r).strip() for r in (refs_raw if isinstance(refs_raw, list) else []) if r]
        if not text:
            continue
        out.append(ExtractedFact(text=text, refs=refs, section=section))
    return out


def _with_facts(
    doc: Document, *, facts: list[ExtractedFact], sections: list[str]
) -> tuple[Document, bool, list[str]]:
    added = _append_facts_to_doc(doc, facts, sections)
    return doc, bool(added), added


def _append_facts_to_doc(
    doc: Document, facts: list[ExtractedFact], allowed_sections: list[str]
) -> list[str]:
    """Append each fact as one AddOp; return the new entry ids."""
    new_ids: list[str] = []
    fallback_section = allowed_sections[0] if allowed_sections else "Notes"
    for fact in facts:
        section = fact.section if fact.section else fallback_section
        if allowed_sections and section not in allowed_sections:
            # Map an off-list section into the first allowed one — keeps
            # the section catalog stable across runs.
            section = fallback_section
        op = AddOp(section=section, text=fact.text, refs=fact.refs)
        report = apply_ops(doc, [op])
        if report.accepted and report.results:
            new_id = report.results[0].entry_id
            if new_id:
                new_ids.append(new_id)
        else:
            logger.warning(
                "update: skipped fact (%s): %s",
                report.reason,
                fact.text[:80],
            )
    return new_ids


def _render_existing(doc: Document) -> str:
    if not doc.all_entries():
        return "(empty — first run)"
    return serialize(doc).strip()


def _chunk_with_ref_header(chunk_text: str, allowed: set[str]) -> str:
    if not allowed:
        return chunk_text
    refs = "\n".join(f"- {ref}" for ref in sorted(allowed))
    return f"# Chunk-local citeable refs\n{refs}\n\n{chunk_text}"


def _load_all_l2_docs() -> dict[str, Document]:
    from deeptutor.services.memory.document import parse

    docs: dict[str, Document] = {}
    for surface in paths.SURFACES:
        path = paths.l2_file(surface)
        if not path.exists():
            continue
        try:
            docs[surface] = parse(path.read_text(encoding="utf-8"))
        except Exception:
            continue
    return docs


__all__ = ["UpdateResult", "update_records"]
