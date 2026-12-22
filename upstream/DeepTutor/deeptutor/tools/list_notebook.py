"""List the user's notebooks, the records inside one, or read one record.

DeepSteam: the last mode is new. A saved note could be listed and overwritten
from the chat, but its text could not be read there.

Three modes, picked by whether ``notebook_id`` and ``record_id`` are supplied:

* **Index mode** (``notebook_id`` empty): list every notebook the
  active user owns — id, name, description, record count, last-updated.
  Equivalent to the sidebar view a human sees.
* **Drill-down mode** (``notebook_id`` supplied): list every record
  inside one notebook — record id, title, type, summary, created_at.
  Equivalent to opening a notebook and skimming entries.
* **Reading mode** (``record_id`` supplied): the text of one record, in pages.

The tool itself is stateless and synchronous; the chat pipeline auto-
mounts it only when the active user actually has notebooks, so empty
runs are impossible by construction. Output is markdown so the LLM can
quote the rendered list back to the user without reformatting.
"""

from __future__ import annotations

from dataclasses import dataclass
import datetime as _dt
import logging
from typing import Any

logger = logging.getLogger(__name__)

# Defensive ceilings so a freak case (user with thousands of notebooks
# or a notebook with thousands of records) can't blow up the LLM's
# context window. The cap is recorded in the rendered output so the
# model knows truncation happened.
MAX_NOTEBOOKS_RENDERED = 50
MAX_RECORDS_RENDERED = 80
MAX_TITLE_PREVIEW = 100
MAX_SUMMARY_PREVIEW = 240
#: One page of a record; the model asks for the next one.
RECORD_PAGE_CHARS = 24_000


@dataclass(frozen=True)
class ListOutcome:
    """Result of one ``list_notebook`` invocation."""

    ok: bool
    text: str = ""
    error: str = ""
    # Structured echo for the frontend / downstream tools. Kept tiny:
    # callers needing the full dump should call the manager directly.
    summary: dict[str, Any] | None = None


def list_notebooks_or_records(
    *,
    notebook_id: str = "",
    record_id: str = "",
    page: int = 1,
    notebook_manager: Any = None,
) -> ListOutcome:
    """Run the list operation. Both ids empty → index mode.

    Errors out cleanly as ``ListOutcome(ok=False, error=...)`` instead
    of raising — the chat loop converts errors back into LLM-visible
    tool results, not exceptions.
    """
    manager = notebook_manager
    if manager is None:
        from deeptutor.services.notebook import get_notebook_manager

        manager = get_notebook_manager()

    nid = (notebook_id or "").strip()
    rid = (record_id or "").strip()
    if rid:
        return _render_record(manager, nid, rid, page)
    if not nid:
        return _render_index(manager)
    return _render_records(manager, nid)


def _render_index(manager: Any) -> ListOutcome:
    notebooks = manager.list_notebooks() or []
    if not isinstance(notebooks, list) or not notebooks:
        return ListOutcome(
            ok=True,
            text="The user has no notebooks yet.",
            summary={"mode": "index", "count": 0},
        )
    total = len(notebooks)
    sliced = notebooks[:MAX_NOTEBOOKS_RENDERED]
    lines: list[str] = ["**User notebooks**"]
    for nb in sliced:
        nb_id = str(nb.get("id") or "").strip()
        name = str(nb.get("name") or nb.get("title") or "").strip() or nb_id
        if nb.get("unreadable"):
            lines.append(f"- `{nb_id}` — its file is damaged and cannot be read")
            continue
        description = _clip(str(nb.get("description") or "").strip(), 200)
        count = nb.get("record_count")
        if not isinstance(count, int):
            try:
                count = int(count or 0)
            except (TypeError, ValueError):
                count = 0
        updated = _format_timestamp(nb.get("updated_at"))
        bullet = f"- `{nb_id}` — **{name}** ({count} records"
        if updated:
            bullet += f", updated {updated}"
        bullet += ")"
        if description:
            bullet += f"\n  {description}"
        lines.append(bullet)
    if total > len(sliced):
        lines.append(
            f"\n_(showing {len(sliced)} of {total} notebooks — call with "
            "a specific notebook_id to drill in.)_"
        )
    return ListOutcome(
        ok=True,
        text="\n".join(lines),
        summary={"mode": "index", "count": total},
    )


