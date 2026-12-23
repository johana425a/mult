"""Safe extraction of user-uploaded ZIP archives.

A naive ``ZipFile.extractall`` is unsafe for untrusted uploads: it is
vulnerable to *Zip Slip* (path traversal via ``../`` or absolute member
names), *zip bombs* (tiny archives that decompress to fill the disk), and it
happily writes any file type. This module extracts members one at a time and
puts each through the same ``DocumentValidator`` gate as a direct upload:

* the content goes to a numbered file, so no name from the archive is ever
  used as a path here; the name is cleaned and handed to the caller with its
  folders, which are what tells ``第一章/课件.pdf`` from ``第二章/课件.pdf``;
* per-entry uncompressed size, cumulative size, entry count and compression
  ratio are all bounded to defeat zip bombs;
* what the operating system or an open Office program left in the folder is
  passed over, and every other member that is not taken is named with the
  reason, so that nobody has to compare the archive with the knowledge base.

The extractor is deliberately decoupled from the upload router so it can be
unit-tested in isolation and reused by any ingestion path.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO
import zipfile
import zlib

from deeptutor.utils.archive_names import member_names
from deeptutor.utils.document_validator import DocumentValidator

# Why a member was left out. The interface has words for each.
UNSUPPORTED = "unsupported"
NESTED = "nested_archive"
UNSAFE = "unsafe_path"
LOCKED = "password"
DAMAGED = "damaged"

_ENCRYPTED_MARK = 0x1


class ArchiveTooLargeError(ValueError):
    """Raised when an archive exceeds the configured extraction limits."""


@dataclass(frozen=True)
class ZipExtractionLimits:
    """Bounds applied while extracting an archive.

    Defaults are intentionally conservative and reuse the upload size cap so a
    zip cannot smuggle in more data than a direct upload would allow.
    """

    max_total_bytes: int = DocumentValidator.MAX_FILE_SIZE
    max_entry_bytes: int = DocumentValidator.MAX_FILE_SIZE
    max_entries: int = 1000
    max_compression_ratio: float = 200.0


@dataclass(frozen=True)
class ZipMember:
    """One document taken out of an archive."""

    name: str
    """Where it belongs, such as ``第一章/课件.pdf``. Safe as a path below a folder."""
    path: Path
    """Where its content is now."""


@dataclass
class ZipExtractionResult:
    """Outcome of an extraction: the documents, and what was left out and why."""

    extracted: list[ZipMember] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)


def safe_extract_zip(
    archive_file: str | Path | BinaryIO,
    work_dir: str | Path,
    *,
    allowed_extensions: set[str],
    limits: ZipExtractionLimits | None = None,
) -> ZipExtractionResult:
    """Take the documents out of an archive.

    Args:
        archive_file: The ``.zip`` archive, as a path or an open file.
        work_dir: An existing folder for the content. The caller deletes it.
        allowed_extensions: Extensions a member may have to be extracted.
            ``.zip`` is always excluded to prevent nested-archive recursion.
        limits: Optional size/count bounds; sensible defaults are used.

    Raises:
        ArchiveTooLargeError: If the archive trips a zip-bomb guard.
        zipfile.BadZipFile: If the file is not a valid zip archive.
    """
    limits = limits or ZipExtractionLimits()
    # Never extract nested archives — they are an unbounded-recursion vector.
    extract_extensions = {ext.lower() for ext in allowed_extensions if ext.lower() != ".zip"}

    result = ZipExtractionResult()
    total_bytes = 0

    with zipfile.ZipFile(archive_file) as archive:
        infos = archive.infolist()
        names = [name.replace("\\", "/") for name in member_names(infos)]
        members = [
            (info, name)
            for info, name in zip(infos, names, strict=True)
            if not name.endswith("/")
        ]
        if len(members) > limits.max_entries:
            raise ArchiveTooLargeError(
                f"Archive has too many entries: {len(members)} > {limits.max_entries}"
            )

        for number, (info, member) in enumerate(members):
            if DocumentValidator.left_by_a_program(member):
                continue
            folder, _, basename = member.rpartition("/")
            if basename.lower().endswith(".zip"):
                result.skipped.append((member, NESTED))
                continue
            # Validate + sanitize using the same gate as direct uploads. The
            # size comes after it: a film among the slides is only left out.
            try:
                name = DocumentValidator.validate_upload_safety(
                    basename, None, allowed_extensions=extract_extensions
                )
            except ValueError:
                result.skipped.append((member, UNSUPPORTED))
                continue

            # Zip-bomb guards evaluated against the archive's own metadata
            # *before* writing a single byte.
            if info.file_size > limits.max_entry_bytes:
                raise ArchiveTooLargeError(
                    f"Zip entry too large: {member} ({info.file_size} bytes)"
                )
            if info.compress_size > 0:
                ratio = info.file_size / info.compress_size
                if ratio > limits.max_compression_ratio:
                    raise ArchiveTooLargeError(
                        f"Suspicious compression ratio for {member}: {ratio:.0f}x"
                    )
            if total_bytes + info.file_size > limits.max_total_bytes:
                raise ArchiveTooLargeError(
                    f"Archive exceeds total size limit of {limits.max_total_bytes} bytes"
                )

            try:
                folder = DocumentValidator.sanitize_relative_dir(folder)
            except ValueError:
                result.skipped.append((member, UNSAFE))
                continue
            if info.flag_bits & _ENCRYPTED_MARK:
                result.skipped.append((member, LOCKED))
                continue

            destination = Path(work_dir) / str(number)
            try:
                written = _extract_member(archive, info, destination)
            except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError):
                destination.unlink(missing_ok=True)
                result.skipped.append((member, DAMAGED))
                continue
            if written > info.file_size:
                # Decompressed more than the header declared → treat as a bomb.
                raise ArchiveTooLargeError(
                    f"Zip entry decompressed past its declared size: {member}"
                )

            total_bytes += written
            result.extracted.append(ZipMember(f"{folder}/{name}" if folder else name, destination))

    return result


def _extract_member(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    destination: Path,
    chunk_size: int = 1 << 16,
) -> int:
    """Stream a single member to ``destination``, one chunk past its declared size at most.

    Returns the number of bytes written.
    """
    written = 0
    with archive.open(info) as source, open(destination, "xb") as sink:
        while written <= info.file_size and (chunk := source.read(chunk_size)):
            written += len(chunk)
            sink.write(chunk)
    return written
