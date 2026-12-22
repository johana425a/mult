"""Which files of a knowledge base are not in its index, and why.

A run indexes what it can read and leaves the rest out. The run's journal says
so, but the next run replaces it. This record stays until a later run indexes
the file or the file is removed, so that the file list, the finished task and
every search can name what is missing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import json
import logging
from pathlib import Path
from typing import Any

from deeptutor.services.file_io import atomic_write_json, read_text

logger = logging.getLogger(__name__)

RECORD_NAME = ".unread-files.json"
# Reasons for people; each has a sentence in the interface.
NO_TEXT = "no_text"
UNSUPPORTED = "unsupported"
UNREADABLE = "unreadable"
NOT_ADDED = "not_added"
REASONS = {
    NO_TEXT: "no readable text",
    UNSUPPORTED: "this file type cannot be read",
    UNREADABLE: "could not be read; it may be damaged or protected",
    NOT_ADDED: "not added yet, because the last run did not finish",
}


def _reason(document: Mapping[str, Any]) -> str:
    status = document.get("status")
    if status == "excluded" or document.get("reason") == "unsupported_input":
        return UNSUPPORTED
    if status != "failed":
        return NOT_ADDED
    return NO_TEXT if document.get("reason") == "invalid_output" else UNREADABLE


def _load(kb_dir: Path) -> dict[str, str]:
    try:
        value = json.loads(read_text(kb_dir / RECORD_NAME))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}


def _save(kb_dir: Path, record: Mapping[str, str]) -> None:
    try:
        atomic_write_json(kb_dir / RECORD_NAME, dict(record))
    except OSError:
        logger.warning("Could not record the unread files of %s", kb_dir.name, exc_info=True)


def unread_files(kb_dir: Path) -> dict[str, str]:
    """``{path relative to raw/: reason}`` for files that still exist."""
    raw = Path(kb_dir) / "raw"
    return {
        name: reason if reason in REASONS else UNREADABLE
        for name, reason in sorted(_load(Path(kb_dir)).items())
        if (raw / name).is_file()
    }


def record_run(
    kb_dir: Path,
    documents: Mapping[str, Mapping[str, Any]],
    *,
    whole: bool,
    failed: bool = False,
) -> None:
    """Remember the outcome of one run. ``whole``: it covered every file.

    A ``failed`` run over every file published nothing: an index from before
    still holds what it held, and only files that cannot be read are news.
    """
    kb_dir = Path(kb_dir)
    before = {} if whole and not failed else _load(kb_dir)
    for name, document in documents.items():
        if name.startswith("external-"):
            continue
        if document.get("status") == "completed":
            before.pop(name, None)
        elif not (whole and failed and _reason(document) == NOT_ADDED):
            before[name] = _reason(document)
    _save(kb_dir, before)


def record_not_added(kb_dir: Path, names: Iterable[str]) -> None:
    """Files of an upload that stopped before their turn came."""
    _save(Path(kb_dir), _load(Path(kb_dir)) | dict.fromkeys(names, NOT_ADDED))


def move_record(kb_dir: Path, source: str, target: str) -> None:
    """Follow a file or folder that was moved inside the knowledge base."""
    record = _load(Path(kb_dir))
    moved = {
        target + name.removeprefix(source) if f"{name}/".startswith(f"{source}/") else name: why
        for name, why in record.items()
    }
    if moved != record:
        _save(Path(kb_dir), moved)


def describe_unread(files: Mapping[str, str], limit: int = 3) -> str:
    """One English line for the model: which files no search can reach."""
    if not files:
        return ""
    named = "; ".join(f"{name} ({REASONS[files[name]]})" for name in list(files)[:limit])
    more = f"; and {len(files) - limit} more" if len(files) > limit else ""
    return (
        f"These files of the knowledge base are not searchable, so nothing here comes from them: "
        f"{named}{more}. Tell the learner when the question needs one of them."
    )


def unread_progress(kb_dir: Path, names: Iterable[str], added: int) -> dict[str, Any]:
    """Progress fields of a finished run that left some of ``names`` out."""
    missing = [name for name in names if name in unread_files(kb_dir)]
    if not missing:
        return {}
    shown = ", ".join(missing[:5]) + (" …" if len(missing) > 5 else "")
    return {
        "message_key": "Added {{count}} files. Not readable and therefore not searchable - {{names}}",
        "message_params": {"count": added, "names": shown},
    }
