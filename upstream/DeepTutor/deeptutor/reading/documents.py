"""A document becomes a material of the reading library: uploaded, or fetched from an address."""

from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import uuid

from deeptutor.reading.catalog_store import ReadingCatalogStore
from deeptutor.reading.layout_upgrade import upgrade_layout
from deeptutor.reading.models import MaterialManifest, ReadingError
from deeptutor.reading.store import ReadingStore
from deeptutor.services.file_io import _atomic_replace


def ingest_document(store: ReadingStore, source: Path, *, filename: str) -> MaterialManifest:
    """Take *source* into the library. It may be gone as soon as this returns.

    A durable job must never depend on a temporary file. Content-addressed
    originals stay in this user's Reading store, so a repeated import reuses
    the exact source and resumes cached work.
    """
    from scripts.storage_paths import assert_plain_path

    source_hash = _digest(source)
    directory = assert_plain_path(store.root / ".document-sources" / source_hash)
    directory.mkdir(parents=True, exist_ok=True)
    retained = assert_plain_path(directory / source.name)
    if not retained.is_file() or _digest(retained) != source_hash:
        temporary = directory / (uuid.uuid4().hex + ".upload")
        try:
            shutil.copyfile(source, temporary)
            if _digest(temporary) != source_hash:
                raise ReadingError("The uploaded material has changed. Upload it again.")
            _atomic_replace(temporary, retained)
        finally:
            temporary.unlink(missing_ok=True)
    manifest = store.ingest(retained, filename=filename)
    if upgrade_layout(store, manifest.material_id):
        manifest = store.manifest(manifest.material_id)
    return manifest


def title_of_its_own(
    catalog: ReadingCatalogStore, manifest: MaterialManifest, filename: str
) -> str:
    """A title that tells a material from the others over the same content."""
    title = Path(filename).stem if filename != manifest.filename else manifest.title
    taken = {
        row.title for row in catalog.list_materials() if row.content_id == manifest.material_id
    }
    if title not in taken:
        return title
    number = 2
    while f"{title} ({number})" in taken:
        number += 1
    return f"{title} ({number})"


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


__all__ = ["ingest_document", "title_of_its_own"]