def _render_records(manager: Any, notebook_id: str) -> ListOutcome:
    # Validate the id against the user's actual notebooks first so the
    # error message can tell the model the right ids to choose from.
    notebooks = manager.list_notebooks() or []
    matched = _find(notebooks, notebook_id)
    if matched is None:
        return ListOutcome(ok=False, error=_unknown(notebooks, notebook_id))
    notebook_id = str(matched["id"])

    try:
        records = manager.get_records(notebook_id) or []
    except Exception as exc:  # pragma: no cover — defensive
        logger.warning("list_notebook: get_records failed", exc_info=True)
        return ListOutcome(ok=False, error=f"Failed to load records: {exc}")

    notebook_name = str(matched.get("name") or matched.get("title") or notebook_id)
    if not records:
        return ListOutcome(
            ok=True,
            text=f"Notebook **{notebook_name}** (`{notebook_id}`) has no records yet.",
            summary={"mode": "records", "notebook_id": notebook_id, "count": 0},
        )

    total = len(records)
    # Newest first — the most-recent record is typically the one the
    # user wants to find or edit.
    sorted_records = sorted(
        records,
        key=lambda r: r.get("created_at") or 0,
        reverse=True,
    )
    sliced = sorted_records[:MAX_RECORDS_RENDERED]
    lines: list[str] = [
        f"**Records in notebook `{notebook_id}` — {notebook_name}**",
    ]
    for rec in sliced:
        rid = str(rec.get("id") or "").strip()
        title = _clip(str(rec.get("title") or "").strip(), MAX_TITLE_PREVIEW)
        rtype = str(rec.get("type") or "").strip()
        summary = _clip(
            str(rec.get("summary") or "").strip(),
            MAX_SUMMARY_PREVIEW,
        )
        created = _format_timestamp(rec.get("created_at"))
        head = f"- `{rid}` — **{title or '(untitled)'}**"
        if rtype:
            head += f" [{rtype}]"
        if created:
            head += f" — {created}"
        lines.append(head)
        if summary:
            lines.append(f"  {summary}")
    if total > len(sliced):
        lines.append(f"\n_(showing {len(sliced)} most-recent of {total} records.)_")
    return ListOutcome(
        ok=True,
        text="\n".join(lines),
        summary={"mode": "records", "notebook_id": notebook_id, "count": total},
    )


def _find(notebooks: list[dict[str, Any]], wanted: str) -> dict[str, Any] | None:
    """By id, or by the name the learner uses."""
    by_id = (nb for nb in notebooks if str(nb.get("id") or "").strip() == wanted)
    named = (
        nb
        for nb in notebooks
        if nb.get("id") and str(nb.get("name") or "").strip().casefold() == wanted.casefold()
    )
    return next(by_id, None) or next(named, None)


def _unknown(notebooks: list[dict[str, Any]], wanted: str) -> str:
    valid = ", ".join(f"`{nb['id']}` ({nb.get('name') or ''})" for nb in notebooks if nb.get("id"))
    return f"Unknown notebook_id {wanted!r}. Valid ids: {valid or '(none)'}."


def _render_record(manager: Any, notebook_id: str, record_id: str, page: int) -> ListOutcome:
    notebooks = manager.list_notebooks() or []
    if notebook_id:
        matched = _find(notebooks, notebook_id)
        if matched is None:
            return ListOutcome(ok=False, error=_unknown(notebooks, notebook_id))
        notebooks = [matched]
    for notebook in notebooks:
        try:
            records = manager.get_records(str(notebook.get("id") or ""))
        except Exception:
            logger.warning("list_notebook: %s is unreadable", notebook.get("id"), exc_info=True)
            continue
        record = next((row for row in records if str(row.get("id") or "") == record_id), None)
        if record is not None:
            return _page_of(record, notebook, page)
    return ListOutcome(
        ok=False,
        error=(
            f"Record {record_id!r} not found. Call this tool with only a notebook_id to see "
            "the record ids of that notebook."
        ),
    )


def _page_of(record: dict[str, Any], notebook: dict[str, Any], page: int) -> ListOutcome:
    body = str(record.get("output") or "").strip() or str(record.get("summary") or "").strip()
    pages = max(1, -(-len(body) // RECORD_PAGE_CHARS))
    page = min(max(1, page), pages)
    text = body[(page - 1) * RECORD_PAGE_CHARS : page * RECORD_PAGE_CHARS]
    title = _clip(str(record.get("title") or "").strip(), MAX_TITLE_PREVIEW) or "(untitled)"
    head = f"**Record `{record['id']}` — {title}** (notebook {notebook.get('name') or ''}"
    created = _format_timestamp(record.get("created_at"))
    head += f", {created})" if created else ")"
    if pages > 1:
        head += f"\n_Page {page} of {pages}._"
        if page < pages:
            head += f" _Pass page={page + 1} for the next part._"
    return ListOutcome(
        ok=True,
        text=f"{head}\n\n{text or '(this record has no text)'}",
        summary={
            "mode": "record",
            # Only this mode shows what a note says; a list does not.
            "evidence_tool": "read_note",
            "notebook_id": notebook.get("id"),
            "record_id": record["id"],
            "page": page,
            "pages": pages,
        },
    )


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def _format_timestamp(raw: Any) -> str:
    """Render an epoch-seconds value as ``YYYY-MM-DD`` for at-a-glance scan.

    Falls back to ``""`` on missing / unparseable inputs so the caller
    can omit the field cleanly.
    """
    if raw is None:
        return ""
    try:
        ts = float(raw)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    try:
        return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return ""


__all__ = [
    "MAX_NOTEBOOKS_RENDERED",
    "MAX_RECORDS_RENDERED",
    "RECORD_PAGE_CHARS",
    "ListOutcome",
    "list_notebooks_or_records",
]
