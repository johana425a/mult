"""What one upload puts into a knowledge base, and how it is taken back.

Files, a picked folder and the members of an archive all go through one rule:
nothing that is there is replaced, and nothing that was sent is left out without
a word. An upload that fails takes back its own files and no others.
"""

from __future__ import annotations

from contextlib import suppress
import errno
from pathlib import Path
import tempfile
from typing import BinaryIO
import zipfile

from deeptutor.knowledge.staging import store_document
from deeptutor.services.rag.factory import (
    LIGHTRAG_PROVIDER,
    PAGEINDEX_OSS_PROVIDER,
    PAGEINDEX_PROVIDER,
)
from deeptutor.utils.archive_extractor import (
    LOCKED,
    ArchiveTooLargeError,
    safe_extract_zip,
)

# Engines that know a document by its file name alone, whatever its folder. Two
# files of one name are one document to them, and the second one is dropped.
_KNOWN_BY_NAME = frozenset({LIGHTRAG_PROVIDER, PAGEINDEX_PROVIDER, PAGEINDEX_OSS_PROVIDER})
# How a path is refused that is too long for this computer or that cannot stand
# beside another one. Windows calls a path that is too long "not found".
_NOT_A_PATH = frozenset(
    {errno.ENAMETOOLONG, errno.ENOENT, errno.ENOTDIR, errno.EEXIST, errno.EINVAL}
)
PATH_TOO_LONG = "path_too_long"
NAMES_TOO_LONG = (
    "The names of these files are too long for this computer. Shorten them, then try again."
)


class UploadRefused(ValueError):
    """An upload that cannot be used. The interface translates its sentence."""


class UploadBatch:
    """The documents of one upload on their way into ``raw/``."""

    def __init__(self, raw_dir: Path, provider: str) -> None:
        self.raw_dir = Path(raw_dir)
        self.duplicates: list[str] = []
        self.renamed: list[dict[str, str]] = []
        self.rejected: list[dict[str, str]] = []
        # Each document, and whether this upload wrote it or found it there.
        self._documents: dict[Path, bool] = {}
        self._folders: list[Path] = []
        self._names_are_unique = provider in _KNOWN_BY_NAME
        self._names: set[str] = set()
        if self._names_are_unique:
            self._names = {path.name.casefold() for path in self.raw_dir.rglob("*")}

    @property
    def paths(self) -> list[str]:
        """Every document of the upload, for the index.

        One that was there already is among them: an earlier run may have
        failed before it was indexed.
        """
        return [str(path) for path in self._documents]

    @property
    def files(self) -> list[str]:
        """The new files, relative to ``raw/``."""
        return [self._relative(path) for path, written in self._documents.items() if written]

    @property
    def report(self) -> dict[str, list]:
        """What became of the files that are not simply stored under their name."""
        return {
            "duplicates": self.duplicates,
            "renamed": self.renamed,
            "rejected": self.rejected,
        }

    def add(self, source: BinaryIO, name: str) -> None:
        """Store one document as ``name``, a path below ``raw/`` that was cleaned."""
        file_name = name.rpartition("/")[2]
        # A document at the top is worth more than one that is missing.
        for place in dict.fromkeys((name, file_name)):
            folders = len(self._folders)
            try:
                path, written = self._store(source, place)
                break
            except OSError as exc:
                self._remove_folders(folders)
                if exc.errno not in _NOT_A_PATH:
                    raise
        else:
            self.rejected.append({"file": name, "reason": PATH_TOO_LONG})
            return
        if path in self._documents:
            return
        self._documents[path] = written
        stored = self._relative(path)
        if not written:
            self.duplicates.append(stored)
            return
        if self._names_are_unique:
            self._names.add(path.name.casefold())
        if path.name != file_name:
            self.renamed.append({"path": stored, "conflicts_with": name})

    def add_archive(
        self, archive: BinaryIO, title: str, folder: str, allowed_extensions: set[str]
    ) -> None:
        """Store the documents of a ZIP archive with the folders they have in it."""
        with tempfile.TemporaryDirectory(prefix="kb-zip-", ignore_cleanup_errors=True) as work:
            try:
                result = safe_extract_zip(archive, work, allowed_extensions=allowed_extensions)
            except ArchiveTooLargeError as exc:
                raise UploadRefused(
                    f'"{title}" is too large to unpack here. '
                    "Unpack it and upload its files in several parts."
                ) from exc
            except (zipfile.BadZipFile, UnicodeDecodeError) as exc:
                raise UploadRefused(f'"{title}" is not a ZIP archive, or it is damaged.') from exc
            if not result.extracted:
                if any(reason == LOCKED for _, reason in result.skipped):
                    raise UploadRefused(
                        f'"{title}" is protected by a password. Unpack it and upload its files.'
                    )
                raise UploadRefused(f'"{title}" holds no file that a knowledge base can read.')
            self.rejected += [{"file": name, "reason": why} for name, why in result.skipped]
            for member in result.extracted:
                with open(member.path, "rb") as content:
                    self.add(content, f"{folder}/{member.name}" if folder else member.name)

    def undo(self) -> None:
        """Remove what this upload wrote, and nothing that it only found."""
        for path, written in self._documents.items():
            if written:
                # One that a virus scanner holds open does not keep the others.
                with suppress(OSError):
                    path.unlink()
        self._remove_folders(0)

    def _remove_folders(self, first: int) -> None:
        for folder in reversed(self._folders[first:]):
            # Not empty: another upload has put something into it.
            with suppress(OSError):
                folder.rmdir()
        del self._folders[first:]

    def _store(self, source: BinaryIO, name: str) -> tuple[Path, bool]:
        wanted = self.raw_dir / name
        self._make_folder(wanted.parent)
        path, written = store_document(source, wanted, taken_names=self._names)
        # Windows opens Week1 for week1. The index and the list of files use the
        # name on the disk.
        real, top = path.resolve(), self.raw_dir.resolve()
        return (self.raw_dir / real.relative_to(top) if top in real.parents else path), written

    def _make_folder(self, folder: Path) -> None:
        missing = []
        while not folder.exists():
            missing.append(folder)
            folder = folder.parent
        for path in reversed(missing):
            path.mkdir(exist_ok=True)
            self._folders.append(path)

    def _relative(self, path: Path) -> str:
        return path.relative_to(self.raw_dir).as_posix()
