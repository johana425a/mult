"""Which workspace a folder is, wherever it lies now.

The conversations of a workspace lie in its own folder and name the workspace.
A folder that the learner renamed, moved or plugged in under another drive
letter is therefore still the same workspace, also on another computer.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote

_WORKSPACE_ID = re.compile(r"ws_[0-9a-f]{32}")
_NEWEST_OWNER = """
    SELECT json_extract(preferences_json, '$.workspace_id') AS owner FROM sessions
    WHERE json_valid(preferences_json) AND owner != '' ORDER BY updated_at DESC LIMIT 1
"""


def folder_name(path: Path | str) -> str:
    """The name under which the page offers a folder; for a whole drive its letter."""
    return re.split(r"[\\/]", str(path).rstrip("\\/"))[-1]


def carried_workspace_id(root: Path) -> str:
    """The workspace that the conversations in *root* belong to, or nothing."""
    database = root / ".deeptutor" / "data" / "user" / "chat_history.db"
    try:
        if not database.is_file() or database.resolve() != root.resolve() / database.relative_to(root):
            return ""
        location = quote(database.as_posix())
        location = location if location.startswith("/") else f"/{location}"
        with closing(sqlite3.connect(f"file://{location}?mode=ro", uri=True, timeout=5)) as conn:
            row = conn.execute(_NEWEST_OWNER).fetchone()
    except (OSError, ValueError, sqlite3.Error):
        return ""
    owner = row[0] if row else ""
    return owner if isinstance(owner, str) and _WORKSPACE_ID.fullmatch(owner) else ""
