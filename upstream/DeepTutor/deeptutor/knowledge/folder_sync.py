"""Which copy of a document a linked folder may update (ADR 0137)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile

from deeptutor.knowledge.failures import LINKED_CONFLICT, LINKED_UNSUPPORTED, KnowledgeBaseFailure
from deeptutor.knowledge.staging import content_hash, stage_source
from deeptutor.services.file_io import _atomic_replace, atomic_write_json, read_text
from deeptutor.services.rag.file_routing import FileTypeRouter

logger = logging.getLogger(__name__)


class LinkedCopyConflict(KnowledgeBaseFailure):
    def __init__(self, relative: str, *, unsupported: bool = False):
        super().__init__(
            LINKED_UNSUPPORTED if unsupported else LINKED_CONFLICT,
            code="linked_replace_unsupported" if unsupported else "linked_copy_conflict",
            retryable=False,
        )
        self.file = relative


def _below(root: Path, name: str) -> Path:
    """Do not let an old order, a symlink or a saved mapping escape its tree."""
    path = root / name
    if not name or Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError("Invalid linked document path.")
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError("Linked document is outside its folder.")
    return path


def _folder(metadata: dict, folder_id: str) -> dict:
    for folder in metadata.get("linked_folders", []):
        if folder["id"] == folder_id:
            return folder
    raise ValueError("Linked folder not found.")


def follow_raw(metadata: dict, source: str, target: str | None) -> None:
    """A moved copy stays linked. A future upload at a deleted path is independent."""
    for folder in metadata.get("linked_folders", []):
        copies = folder.get("synced_files")
        if not copies:
            continue
        for path, saved in list(copies.items()):
            if not isinstance(saved, dict):
                continue
            raw = saved["raw"]
            if raw == source or raw.startswith(source + "/"):
                if target is None:
                    del copies[path]
                else:
                    saved["raw"] = target + raw.removeprefix(source)
        folder["file_count"] = len(copies)


def indexed_content_matches(kb_dir: Path) -> bool:
    """A matching embedding model alone cannot prove that raw/ is up to date."""
    try:
        hashes = json.loads(read_text(kb_dir / "metadata.json")).get("file_hashes")
    except (OSError, ValueError):
        return False
    raw = kb_dir.resolve() / "raw"
    files = FileTypeRouter.collect_supported_files(raw, recursive=True)
    if not hashes or len(files) != len(hashes):
        return False
    return all(
        path.resolve() == path and hashes.get(path.relative_to(raw).as_posix()) == content_hash(path)
        for path in files
    )


@dataclass(frozen=True)
class Revision:
    """Read the candidate in isolation, retaining the permanent citation path."""

    home: Path
    candidate: Path
    target: Path
    prior_hash: str
    digest: str

    def publish(self, kb_dir: Path, publish_index: Callable[[], None]) -> None:
        """Called only under the indexing lock, after verifying the candidate index."""
        from deeptutor.services.rag.pipelines.llamaindex.source_changes import replacing

        raw = kb_dir.resolve() / "raw"
        relative = self.target.relative_to(raw).as_posix()
        _below(raw, relative)
        if content_hash(self.candidate) != self.digest:
            raise RuntimeError("Linked file changed while indexing.")
        # A rollback copy lives outside the disposable staging directory. A
        # persistent OS lock preventing restoration must not destroy it.
        with NamedTemporaryFile(dir=kb_dir, prefix=".previous-", delete=False) as file:
            backup = Path(file.name)
        keep = False
        try:
            shutil.copy2(self.target, backup)
            if content_hash(backup) != self.prior_hash:
                raise RuntimeError("Linked copy changed while indexing.")
            with replacing(kb_dir, relative):
                _atomic_replace(self.candidate, self.target)
                try:
                    publish_index()
                except BaseException:
                    keep = True
                    _atomic_replace(backup, self.target)
                    raise
        finally:
            if not keep:
                try:
                    backup.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not clean up previous linked copy", exc_info=True)

        # Coverage is keyed by the relative path and checked against the
        # document hash. Preserve the new report along with the new source.
        report = Path("visual_assets/coverage") / (sha256(relative.encode()).hexdigest() + ".json")
        if (self.home / report).is_file():
            try:
                dest = _below(kb_dir.resolve(), report.as_posix())
                dest.parent.mkdir(parents=True, exist_ok=True)
                _atomic_replace(self.home / report, dest)
            except (OSError, ValueError):
                logger.warning("Could not update visual coverage", exc_info=True)


class FolderSync:
    """One scheduled folder import. A receipt describes the bytes actually indexed."""

    def __init__(self, kb_dir: Path, folder_id: str):
        self.kb_dir = kb_dir.resolve()
        self.raw = self.kb_dir / "raw"
        self.metadata = self.kb_dir / "metadata.json"
        data = json.loads(read_text(self.metadata))
        self.folder_id = folder_id
        folder = _folder(data, folder_id)
        self.root = Path(folder["path"])
        if (
            not self.root.is_dir()
            or self.root.resolve() != self.root
            or self.raw.resolve() != self.raw
        ):
            raise OSError("The linked folder is unavailable.")
        # Readers, including another source in this same folder, have a stake
        # in a shared copy even if only its original importer wrote it.
        self.references: dict[Path, set[tuple[str, str]]] = {}
        self.owned: set[Path] = set()
        for other in data["linked_folders"]:
            for key, saved in other.get("synced_files", {}).items():
                if isinstance(saved, dict):
                    raw = Path(saved["raw"])
                    if saved.get("owned"):
                        self.owned.add(raw)
                else:
                    try:
                        raw = Path(key).relative_to(other["path"])
                    except ValueError:
                        continue
                self.references.setdefault(raw, set()).add((other["id"], key))
        self.saved = folder.get("synced_files", {})
        self.indexed = data.get("file_hashes", {})
        self.by_hash = {digest: raw for raw, digest in self.indexed.items()}
        self.receipts: dict[Path, tuple[str, dict]] = {}
        self.revisions: dict[Path, Revision] = {}

    def changes(self) -> dict:
        new = []
        modified = []
        for path in FileTypeRouter.collect_linked_files(self.root):
            if path.resolve() != path:
                continue
            previous = self.saved.get(str(path))
            if previous is None:
                new.append(str(path))
            elif not isinstance(previous, dict) or not self._current(previous, path):
                modified.append(str(path))
        return {
            "new_files": sorted(new),
            "modified_files": sorted(modified),
            "has_changes": bool(new or modified),
            "new_count": len(new),
            "modified_count": len(modified),
        }

    def _current(self, saved: dict, source: Path) -> bool:
        raw = saved["raw"]
        target = _below(self.raw, raw)
        return (
            self.indexed.get(raw) == saved["sha256"]
            and target.is_file()
            and content_hash(source) == saved["sha256"] == content_hash(target)
        )

    def _prior(self, source: str, relative: str, digest: str) -> dict | None:
        old = self.saved.get(source)
        if isinstance(old, dict):
            raw = Path(old["raw"])
            if old.get("legacy_shared") and digest != old["sha256"]:
                raise LinkedCopyConflict(old["raw"])
            shared = self.references.get(raw, set()) - {(self.folder_id, source)}
            return old if not shared and old.get("owned") else None
        if not old:
            return None
        # Legacy receipts stored a timestamp, not a destination. In particular
        # the numbered siblings might be older syncs OR independent uploads.
        # Never silently pick the newest one and leave conflicting text active.
        target = _below(self.raw, relative)
        if not target.parent.is_dir():
            return None
        family = re.compile(
            re.escape(target.stem) + r"(?: \([0-9]+\))?" + re.escape(target.suffix),
            re.IGNORECASE,
        )
        candidates = [
            item for item in target.parent.iterdir() if family.fullmatch(item.name) and item.is_file()
        ]
        if not candidates:
            return None
        if len(candidates) != 1:
            raise LinkedCopyConflict(relative)
        candidate = candidates[0]
        raw = candidate.relative_to(self.raw).as_posix()
        if (
            candidate.resolve() != candidate
            or self.indexed.get(raw) != digest
            or content_hash(candidate) != digest
        ):
            raise LinkedCopyConflict(relative)
        if datetime.fromtimestamp(candidate.stat().st_mtime).isoformat() != old:
            return None  # Reuse by content, without claiming an independent upload.
        shared = self.references.get(Path(raw), set()) - {(self.folder_id, source)}
        return None if shared else {"raw": raw, "sha256": digest}

    def stage(self, files: list[str], root: str, home: Path, *, replace: bool) -> list[Path]:
        """New documents keep the normal collision rule. Revisions never use a sibling."""
        if Path(root) != self.root:
            raise ValueError("Linked folder changed before indexing.")
        pending = []
        changing: dict[Path, set[tuple[str, str]]] = {}
        for name in files:
            relative = Path(name).relative_to(self.root).as_posix()
            source = _below(self.root, relative)
            digest = content_hash(source)
            old = self.saved.get(name)
            if isinstance(old, dict) and old.get("owned") and digest != old["sha256"]:
                changing.setdefault(Path(old["raw"]), set()).add((self.folder_id, name))
            prior = self._prior(name, relative, digest)
            target = _below(self.raw, prior["raw"] if prior else relative)
            pending.append((name, source, digest, prior, target))

        for raw, writers in changing.items():
            if len(writers) > 1 and not (self.references[raw] - writers):
                # Otherwise every writer could split off and leave the
                # unclaimed previous copy in search, or retire it too early.
                raise LinkedCopyConflict(raw.as_posix())
        staged = []
        for name, source, digest, prior, target in pending:
            if prior and target.is_file():
                current = content_hash(target)
                if current not in (prior["sha256"], digest):
                    raise LinkedCopyConflict(prior["raw"])
                owned = True
                if current != digest:
                    if not replace:
                        raise LinkedCopyConflict(prior["raw"], unsupported=True)
                    candidate, _ = stage_source(source, home / "raw" / prior["raw"])
                    self.revisions[target] = Revision(home, candidate, target, current, digest)
            elif (
                not prior
                and (existing := self.by_hash.get(digest))
                and (shared := _below(self.raw, existing)).is_file()
                and content_hash(shared) == digest
            ):
                # Sharing a byte-identical existing upload grants no right to
                # replace it when the linked source later changes.
                target, owned = shared, Path(existing) in self.owned
            else:
                target, copied = stage_source(source, target, source_hash=digest)
                owned = copied or target.relative_to(self.raw).as_posix() not in self.indexed

            raw = target.relative_to(self.raw).as_posix()
            if target.resolve() != target:
                raise LinkedCopyConflict(raw)
            revision = self.revisions.get(target)
            if target in self.receipts and (revision or self.indexed.get(raw) != digest):
                raise LinkedCopyConflict(raw)
            if content_hash(revision.candidate if revision else target) != digest:
                raise RuntimeError("Linked file changed while copying.")
            receipt = {"raw": raw, "sha256": digest, "owned": owned}
            if isinstance(self.saved.get(name), str) and not owned:
                receipt["legacy_shared"] = True
            self.receipts[target] = (name, receipt)
            if not revision and self.indexed.get(raw) == digest:
                self.confirm(target)
            else:
                staged.append(target)
        return staged

    def confirm(self, target: Path) -> None:
        """Persist the link and indexed hash together, only for a successful item."""
        name, receipt = self.receipts[target]
        if content_hash(target) != receipt["sha256"]:
            raise RuntimeError("Linked copy changed while indexing.")
        data = json.loads(read_text(self.metadata))
        folder = _folder(data, self.folder_id)
        if Path(folder["path"]) != self.root:
            raise ValueError("Linked folder changed while indexing.")
        copies = folder.setdefault("synced_files", {})
        old = copies.get(name)
        if isinstance(old, dict) and old.get("owned") and old["raw"] != receipt["raw"]:
            # A borrower from an earlier build is still linked to the old
            # bytes. Let it update its own copy after the other owner splits.
            for linked in data["linked_folders"]:
                for ref in linked.get("synced_files", {}).values():
                    if (
                        isinstance(ref, dict)
                        and ref["raw"] == old["raw"]
                        and ref["sha256"] == old["sha256"]
                    ):
                        ref["owned"] = True
                        ref.pop("legacy_shared", None)
        copies[name] = receipt
        folder["file_count"] = len(copies)
        data.setdefault("file_hashes", {})[receipt["raw"]] = receipt["sha256"]
        atomic_write_json(self.metadata, data)

    def finish(self) -> None:
        data = json.loads(read_text(self.metadata))
        folder = _folder(data, self.folder_id)
        folder["last_sync"] = datetime.now().isoformat()
        atomic_write_json(self.metadata, data)
