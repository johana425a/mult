"""Files that were deleted, replaced or moved after their passages were indexed.

A vector index cannot give up single passages, so until the next full rebuild
it still holds those of a deleted file, and answers went on quoting it. This
record says which sources of the index are gone and where moved ones are now;
every search applies it.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from contextlib import contextmanager
import json
import logging
from pathlib import Path
import re
import threading
from typing import Any

from deeptutor.services.file_io import atomic_write_json, read_text
from deeptutor.services.rag.index_versioning import list_kb_versions

logger = logging.getLogger(__name__)

RECORD_NAME = ".source-changes.json"
_GONE = ""
_LOCK = threading.Lock()


def load(kb_dir: Path, *, strict: bool = False) -> dict[str, str]:
    """``{source id: current path relative to raw/}``; an empty path means gone."""
    try:
        value = json.loads(read_text(Path(kb_dir) / RECORD_NAME))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        if strict:
            raise
        return {}
    if strict and not isinstance(value, dict):
        raise ValueError("Invalid source changes record.")
    return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}


def gone(changes: Mapping[str, str]) -> frozenset[str]:
    return frozenset(key for key, path in changes.items() if path == _GONE)


def source_id(node: Any) -> str:
    """The indexed document a passage was cut from, or the passage itself."""
    return getattr(node, "ref_doc_id", None) or node.node_id


def current_path(node: Any, changes: Mapping[str, str], kb_dir: Path) -> str:
    """Where the file of ``node`` is now; citations open this path."""
    indexed = str((node.metadata or {}).get("file_path") or "")
    moved = changes.get(source_id(node))
    return str(Path(kb_dir) / "raw" / moved) if moved and indexed else indexed


def _relative(kb_dir: Path, file_path: str) -> str | None:
    """Path below raw/, also when the data folder has moved since."""
    parts = re.split(r"[\\/]", file_path)
    for index in range(len(parts) - 2):
        if parts[index] == kb_dir.name and parts[index + 1] == "raw":
            return "/".join(parts[index + 2 :])
    return None


def _sources(
    kb_dir: Path, changes: Mapping[str, str], *, strict: bool = False
) -> dict[str, str]:
    """Current path of every source in the newest index of each embedding model."""
    found: dict[str, str] = {}
    seen: set[str] = set()
    for version in list_kb_versions(kb_dir):
        if not version.get("ready") or version.get("signature") in seen:
            continue
        seen.add(str(version.get("signature")))
        try:
            store = json.loads(read_text(Path(str(version["storage_path"])) / "docstore.json"))
            entries = store["docstore/data"].values()
        except (OSError, ValueError, KeyError, AttributeError):
            if strict and version.get("provider") in (None, "llamaindex"):
                raise
            continue  # Another engine, or an index that no search can read either.
        for entry in entries:
            data = entry.get("__data__") or {}
            if isinstance(data, str):
                data = json.loads(data)
            origin = (data.get("relationships") or {}).get("1") or {}
            key = origin.get("node_id") or data.get("id_")
            path = _relative(kb_dir, str((data.get("metadata") or {}).get("file_path") or ""))
            if key and path:
                found[key] = changes.get(key, path)
    return found


@contextmanager
def replacing(kb_dir: Path, path: str):
    """Retire the old IDs before a verified replacement can appear in search.

    Only the previous index is published here. If publishing fails, searches
    must still see the previous document and all earlier moves/deletions.
    """
    with _LOCK:
        before = load(kb_dir, strict=True)
        sources = _sources(kb_dir, before, strict=True)
        old = {key: _GONE for key, current in sources.items() if current == path}
        if old:
            atomic_write_json(kb_dir / RECORD_NAME, before | old)
        try:
            yield
        except BaseException:
            if old:
                atomic_write_json(kb_dir / RECORD_NAME, before)
            raise


def _change(kb_dir: Path, path: str, target: str | None, keep: Collection[str] = ()) -> None:
    kb_dir = Path(kb_dir)
    with _LOCK:
        changes = load(kb_dir)
        updated = dict(changes)
        for key, current in _sources(kb_dir, changes).items():
            if key in keep or not f"{current}/".startswith(f"{path}/"):
                continue
            updated[key] = _GONE if target is None else target + current.removeprefix(path)
        if updated != changes:
            atomic_write_json(kb_dir / RECORD_NAME, updated)


def withdraw(kb_dir: Path, path: str) -> None:
    """The file is gone: no search returns its passages any more."""
    _change(kb_dir, path, None)


def relocate(kb_dir: Path, path: str, target: str) -> None:
    """A file or folder moved inside the knowledge base."""
    _change(kb_dir, path, target)


def withdraw_replaced(kb_dir: Path, documents: Iterable[Any]) -> None:
    """Newly indexed ``documents`` take the place of earlier ones at their paths."""
    documents = list(documents)
    keep = {document.node_id for document in documents}
    paths = {
        _relative(Path(kb_dir), str((document.metadata or {}).get("file_path") or ""))
        for document in documents
    }
    for path in sorted(filter(None, paths)):
        _change(kb_dir, path, None, keep)
