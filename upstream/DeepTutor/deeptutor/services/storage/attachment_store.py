"""Persistent storage for chat attachments.

The chat turn runtime writes the bytes of every uploaded attachment here
*before* the document extractor runs. Once persisted, the URL is recorded on
the message and the in-memory base64 is dropped (extractor still clears it
for office docs to save DB space). The frontend later fetches the original
file via the :mod:`deeptutor.api.routers.attachments` endpoint to render a
preview.

Design goals
------------

* **Local disk by default**: works in single-container Docker setups (the
  ``data/user`` volume is already mounted) and on plain Linux servers without
  any extra infrastructure.
* **Pluggable**: a thin :class:`AttachmentStore` protocol leaves room for an
  S3 / MinIO / GCS backend without touching call-sites.
* **Path-safe**: filenames coming over the WS are sanitised; resolved paths
  must remain inside the configured root.

The on-disk layout is::

    {root}/{session_id}/{attachment_id}_{filename}

The ``attachment_id`` prefix prevents collisions when the same filename is
uploaded twice in the same session.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import shutil
from typing import Protocol, runtime_checkable
from urllib.parse import quote, unquote, urlparse
from uuid import uuid4

from deeptutor.partners.helpers import safe_filename
from deeptutor.services.config import load_system_settings
from deeptutor.services.file_io import _atomic_replace
from deeptutor.services.path_service import get_path_service

logger = logging.getLogger(__name__)


_LEGACY_SUBPATH = ("workspace", "chat", "attachments")
_VISIBLE_SUBPATH = ("chat", "attachments")
# Public route prefix served by deeptutor.api.routers.attachments
_PUBLIC_URL_PREFIX = "/files/attachments"
# Messages saved by earlier versions name the same files under the old prefix.
_READABLE_URL_PREFIXES = (_PUBLIC_URL_PREFIX, "/api/attachments")


def _coerce_filename(filename: str) -> str:
    """Reduce *filename* to a safe basename.

    * Strips any directory components (defends against ``../`` traversal).
    * Replaces filesystem-unsafe characters via the existing ``safe_filename``
      helper (already used by the matrix tutorbot uploads).
    * Falls back to ``"file"`` if the result is empty.
    """
    base = os.path.basename(filename or "")
    cleaned = safe_filename(base)
    return cleaned or "file"


# Most filesystems reject a single path component longer than 255 bytes.
_NAME_MAX_BYTES = 255
# Windows also rejects a whole path of 260 characters or more unless the machine
# opts in. The margin leaves room for files a parser writes beside the upload.
_WINDOWS_PATH_MAX_CHARS = 245
_SHORTEST_NAME_CHARS = 16


def _fit_filename(name: str, max_bytes: int, max_chars: int | None = None) -> str:
    """Shorten *name* to *max_bytes* UTF-8 bytes (and *max_chars*), keeping a short extension."""
    if len(name.encode()) <= max_bytes and (max_chars is None or len(name) <= max_chars):
        return name
    stem, dot, ext = name.rpartition(".")
    ext = dot + ext if stem and len(ext.encode()) <= 16 else ""
    stem = name[: -len(ext)] if ext else name
    if max_chars is not None:
        stem = stem[: max(max_chars - len(ext), 1)]
    room = max(max_bytes - len(ext.encode()), 1)
    return stem.encode()[:room].decode(errors="ignore") + ext


def _was_shortened(stored: str, prefix: str, filename: str) -> bool:
    """Whether *stored* and *filename* are one name, cut at different lengths."""
    wanted = Path(_coerce_filename(filename)).stem
    kept = Path(stored.removeprefix(prefix)).stem
    return bool(kept) and (wanted.startswith(kept) or kept.startswith(wanted))


@runtime_checkable
class AttachmentStore(Protocol):
    """Storage backend for chat attachments.

    Implementations must be safe to call from an asyncio context. The default
    :class:`LocalDiskAttachmentStore` uses ``run_in_executor`` to keep blocking
    disk I/O off the event loop.
    """

    async def put(
        self,
        *,
        session_id: str,
        attachment_id: str,
        filename: str,
        data: bytes,
        mime_type: str = "",
    ) -> str:
        """Persist *data* and return a public URL the frontend can fetch.

        The returned URL is relative to the API origin (e.g.
        ``"/files/attachments/<sid>/<aid>/<name>"``). Raising on failure is
        fine — callers log the error and proceed without ``url``.
        """

    async def delete_session(self, session_id: str) -> None:
        """Best-effort cleanup of all attachments for *session_id*."""

    async def delete_attachment(self, session_id: str, attachment_id: str) -> None:
        """Best-effort cleanup of a single attachment identified by *attachment_id*."""

    def resolve_path(self, *, session_id: str, attachment_id: str, filename: str) -> Path | None:
        """Return the absolute path on disk for an attachment, or ``None``
        if it does not exist or escapes the storage root.

        Used by the static router to serve files; remote-storage backends can
        return ``None`` and the router will then fall back to a redirect.
        """


class LocalDiskAttachmentStore:
    """Default :class:`AttachmentStore` backend writing to local disk.

    New uploads live in the selected content workspace's ``chat/attachments``
    directory so workspace tools can discover them. Older uploads remain
    readable from the previous application-data location until materialized.
    """

    def __init__(self, root: Path | None = None, *, legacy_root: Path | None = None) -> None:
        if root is None:
            root = _attachment_root()
        self._root = root
        self._legacy_root = legacy_root if legacy_root != root else None

    @property
    def root(self) -> Path:
        return self._root

    def _stored_filename(self, session_id: str, attachment_id: str, filename: str) -> str:
        prefix = f"{attachment_id}_"
        room = _NAME_MAX_BYTES - len(prefix.encode())
        chars = None
        if os.name == "nt":
            used = len(str(self._session_dir(session_id).absolute())) + 1 + len(prefix)
            chars = max(_WINDOWS_PATH_MAX_CHARS - used, _SHORTEST_NAME_CHARS)
        return prefix + _fit_filename(_coerce_filename(filename), room, chars)

    def _session_dir(self, session_id: str) -> Path:
        sid = _coerce_filename(session_id)
        return self._root / sid

    def _safe_join(self, session_id: str, name: str) -> Path | None:
        """Join *name* under the session dir and confirm the result stays
        inside ``self._root``. Returns ``None`` if traversal is detected.
        """
        session_dir = self._session_dir(session_id)
        raw_candidate = session_dir / name
        if session_dir.is_symlink() or raw_candidate.is_symlink():
            return None
        # Resolve the candidate even if it doesn't exist yet — prevents a
        # symlink-based attack that would point outside the root once created.
        candidate = raw_candidate.resolve()
        try:
            candidate.relative_to(self._root.resolve())
        except ValueError:
            return None
        return candidate

    async def put(
        self,
        *,
        session_id: str,
        attachment_id: str,
        filename: str,
        data: bytes,
        mime_type: str = "",
    ) -> str:
        del mime_type  # not needed for local disk
        stored = self._stored_filename(session_id, attachment_id, filename)
        target = self._safe_join(session_id, stored)
        if target is None:
            raise ValueError(f"refusing to write attachment outside storage root: {stored!r}")

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._write_sync, target, data)

        # The router uses the same _coerce_filename rules to look up the file,
        # so the public URL must use the sanitised pieces. Each path segment
        # is percent-encoded so spaces/Unicode/punctuation in filenames flow
        # through fetch / <iframe> consistently across browsers.
        sid = quote(_coerce_filename(session_id), safe="")
        aid = quote(attachment_id, safe="")
        name = quote(_coerce_filename(filename), safe="")
        from deeptutor.services.workspace.context import workspace_url

        return workspace_url(f"{_PUBLIC_URL_PREFIX}/{sid}/{aid}/{name}")

    @staticmethod
    def _write_sync(target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        # Write beside the target, then rename, so the static handler never
        # serves half a file. The temporary name is short, because the target's
        # may already use the whole length limit, and unique per write.
        temporary = target.with_name(f".upload-{uuid4().hex[:12]}")
        try:
            temporary.write_bytes(data)
            _atomic_replace(temporary, target)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    async def delete_session(self, session_id: str) -> None:
        loop = asyncio.get_running_loop()
        roots = (self._root, self._legacy_root) if self._legacy_root else (self._root,)
        for root in roots:
            session_dir = LocalDiskAttachmentStore(root)._session_dir(session_id)
            if session_dir.exists() and not session_dir.is_symlink():
                await loop.run_in_executor(None, self._rmtree_sync, session_dir)

    async def delete_attachment(self, session_id: str, attachment_id: str) -> None:
        loop = asyncio.get_running_loop()
        roots = (self._root, self._legacy_root) if self._legacy_root else (self._root,)
        for root in roots:
            session_dir = LocalDiskAttachmentStore(root)._session_dir(session_id)
            if session_dir.exists() and not session_dir.is_symlink():
                await loop.run_in_executor(
                    None, self._delete_attachment_sync, session_dir, attachment_id
                )

    @staticmethod
    def _rmtree_sync(path: Path) -> None:
        try:
            shutil.rmtree(path)
        except OSError as exc:
            logger.warning("failed to clean up attachment dir %s: %s", path, exc)

    @staticmethod
    def _delete_attachment_sync(session_dir: Path, attachment_id: str) -> None:
        prefix = f"{attachment_id}_"
        for entry in session_dir.iterdir():
            if entry.name.startswith(prefix):
                try:
                    entry.unlink()
                except OSError as exc:
                    logger.warning("failed to delete attachment file %s: %s", entry, exc)
        try:
            if session_dir.exists() and not any(session_dir.iterdir()):
                session_dir.rmdir()
        except OSError as exc:
            logger.warning("failed to remove empty attachment dir %s: %s", session_dir, exc)

    def resolve_path(self, *, session_id: str, attachment_id: str, filename: str) -> Path | None:
        found = self._find(session_id, attachment_id, filename)
        if found is None and self._legacy_root is not None:
            legacy = LocalDiskAttachmentStore(self._legacy_root)
            found = legacy._find(session_id, attachment_id, filename)
        return found

    def _find(self, session_id: str, attachment_id: str, filename: str) -> Path | None:
        target = self._safe_join(
            session_id, self._stored_filename(session_id, attachment_id, filename)
        )
        if target is not None and target.is_file():
            return target
        # Moving the workspace changes how far a long name was shortened. The
        # attachment ID still names one upload, so the file is found by it.
        session_dir = self._session_dir(session_id)
        if target is None or not attachment_id or session_dir.is_symlink():
            return None
        suffix = target.suffix.lower()
        prefix = f"{attachment_id}_"
        try:
            entries = [
                entry
                for entry in session_dir.iterdir()
                if entry.name.startswith(prefix) and entry.suffix.lower() == suffix
            ]
        except OSError:
            return None
        if len(entries) != 1 or not _was_shortened(entries[0].name, prefix, filename):
            return None
        found = self._safe_join(session_id, entries[0].name)
        return found if found is not None and found.is_file() else None

    async def materialize_session(self, session_id: str) -> None:
        """Move earlier uploads into the selected workspace before tool discovery."""
        if self._legacy_root is None:
            return
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._materialize_session_sync, session_id)

    def _materialize_session_sync(self, session_id: str) -> None:
        legacy = LocalDiskAttachmentStore(self._legacy_root)
        source_dir = legacy._session_dir(session_id)
        if not source_dir.is_dir() or source_dir.is_symlink():
            return
        destination_dir = self._session_dir(session_id)
        for source in source_dir.iterdir():
            if source.is_symlink() or not source.is_file():
                continue
            destination = self._safe_join(session_id, source.name)
            if destination is None or destination.exists():
                continue
            destination_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
        try:
            source_dir.rmdir()
        except OSError:
            pass

    def materialize_all_sessions(self) -> None:
        """Bring legacy uploads into this workspace before data migration."""
        if self._legacy_root is None or not self._legacy_root.is_dir():
            return
        for entry in self._legacy_root.iterdir():
            if entry.is_dir() and not entry.is_symlink():
                self._materialize_session_sync(entry.name)


_stores: dict[tuple[str, str], AttachmentStore] = {}


def get_attachment_store() -> AttachmentStore:
    """Return the process-wide :class:`AttachmentStore`.

    Today this is always a :class:`LocalDiskAttachmentStore`; future S3/MinIO
    backends can be selected here based on an env var.
    """
    root = _attachment_root()
    legacy_root = _legacy_attachment_root()
    key = (str(root), str(legacy_root))
    if key not in _stores:
        _stores[key] = LocalDiskAttachmentStore(root=root, legacy_root=legacy_root)
    return _stores[key]


def parse_attachment_url(url: str) -> tuple[str, str, str] | None:
    """``(session_id, attachment_id, filename)`` of an attachment-store URL."""
    path = urlparse(url or "").path
    prefix = next((p for p in _READABLE_URL_PREFIXES if path.startswith(f"{p}/")), None)
    if prefix is None:
        return None
    parts = path[len(prefix) + 1 :].split("/")
    if len(parts) != 3:
        return None
    session_id, attachment_id, filename = (unquote(part) for part in parts)
    return session_id, attachment_id, filename


def read_attachment(url: str) -> bytes | None:
    """The stored bytes behind an attachment-store URL, or ``None``.

    This is the one place that turns such a URL into bytes. It never fetches an
    external address: that would be network access on behalf of a message.
    """
    parts = parse_attachment_url(url)
    if parts is None:
        return None
    session_id, attachment_id, filename = parts
    try:
        # Through the package, which is where callers and tests replace the store.
        from deeptutor.services import storage

        resolve = getattr(storage.get_attachment_store(), "resolve_path", None)
        if resolve is None:
            return None
        target = resolve(session_id=session_id, attachment_id=attachment_id, filename=filename)
        return Path(target).read_bytes() if target else None
    except Exception as exc:
        logger.warning("failed to read attachment %s: %s", url, exc)
        return None


def attachment_workspace_root() -> Path | None:
    """The workspace folder that holds new uploads, or ``None`` for a custom directory."""
    from deeptutor.services.workspace.context import current_workspace_id, get_workspace_scope

    override = str(load_system_settings().get("chat_attachment_dir") or "").strip()
    if override and not current_workspace_id():
        return None
    scope = get_workspace_scope()
    if scope is not None and scope.workspace_id:
        return scope.content_root
    from deeptutor.services.workspace import get_content_workspace_service

    return get_content_workspace_service().general_binding().root


def _attachment_root() -> Path:
    content_root = attachment_workspace_root()
    if content_root is None:
        override = str(load_system_settings().get("chat_attachment_dir") or "").strip()
        return Path(override).expanduser().resolve()
    from deeptutor.services.workspace.models import WorkspaceError

    directory = content_root
    for component in _VISIBLE_SUBPATH:
        directory = directory / component
        if directory.is_symlink():
            raise WorkspaceError("Chat attachment directories cannot be symbolic links.")
    return directory.resolve()


def _legacy_attachment_root() -> Path:
    return get_path_service().get_user_root().joinpath(*_LEGACY_SUBPATH).resolve()


def reset_attachment_store() -> None:
    """Reset the singleton — only meant for tests."""
    _stores.clear()
