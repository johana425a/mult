"""Helpers for writing files that hold secrets."""

from __future__ import annotations

import contextlib
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
import re
from typing import Any

logger = logging.getLogger(__name__)

SECRET_FILE_MODE = 0o600
SECRET_DIR_MODE = 0o700

# What the settings call a key. A header that the learner adds often is one too.
_KEY_NAME = re.compile(
    r"(?i)(?:^|[_-])(?:api[_-]?key|(?:api[_-]?)?token|(?:client[_-]?)?secret(?:[_-]?key)?|password)$"
    r"|^extra_headers$"
)
# The ending that the portal's settings use, and that the move from an earlier
# installation carries over.
_SEALED = "_protected"
# The settings documents whose readers open sealed values. The move from an
# earlier installation seals the keys in these; it leaves behind the keys of
# every other document, because nothing there could open them.
SEALED_DOCUMENTS = frozenset({
    "credentials.v1.json",  # the ChatGPT sign-in
    "document_parsing.json",
    "ima.json",
    "integrations.json",
    "lightrag_server.json",
    "mineru.json",  # the earlier name of document_parsing.json
    "model_catalog.json",
    "pageindex.json",
    "settings_draft.json",
})


def ensure_private_directory(path: Path) -> Path:
    """Create *path* and keep it accessible only to its owner when possible."""
    path.mkdir(parents=True, exist_ok=True, mode=SECRET_DIR_MODE)
    with contextlib.suppress(OSError):
        path.chmod(SECRET_DIR_MODE)
    return path


def ensure_private_file(path: Path) -> Path:
    """Tighten an existing file to owner-only access when the OS supports it."""
    with contextlib.suppress(OSError):
        path.chmod(SECRET_FILE_MODE)
    return path


def write_secret_text(path: Path, text: str) -> None:
    """Write *text* to *path*, readable only by the owner.

    The mode is applied at creation rather than by a later ``chmod``, which
    would leave the contents world-readable in between.
    """
    ensure_private_directory(path.parent)

    # O_CREAT does not apply the mode to an existing file, so a leftover from an
    # interrupted run must be replaced rather than truncated.
    with contextlib.suppress(FileNotFoundError):
        path.unlink()

    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, SECRET_FILE_MODE)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
    except BaseException:
        with contextlib.suppress(OSError):
            path.unlink()
        raise


def _protect(text: str, *, decrypt: bool = False) -> str:
    # The portal owns the protection of its keys with the Windows account.
    from portal.storage import protect

    return protect(text, decrypt=decrypt)


@lru_cache(maxsize=1)
def _can_seal() -> bool:
    """Whether this process can open again what it seals. Tried before a key depends on it."""
    if os.name != "nt":
        return False
    try:
        return _protect(_protect("probe"), decrypt=True) == "probe"
    except Exception:
        logger.warning("Windows cannot protect keys here; they stay readable.", exc_info=True)
        return False


@lru_cache(maxsize=256)
def _open(sealed: str) -> str:
    return _protect(sealed, decrypt=True)


@lru_cache(maxsize=256)
def _report_unopened(key: str, sealed: str) -> None:
    """Say it once: the settings are read many times in every turn."""
    logger.warning("The saved %s belongs to another Windows account or computer.", key)


def seal(document: Any) -> Any:
    """Return a settings document as it may lie on the disk.

    Windows ignores the file modes above: another account of the computer, a
    backup or a copied folder would give the learner's keys away. So
    ``api_key`` is empty in the file, and ``api_key_protected`` holds a value
    that only the signed-in Windows account can open. Without Windows the
    document stays as it is. A document without a readable key comes back equal.
    """
    if not _can_seal():
        return document
    if isinstance(document, list):
        return [seal(item) for item in document]
    if not isinstance(document, dict):
        return document
    result = {}
    for name, value in document.items():
        if name.endswith(_SEALED) and document.get(name.removesuffix(_SEALED)):
            continue  # A new key replaces one that could not be opened.
        if value and isinstance(value, (str, list, dict)) and _KEY_NAME.search(name):
            result[name] = type(value)()
            result[name + _SEALED] = _protect(json.dumps(value))
        else:
            result[name] = seal(value)
    return result


def unseal(document: Any) -> Any:
    """Return a settings document of the disk as the application uses it.

    A value that this account cannot open stays sealed and its key stays empty:
    the learner is asked for the key, and a file that comes back to its own
    account works again.
    """
    if isinstance(document, list):
        return [unseal(item) for item in document]
    if not isinstance(document, dict):
        return document
    result = {name: unseal(value) for name, value in document.items()}
    for name in document:
        key = name.removesuffix(_SEALED)
        if key == name or not _KEY_NAME.search(key):
            continue
        if not result.get(key):
            try:
                result[key] = json.loads(_open(result[name]))
            except Exception:
                _report_unopened(key, str(result[name]))
                continue
        del result[name]
    return result


def keep_unopened(document: Any, loaded: Any) -> Any:
    """Return *document* with the values that stayed sealed in *loaded*, its unsealed original.

    What normalizes a settings document knows no sealed names and drops them.
    Written back like that, a key that this account cannot open would be gone
    for good, although nobody replaced it.
    """
    if not isinstance(document, dict) or not isinstance(loaded, dict):
        return document
    result = dict(document)
    for name, value in loaded.items():
        key = name.removesuffix(_SEALED)
        if key != name and _KEY_NAME.search(key):
            if not result.get(key):
                result[name] = value
        elif name in result:
            result[name] = keep_unopened(result[name], value)
    return result
