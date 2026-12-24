"""Apply friendly defaults once to a fresh DeepSteam installation.

Runs entirely locally using upstream settings/catalog services. It neither
starts servers nor exports model credentials. Later launches preserve choices.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deeptutor_runtime as runtime


# Reply languages DeepTutor accepts besides en/zh/zh-tw (core/response_languages.py).
_REPLY_LANGUAGES = ("ja", "ko", "es", "fr", "de", "ru", "pt", "it", "ar", "pl", "uk", "ms")
_WINDOWS_LANGUAGE_NAMES = {
    "chinese": "zh", "english": "en", "japanese": "ja", "korean": "ko", "spanish": "es",
    "french": "fr", "german": "de", "russian": "ru", "portuguese": "pt", "italian": "it",
    "arabic": "ar", "polish": "pl", "ukrainian": "uk", "malay": "ms",
}


def system_languages() -> tuple[str, str]:
    """Interface and reply language for a first run, taken from the OS language.

    The interface ships in Chinese and English, so Chinese systems get the
    Chinese interface and every other system gets English. Replies use the
    system language whenever DeepTutor supports it, otherwise English.
    """
    import locale

    tag = ""
    try:
        import ctypes

        tag = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")
    except Exception:
        pass
    if not tag:
        try:
            tag = locale.getlocale()[0] or ""
        except Exception:
            tag = ""
    tag = tag.replace("-", "_").lower()
    base = tag.split("_")[0]
    base = _WINDOWS_LANGUAGE_NAMES.get(base.split(" ")[0].split("(")[0], base)
    if base == "zh":
        traditional = any(part in tag for part in ("_tw", "_hk", "_mo", "hant", "traditional"))
        return "zh", "zh-tw" if traditional else "zh"
    return "en", base if base in _REPLY_LANGUAGES else "en"


def relocated_content_path(value: object, previous: Path, current: Path) -> str | None:
    """Map one absolute path beneath our old content root, never free text."""
    if not isinstance(value, str):
        return None
    path = Path(value)
    if not path.is_absolute():
        return None
    try:
        relative = path.relative_to(previous)
    except ValueError:
        return None
    if ".." in relative.parts:
        raise ValueError("Owned workspace path contains traversal")
    return str(current / relative)


def rebind_workspace(catalog, marker: dict) -> bool:
    """After an installation folder is moved, keep its workspace identity.

    The marker identifies the installer-owned root. Catalog paths for native
    system/general/private-chat registrations below that root follow the same
    copy while all IDs, credentials, unrelated registrations and free text are
    preserved. Nothing is copied or removed from the old location here.
    """
    previous = marker.get("workspace_path")
    workspace_id = marker.get("workspace_id")
    current = str(runtime.CONTENT.resolve())
    if not previous or not workspace_id or previous == current:
        return False
    if not Path(previous).as_posix().replace("\\", "/").lower().endswith("/data/deeptutor"):
        raise ValueError("Existing DeepSteam workspace marker has an unexpected content path")
    previous_root, current_root = Path(previous), runtime.CONTENT.resolve()
    if not previous_root.is_absolute():
        raise ValueError("Existing DeepSteam workspace marker must have an absolute content path")
    with catalog._catalog_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        record = conn.execute("SELECT payload FROM workspaces WHERE id=?", (workspace_id,)).fetchone()
        row = json.loads(record[0]) if record else None
        if not row or row.get("kind") != "workspace" or row.get("path") != previous:
            raise ValueError("DeepSteam workspace registration does not match its relocation marker")
        for identity, raw in conn.execute("SELECT id,payload FROM workspaces").fetchall():
            saved = json.loads(raw)
            replacement = relocated_content_path(saved.get("path"), previous_root, current_root)
            if replacement is None:
                continue
            old_path = saved["path"]
            saved["path"] = replacement
            saved["previous_paths"] = [*saved.get("previous_paths", []), old_path]
            conn.execute("UPDATE workspaces SET payload=? WHERE id=?", (json.dumps(saved, ensure_ascii=False), identity))
        # Upstream's optional managed-root override is an exact JSON path.
        # It may be absent in older catalogs; never modify migration/history.
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata'").fetchone():
            record = conn.execute("SELECT value FROM metadata WHERE key='root'").fetchone()
            if record:
                replacement = relocated_content_path(json.loads(record[0]), previous_root, current_root)
                if replacement:
                    conn.execute("UPDATE metadata SET value=? WHERE key='root'", (json.dumps(replacement),))
    marker["workspace_path"] = current
    return True


def release_first_run_reply_language(saved: dict) -> bool:
    """Tell an earlier first run's reply language from one the learner picked.

    It was stored as if it had been chosen, so replies kept the system language
    after the interface was switched. A value that still equals what the first
    run wrote was never touched. This is decided once per installation.
    """
    from deeptutor.services.settings.interface_settings import (
        REPLY_LANGUAGE_IS_DEFAULT, get_ui_settings, update_ui_settings)

    if saved.get("reply_language_released") or not saved.get("response_language"):
        return False
    saved["reply_language_released"] = True
    current = get_ui_settings()
    if current.get("response_language") == saved["response_language"]:
        update_ui_settings({REPLY_LANGUAGE_IS_DEFAULT: True})
        if current.get("language") != saved.get("language"):
            # The interface was switched already: let replies catch up with it.
            update_ui_settings({"language": current["language"]})
    return True


def read_marker(marker: Path, catalog) -> dict | None:
    """What the first run wrote down, or ``None`` before the first run.

    A marker that was cut off, as by a full disk, kept the app from ever
    starting again. What it says about the workspace is in the catalog too.
    """
    from deeptutor.services.file_io import read_text

    try:
        saved = json.loads(read_text(marker))
        if isinstance(saved, dict) and saved:
            return saved
    except FileNotFoundError:
        return None
    except ValueError:
        pass
    current = str(runtime.CONTENT.resolve())
    with catalog._catalog_connection() as conn:
        rows = [json.loads(raw) for (raw,) in conn.execute("SELECT payload FROM workspaces").fetchall()]
    # The content folder of this installation, or of the place it was moved from.
    ours = [row for row in rows if row.get("kind") == "workspace"
            and str(row.get("path", "")).replace("\\", "/").lower().endswith("/data/deeptutor")]
    row = next((row for row in ours if row["path"] == current), ours[0] if len(ours) == 1 else None)
    if row:
        workspace_id, path = row["workspace_id"], row["path"]
    else:
        made = catalog.create_workspace("DeepSteam", path=str(runtime.CONTENT))
        workspace_id, path = made["workspace_id"], made["path"]
    return {"initialized": True, "version": 1, "restored": True, "reply_language_released": True,
            "workspace_id": workspace_id, "workspace_name": "DeepSteam", "workspace_path": path}


def initialize() -> dict:
    marker = runtime.HOME / ".deepsteam-defaults-v1.json"
    runtime.initialize()
    from deeptutor.services.file_io import atomic_write_json
    from deeptutor.services.settings.interface_settings import (
        REPLY_LANGUAGE_IS_DEFAULT, update_ui_settings)
    from deeptutor.services.workspace import get_content_workspace_service
    from integration.local_qwen_defaults import retire_native_local_model

    migration = retire_native_local_model()
    catalog = get_content_workspace_service()
    saved = read_marker(marker, catalog)
    if saved is not None:
        restored = saved.pop("restored", False)
        relocated = rebind_workspace(catalog, saved)
        released = release_first_run_reply_language(saved)
        if relocated or released or restored:
            atomic_write_json(marker, saved)
        return {"initialized": False, "reason": "Existing DeepSteam preferences preserved",
                "workspace_relocated": relocated, "workspace_id": saved.get("workspace_id"),
                "model_migration": migration}

    # This service patches only the supplied UI fields, leaving other settings
    # such as API providers and optional tools to DeepTutor's own defaults.
    interface_language, reply_language = system_languages()
    update_ui_settings({"theme": "dark", "language": interface_language,
                        "response_language": reply_language, REPLY_LANGUAGE_IS_DEFAULT: True})
    # create_workspace reuses the registered identity for an existing folder.
    # No SQLite internals or generated workspace IDs are written here.
    workspace = catalog.create_workspace("DeepSteam", path=str(runtime.CONTENT))
    result = {"initialized": True, "version": 1, "theme": "dark",
              "language": interface_language, "response_language": reply_language,
              "reply_language_released": True,
              "workspace_id": workspace["workspace_id"],
              "workspace_name": workspace["display_name"],
              "workspace_path": workspace["path"], "model_migration": migration}
    atomic_write_json(marker, result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.parse_args()
    print(json.dumps(initialize(), ensure_ascii=False, indent=2))
