"""Carry a learner's data from an earlier DeepSteam installation into this one.

Since r11.7 a new version installs beside an older one instead of over it.
This module is the single owner of the one-time move of learning records,
review state, chats, workspaces, classroom data and settings from that older
installation into the new one, on the new installation's first launch.

Rules this module keeps:

* The older installation is only read. Nothing there is opened by SQLite,
  renamed, rewritten or deleted; files are copied byte for byte.
* It runs only while every DeepSteam service is stopped, and only into a
  destination that has not been used yet. A used destination is never
  overwritten: the move is skipped and recorded.
* Every item is copied into a staging folder first, checked, adjusted there
  (paths below the old folder, SQLite write-ahead logs), and only then renamed
  into place. A journal records each step, so an interrupted move resumes
  and a finished one is never repeated.
* Once the services have started, nothing is moved any more: what the learner
  wrote in the new version stays. The desktop leaves a note for that when it
  starts them although the move did not finish (``STARTED_NOTE``).
* One file that cannot be read or one damaged database does not keep the rest
  of its folder behind. It is left out or copied as it is, and reported.
* A file that another program holds, or a full disk, postpones the move: the
  desktop says so and does not start the services. This goes for the files of
  the older version and for the copies here, which a virus scanner may have open.
  A file that stays locked is treated as unreadable after a few tries, so that
  the app always opens.
* Only one move runs at a time, also after the desktop itself was killed.
* No key arrives as plain text. The keys in the settings that this version
  seals for the Windows account (ADR 0091) are sealed on the way. Other
  plain-text credentials, such as tokens for MCP servers, are not copied; the
  learner enters them again. Values that DPAPI already protects are copied as
  they are, after checking that this account can open them; values it cannot
  open are dropped.
* Per-installation process files, locks and tokens are never copied.

Two phases share one journal (``data/.previous-install/journal.json``):

``profile``  the desktop window's own Chromium profile. The desktop runs it
             synchronously before Electron opens that profile.
``data``     everything the local services use. The desktop runs it before it
             starts the services, while the startup screen says what happens.

Command line (used by the desktop; prints one JSON object per line)::

    python -I -B previous_install_migration.py profile [--source DIR]
    python -I -B previous_install_migration.py data
    python -I -B previous_install_migration.py status
"""
from __future__ import annotations

import argparse
import errno
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import stat
import sys
import time
from typing import Callable, Iterable
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime_lifecycle import operation_lock  # noqa: E402
from storage_paths import select_storage  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
JOURNAL_VERSION = 1
WORK_FOLDER = Path("data") / ".previous-install"
# Written by desktop/previous-install.cjs when the services start before the
# move has finished.
STARTED_NOTE = "services-started"
# How often a locked file may postpone the move, and how long each try waits for
# it (a virus scanner lets go within seconds, an open app does not). Leaving one
# file behind is a small loss; for the learning records and chats themselves the
# learner gets more tries to close whatever holds them.
POSTPONED_AT_MOST = 2
RECORDS_POSTPONED_AT_MOST = 6
# The window's own files have two tries: before the window shows, and when the
# app has started itself once more for them. The second one is the last.
PROFILE_POSTPONED_AT_MOST = 1
LOCKED_WAIT_SECONDS = 5.0
SERVICE_PORTS = (3791, 3792, 3793, 3794, 3795, 3796, 8011)
MARKER = ".deepsteam-installed"
REGISTRY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
FINAL_STATES = {"done", "partial", "none", "skipped"}

# key, relative path, phase, and whether the path is below the state root
# ("state") or the program folder ("program"). Files and folders alike.
ITEMS = (
    ("desktop-session", "cache/desktop-session", "profile", "state"),
    ("desktop-local-state", "runtime/desktop-profile/Local State", "profile", "state"),
    ("desktop-preferences", "runtime/desktop-profile/desktop-preferences.json", "profile", "state"),
    ("learning-records", "data/learning.sqlite3", "data", "state"),
    ("materials", "data/materials", "data", "state"),
    ("uploads", "data/uploads", "data", "state"),
    ("learning-content", "data/deeptutor", "data", "state"),
    ("classrooms", "data/openmaic", "data", "state"),
    ("learning-settings", "runtime/deeptutor-home", "data", "state"),
    ("workspace-agent", "runtime/harness-state", "data", "state"),
    ("classroom-server", "runtime/openmaic-standalone/data", "data", "state"),
    ("extensions", "extensions", "data", "program"),
)

PROFILE_ITEMS = {key for key, _relative, phase, _base in ITEMS if phase == "profile"}

# Signs that the destination has already been used, and the item each belongs
# to. Before the first service start none of these exist: the installer only
# prepares default settings.
MARKER_ITEMS = {
    "learning-records": "data/learning.sqlite3",
    "learning-content": "data/deeptutor/.deeptutor/data/user/chat_history.db",
}
DATA_MARKERS = tuple(MARKER_ITEMS.values())
USED_MARKERS = (*DATA_MARKERS, "runtime/desktop-profile/desktop-preferences.json")

# Folders of the learner and of extensions move whole. There "cache", "x.lock" or
# "runtime.json" is somebody's file: many Node packages have a folder "cache".
WHOLE_ITEMS = {"materials", "uploads", "learning-content", "classrooms", "extensions"}
# Never copied from the other items: rebuilt caches, process records, locks and
# per-install tokens.
SKIP_NAMES = {
    "cache", "code cache", "gpucache", "dawncache", "dawngraphitecache", "dawnwebgpucache",
    "grshadercache", "shadercache", "crashpad", "blob_storage_tmp",
    "lockfile", "singletonlock", "singletoncookie", "singletonsocket",
    "control-token", "control-token.new", "desktop-ui-token", "desktop-ui-token.new",
    "launch.lock", "postmaster.pid", "process.json", "runtime.json",
}
SKIP_SUFFIXES = (".lock", "-process.json", ".pid", ".tmp")
SKIP_RELATIVE = {"service worker/cachestorage", "service worker/scriptcache"}
# Items whose own top-level files are process state, not learner data.
SKIP_ITEM_FILES = {"workspace-agent": {"runtime.json", "control-token", "desktop-ui-token", "launch.lock"}}

# The workspace catalog and its marker are rebound by initialize_deepsteam on
# the first backend start (one owner for that relocation); leave them as is.
REBOUND_BY_BACKEND = {
    "data/user/.runtime/workspaces.sqlite3",
    ".deepsteam-defaults-v1.json",
}

SECRET_KEY = re.compile(r"(?i)(?:^|[_-])(?:api[_-]?key|apikey|api[_-]?token|access[_-]?token|refresh[_-]?token|secret[_-]?key|client[_-]?secret|password|token|secret)$")
SQLITE_HEADER = b"SQLite format 3\x00"
UNUSABLE_DATABASE = {sqlite3.SQLITE_ERROR, sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}
HELD_DATABASE = {sqlite3.SQLITE_IOERR, sqlite3.SQLITE_BUSY, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY}


# ---------------------------------------------------------------- small tools

def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def longpath(path: Path) -> Path:
    path = Path(path)
    if os.name == "nt" and path.is_absolute() and not str(path).startswith("\\\\?\\"):
        return Path("\\\\?\\" + str(path))
    return path


def emit(**event) -> None:
    try:
        print(json.dumps(event, ensure_ascii=False), flush=True)
    except (OSError, ValueError):
        pass


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    for attempt in range(20):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.1)


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def is_link(path: Path) -> bool:
    try:
        info = os.lstat(longpath(path))
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def remove_owned(path: Path, owner: Path) -> None:
    """Delete only a path inside this module's own work folder."""
    path, owner = Path(path), Path(owner)
    if path == owner or owner not in path.parents:
        raise ValueError("Refusing to delete outside the migration work folder")
    target = longpath(path)
    if is_link(path):
        os.unlink(target)
    elif target.is_dir():
        shutil.rmtree(target, onexc=_remove_read_only)
    elif target.exists():
        os.unlink(target)


def _remove_read_only(action, path, error) -> None:
    """Windows deletes a read-only file only after the mark is taken off."""
    if not isinstance(error, PermissionError):
        raise error
    os.chmod(path, stat.S_IWRITE)
    action(path)


def rename(source: Path, target: Path) -> None:
    """Rename on one volume. Windows refuses it while anything below the folder
    is open, and a virus scanner opens every file that was just copied, so
    retry for a minute before giving up."""
    for attempt in range(300):
        try:
            os.replace(longpath(source), longpath(target))
            return
        except PermissionError:
            if attempt == 299:
                raise
            time.sleep(0.2)


def spellings(path: Path) -> set[str]:
    """The ways one folder may have been written down: as given, fully
    resolved, and (on Windows) as an 8.3 short name such as RUNNER~1."""
    names = {str(path)}
    try:
        names.add(str(Path(path).resolve()))
    except OSError:
        pass
    if os.name == "nt":
        try:
            import ctypes
            buffer = ctypes.create_unicode_buffer(32768)
            for name in list(names):
                if ctypes.windll.kernel32.GetShortPathNameW(name, buffer, len(buffer)):
                    names.add(buffer.value)
                if ctypes.windll.kernel32.GetLongPathNameW(name, buffer, len(buffer)):
                    names.add(buffer.value)
        except (OSError, AttributeError):
            pass
    return names


def same_path(left: Path, right: Path) -> bool:
    try:
        return os.path.normcase(str(Path(left).resolve())) == os.path.normcase(str(Path(right).resolve()))
    except OSError:
        return False


def version_key(version: str) -> tuple:
    """'2026.12.21-r11.7' -> (2026, 12, 21, 11, 7). Unknown parts sort first."""
    match = re.match(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})", version or "")
    date = tuple(int(part) for part in match.groups()) if match else (0, 0, 0)
    release = re.search(r"-r(\d+)(?:\.(\d+))?(?:\.(\d+))?", version or "")
    numbers = tuple(int(part or 0) for part in release.groups()) if release else (0, 0, 0)
    return date + numbers


def marker_version(root: Path) -> str | None:
    try:
        first = (Path(root) / MARKER).read_text(encoding="utf-8-sig").splitlines()[0].strip()
    except (OSError, IndexError, UnicodeError):
        return None
    return first[len("DeepSteam "):].strip() if first.startswith("DeepSteam ") else None


def services_stopped(ports: Iterable[int] = SERVICE_PORTS) -> bool:
    for port in ports:
        with socket.socket() as probe:
            probe.settimeout(0.1)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return False
    return True


def desktop_alive(state_root: Path) -> bool:
    """An older desktop window that is still open keeps its profile locked."""
    try:
        import psutil
    except ImportError:
        return False
    folder = Path(state_root) / "runtime" / "desktop-claims"
    try:
        claims = [item.stem for item in folder.glob("*.json")]
    except OSError:
        return False
    for claim in claims:
        try:
            pid, started_ms = (int(part) for part in claim.split("-", 1))
            created = psutil.Process(pid).create_time()
        except (ValueError, psutil.NoSuchProcess):
            continue
        except psutil.AccessDenied:
            return True
        if -2 <= started_ms / 1000 - created <= 600:
            return True
    return False


# ---------------------------------------------------------- DPAPI (Windows)

def dpapi_can_open(value: str) -> bool:
    """True when this Windows account can decrypt a base64 DPAPI blob."""
    if os.name != "nt":
        return True
    import base64
    import ctypes

    class Blob(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        return False
    buffer = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    if not crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        return False
    # Wipe the plain value at once; only the answer matters here.
    ctypes.memset(result.data, 0, result.length)
    kernel32.LocalFree(result.data)
    return True


# ------------------------------------------------------- finding the source

def registered_installs() -> list[Path]:
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []
    found = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY_PATH) as parent:
            index = 0
            while True:
                try:
                    name = winreg.EnumKey(parent, index)
                except OSError:
                    break
                index += 1
                if not name.startswith("DeepSteam-"):
                    continue
                try:
                    with winreg.OpenKey(parent, name) as key:
                        location = winreg.QueryValueEx(key, "InstallLocation")[0]
                except OSError:
                    continue
                if isinstance(location, str) and location:
                    found.append(Path(location))
    except OSError:
        return found
    return found


def nearby_installs(program_root: Path) -> list[Path]:
    """Folders next to this one, and the installer's two default places."""
    places = {program_root.parent}
    local = os.environ.get("LOCALAPPDATA")
    if local:
        places.add(Path(local) / "Programs")
    if os.name == "nt" and Path("D:\\").exists():
        places.add(Path("D:\\"))
    found = []
    for place in places:
        try:
            for entry in place.iterdir():
                if entry.name.lower().startswith("deepsteam") and entry.is_dir():
                    found.append(entry)
        except OSError:
            continue
    return found


def last_activity(state_root: Path) -> float:
    latest = 0.0
    for relative in (*USED_MARKERS, "data/learning.sqlite3-wal",
                     "data/deeptutor/.deeptutor/data/user/chat_history.db-wal",
                     "data/deeptutor/.deeptutor/data/user/workspace/learning/mastery/mastery.sqlite3"):
        try:
            latest = max(latest, (state_root / relative).stat().st_mtime)
        except OSError:
            continue
    return latest


def describe_source(root: Path, current_version: str) -> dict | None:
    version = marker_version(root)
    if not version:
        return None
    if version_key(version) > version_key(current_version):
        return None  # data written by a newer version may not open here
    try:
        storage = select_storage(root)
    except (OSError, ValueError):
        return None
    activity = last_activity(storage.state_root)
    if not activity:
        return None
    return {"program_root": str(storage.program_root), "state_root": str(storage.state_root),
            "version": version, "last_activity": activity}


def find_source(program_root: Path, current_version: str, explicit: Path | None = None) -> dict | None:
    candidates = [explicit] if explicit else [*registered_installs(), *nearby_installs(program_root)]
    seen, best = set(), None
    for candidate in candidates:
        try:
            candidate = Path(candidate).resolve()
        except OSError:
            continue
        key = os.path.normcase(str(candidate))
        if key in seen or same_path(candidate, program_root):
            continue
        seen.add(key)
        described = describe_source(candidate, current_version)
        if described and (best is None or described["last_activity"] > best["last_activity"]):
            best = described
    return best


# ---------------------------------------------------------- path rewriting

class PathMap:
    """Exact absolute paths below an old item folder move to the new one.

    Only a string that *is* such a path changes; prose that mentions a path
    stays as written. Windows rules: either separator, any letter case.
    """

    def __init__(self, pairs: Iterable[tuple[str, str]]):
        self.pairs = []
        for old, new in pairs:
            old = str(old).replace("/", "\\").rstrip("\\")
            self.pairs.append((old.lower(), str(new).replace("/", "\\").rstrip("\\")))
        self.pairs.sort(key=lambda pair: -len(pair[0]))
        needles = set()
        for old, _new in self.pairs:
            needles.update({old, old.replace("\\", "/"), old.replace("\\", "\\\\")})
        self.needles = tuple(needles)

    def mentions(self, text: str) -> bool:
        lowered = text.lower()
        return any(needle in lowered for needle in self.needles)

    def path(self, value: str) -> str | None:
        if not isinstance(value, str) or len(value) < 3:
            return None
        normalized = value.replace("/", "\\")
        lowered = normalized.lower()
        for old, new in self.pairs:
            if lowered == old or lowered.startswith(old + "\\"):
                result = new + normalized[len(old):]
                return result.replace("\\", "/") if "/" in value and "\\" not in value else result
        return None

    def walk(self, value):
        """Return (new value, changed) for decoded JSON."""
        if isinstance(value, str):
            moved = self.path(value)
            return (moved, True) if moved is not None else (value, False)
        if isinstance(value, list):
            changed = False
            items = []
            for item in value:
                item, did = self.walk(item)
                items.append(item)
                changed = changed or did
            return items, changed
        if isinstance(value, dict):
            changed = False
            result = {}
            for key, item in value.items():
                moved_key = self.path(key) if isinstance(key, str) else None
                item, did = self.walk(item)
                result[moved_key if moved_key is not None else key] = item
                changed = changed or did or moved_key is not None
            return result, changed
        return value, False

    def text(self, value: str) -> str | None:
        """A stored text value: a bare path, or a JSON document holding paths."""
        if not value or not self.mentions(value):
            return None
        moved = self.path(value)
        if moved is not None:
            return moved
        stripped = value.lstrip()
        if stripped[:1] in "{[":
            try:
                decoded = json.loads(value)
            except ValueError:
                return None
            decoded, changed = self.walk(decoded)
            if changed:
                return json.dumps(decoded, ensure_ascii=False)
        return None


def seal_keys(name: str, value):
    """The document as this version stores it: its keys sealed for the Windows account."""
    for folder in (ROOT, ROOT / "upstream" / "DeepTutor"):
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
    try:
        from deeptutor.utils.secret_files import SEALED_DOCUMENTS, seal
        return seal(value) if name in SEALED_DOCUMENTS else value
    except Exception:  # noqa: BLE001
        return value  # What stays readable here is left behind like any other plain key.


def strip_secrets(value, found: list, trail: str = ""):
    """Blank plain-text credentials; DPAPI-protected and reference values stay."""
    if isinstance(value, dict):
        if value.get("managed_by") == "deepsteam-harness":
            # The desktop connection's catalog entry holds a per-route guard
            # that pairs it with the saved (DPAPI-protected) connection; it is
            # not a model key and must stay as it is.
            return value
        result = {}
        for key, item in value.items():
            if (isinstance(key, str) and isinstance(item, str) and item.strip()
                    and SECRET_KEY.search(key) and not key.lower().endswith(("_protected", "_ref", "_set"))):
                found.append(f"{trail}{key}")
                result[key] = ""
            else:
                result[key] = strip_secrets(item, found, f"{trail}{key}.")
        return result
    if isinstance(value, list):
        return [strip_secrets(item, found, trail) for item in value]
    return value


# ----------------------------------------------------------------- copying

def disk_full(error: Exception) -> bool:
    return (getattr(error, "errno", None) == errno.ENOSPC or getattr(error, "winerror", None) == 112
            or getattr(error, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_FULL)


def held_open(error: Exception) -> bool:
    """Whether another program, such as a virus scanner, had one of the copies open.

    Windows refuses to rename a folder while a file in it is open (5). SQLite
    waits 1.4 seconds for its own files and then says "disk I/O error".
    """
    if isinstance(error, PermissionError):
        return (getattr(error, "winerror", None) in (5, 32, 33)
                or bool(error.filename) and in_use(Path(error.filename)))
    return getattr(error, "sqlite_errorcode", 0) & 0xFF in HELD_DATABASE


class Interrupted(Exception):
    """The older installation changed or locked a file during the copy."""


class Unreadable(Exception):
    """One file of the older installation cannot be read by anybody."""


def postponed_at_most(item: str) -> int:
    if item in PROFILE_ITEMS:
        return PROFILE_POSTPONED_AT_MOST
    return RECORDS_POSTPONED_AT_MOST if item in MARKER_ITEMS else POSTPONED_AT_MOST


def skipped(item: str, relative: str) -> bool:
    if item in WHOLE_ITEMS:
        return False
    lowered = relative.replace("\\", "/").lower()
    name = lowered.rsplit("/", 1)[-1]
    if name in SKIP_NAMES or name.endswith(SKIP_SUFFIXES):
        return True
    if lowered in SKIP_ITEM_FILES.get(item, ()):
        return True
    return any(lowered == prefix or lowered.startswith(prefix + "/") for prefix in SKIP_RELATIVE)


def measure(source: Path, item: str) -> tuple[int, int]:
    """Bytes and files that would be copied for one item."""
    source = longpath(source)
    if source.is_file():
        total = source.stat().st_size
        for suffix in ("-wal", "-shm"):
            sibling = Path(str(source) + suffix)
            if sibling.is_file():
                total += sibling.stat().st_size
        return total, 1
    total = files = 0
    for folder, directories, names in os.walk(source):
        relative_folder = os.path.relpath(folder, source)
        directories[:] = [name for name in directories
                          if not is_link(Path(folder) / name)
                          and not skipped(item, os.path.normpath(os.path.join(relative_folder, name)))]
        for name in names:
            if skipped(item, os.path.normpath(os.path.join(relative_folder, name))) or is_link(Path(folder) / name):
                continue
            try:
                total += os.stat(os.path.join(folder, name)).st_size
                files += 1
            except OSError:
                continue
    return total, files


def in_use(path: Path) -> bool:
    """Whether another program holds this file that Python could not open.

    ``open()`` says only "permission denied" (errno 13) in both cases; Windows
    itself tells a sharing or lock violation from missing rights.
    """
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    # Read access, shared with everybody, only if the file exists.
    handle = kernel32.CreateFileW(str(longpath(path)), 0x80000000, 7, None, 3, 0, None)
    if handle != wintypes.HANDLE(-1).value:
        kernel32.CloseHandle(handle)
        return True  # it was held a moment ago
    return ctypes.get_last_error() in (32, 33)


def copy_file(source: Path, target: Path, progress: Callable[[int], None], postpone: bool = True) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    held = Interrupted if postpone else Unreadable
    deadline = time.monotonic() + LOCKED_WAIT_SECONDS
    while True:
        try:
            reader = open(longpath(source), "rb")
            break
        except OSError as error:
            if not (isinstance(error, PermissionError) and in_use(source)):
                raise Unreadable(source.name) from error
            if time.monotonic() >= deadline:
                raise held(source.name) from error
            time.sleep(0.25)
    with reader, open(longpath(target), "wb") as writer:
        while True:
            try:
                chunk = reader.read(4 * 1024 * 1024)
            except PermissionError as error:  # it is open, so a part of it is locked
                raise held(source.name) from error
            except OSError as error:
                raise Unreadable(source.name) from error
            if not chunk:
                break
            writer.write(chunk)
            progress(len(chunk))
        writer.flush()
        os.fsync(writer.fileno())
    shutil.copystat(longpath(source), longpath(target), follow_symlinks=False)
    # A read-only copy could be neither adjusted nor deleted on Windows.
    os.chmod(longpath(target), os.stat(longpath(target)).st_mode | stat.S_IWRITE)
    if os.stat(longpath(source)).st_size != os.stat(longpath(target)).st_size:
        raise held(source.name)


def copy_item(item: str, source: Path, target: Path, progress: Callable[[int], None], left_out: list,
              postponed: int = 0) -> int:
    """Byte copy into ``target`` (which must not exist). Returns files copied.

    Files and folders that cannot be read go to ``left_out``. An item is not
    moved without the database that it is about. A locked file raises
    ``Interrupted`` until the item was ``postponed`` often enough.
    """
    if is_link(source):
        return 0
    if longpath(source).is_file():
        postpone = postponed < postponed_at_most(item)
        target.mkdir(parents=True)
        copy_file(source, target / source.name, progress, postpone)
        for suffix in ("-wal", "-shm"):
            sibling = Path(str(source) + suffix)
            if longpath(sibling).is_file():
                copy_file(sibling, target / sibling.name, progress, postpone)
        return 1
    needed = MARKER_ITEMS.get(item, "").removeprefix(next(row[1] for row in ITEMS if row[0] == item) + "/")

    def required(relative: str) -> bool:
        name = relative.replace("\\", "/").removesuffix("-wal")
        return name == "." or (needed + "/").startswith(name + "/")

    def leave_out(relative: str, error: Exception) -> None:
        if required(relative):
            raise error
        left_out.append(relative)

    count = 0
    target.mkdir(parents=True)
    for folder, directories, names in os.walk(longpath(source), onerror=lambda error: leave_out(
            os.path.relpath(error.filename, longpath(source)), error)):
        relative_folder = os.path.relpath(folder, longpath(source))
        directories[:] = [name for name in directories
                          if not is_link(Path(folder) / name)
                          and not skipped(item, os.path.normpath(os.path.join(relative_folder, name)))]
        for name in names:
            relative = os.path.normpath(os.path.join(relative_folder, name))
            if skipped(item, relative) or is_link(Path(folder) / name):
                continue
            at_most = POSTPONED_AT_MOST if item in MARKER_ITEMS and not required(relative) else postponed_at_most(item)
            try:
                copy_file(Path(folder) / name, target / relative, progress, postponed < at_most)
            except Unreadable as error:
                leave_out(relative, error)
                if longpath(target / relative).exists():
                    os.unlink(longpath(target / relative))
                continue
            count += 1
        for name in directories:
            (target / os.path.normpath(os.path.join(relative_folder, name))).mkdir(parents=True, exist_ok=True)
    return count


# ------------------------------------------------- adjusting the staged copy

def sqlite_files(folder: Path) -> list[Path]:
    found = []
    for current, _directories, names in os.walk(longpath(folder)):
        for name in names:
            if name.endswith(("-wal", "-shm", "-journal")):
                continue
            path = Path(current) / name
            try:
                with open(path, "rb") as stream:
                    if stream.read(16) == SQLITE_HEADER:
                        found.append(path)
            except OSError:
                continue
    return found


def quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def adjust_sqlite(path: Path, paths: PathMap, credentials: dict) -> int:
    """Fold the write-ahead log into the staged copy and move owned paths."""
    changed = 0
    name = str(path)
    if name.startswith("\\\\?\\") and len(name) < 250:
        name = name[4:]  # SQLite opens ordinary paths most reliably
    db = sqlite3.connect(name, timeout=30)
    try:
        db.execute("PRAGMA busy_timeout=30000")
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        if str(mode).lower() == "wal":
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        schema = db.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
        tables = [name for name, _sql in schema]
        # Full-text indexes and their shadow tables are left to their owners:
        # writing to them directly would break the index.
        virtual = [name for name, sql in schema if (sql or "").lstrip().upper().startswith("CREATE VIRTUAL")]
        needles = paths.needles if paths.pairs else ()
        for table in tables:
            if (table == "harness_secrets" or table in virtual
                    or any(table.startswith(owner + "_") for owner in virtual) or not needles):
                continue
            try:
                columns = [row[1] for row in db.execute(f"PRAGMA table_info({quoted(table)})")]
            except sqlite3.DatabaseError:
                continue
            if not _has_rowid(db, table):
                continue
            for column in columns:
                found = " OR ".join(f"instr(lower({quoted(column)}), ?) > 0" for _needle in needles)
                rows = db.execute(f"SELECT rowid, {quoted(column)} FROM {quoted(table)} "
                                  f"WHERE typeof({quoted(column)})='text' AND ({found})", needles).fetchall()
                for rowid, value in rows:
                    moved = paths.text(value)
                    if moved is not None and moved != value:
                        db.execute(f"UPDATE {quoted(table)} SET {quoted(column)}=? WHERE rowid=?", (moved, rowid))
                        changed += 1
        if "harness_secrets" in tables or "settings" in tables:
            check_portal_credentials(db, tables, credentials)
        db.commit()
    finally:
        db.close()
    for suffix in ("-wal", "-shm"):
        sibling = Path(str(path) + suffix)
        try:
            if sibling.exists() and sibling.stat().st_size == 0:
                sibling.unlink()
        except OSError:
            pass
    return changed


def _has_rowid(db, table: str) -> bool:
    try:
        db.execute(f"SELECT rowid FROM {quoted(table)} LIMIT 1").fetchall()
        return True
    except sqlite3.DatabaseError:
        return False


def check_portal_credentials(db, tables: list[str], credentials: dict) -> None:
    """Keep DPAPI values this Windows account can open; drop the rest."""
    can_open = credentials.get("can_open", dpapi_can_open)
    if "settings" in tables:
        row = db.execute("SELECT value FROM settings WHERE id=1").fetchone()
        if row:
            try:
                setting = json.loads(row[0])
            except ValueError:
                setting = None
            if isinstance(setting, dict):
                dropped = False
                for key in ("api_key_protected", "tts_api_key_protected"):
                    if setting.get(key) and not can_open(setting[key]):
                        setting.pop(key)
                        credentials.setdefault("reenter", []).append("settings." + key[:-len("_protected")])
                        dropped = True
                # Plain values never belong here; blank any that slipped in.
                for key in ("api_key", "tts_api_key"):
                    if isinstance(setting.get(key), str) and setting[key]:
                        setting[key] = ""
                        credentials.setdefault("not_copied", []).append("settings." + key)
                        dropped = True
                if dropped:
                    db.execute("UPDATE settings SET value=? WHERE id=1", (json.dumps(setting),))
    if "harness_secrets" in tables:
        unreadable = [ref for ref, value in db.execute("SELECT id, protected FROM harness_secrets")
                      if not can_open(value or "")]
        if unreadable:
            # The saved connection cannot be used by this account: start from
            # the connection screen instead of failing on a missing secret.
            db.execute("DELETE FROM harness_secrets")
            if "harness_state" in tables:
                db.execute("DELETE FROM harness_state WHERE id IN ('current','operation')")
            credentials.setdefault("reenter", []).append("model_connection")


def adjust_json_file(path: Path, paths: PathMap, secrets: list | None, seal: Callable | None = None) -> bool:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return False
    if not raw.strip() or raw.lstrip()[:1] not in "{[":
        return False
    try:
        value = json.loads(raw)
    except ValueError:
        return False
    changed = False
    if paths.mentions(raw):
        value, changed = paths.walk(value)
    if seal is not None:
        sealed = seal(path.name, value)
        changed = changed or sealed != value
        value = sealed
    if secrets is not None:
        found: list = []
        value = strip_secrets(value, found)
        if found:
            secrets.extend(f"{path.name}:{name}" for name in found)
            changed = True
    if changed:
        indent = 2 if "\n" in raw.strip() else None
        text = json.dumps(value, ensure_ascii=False, indent=indent)
        path.write_text(text + ("\n" if raw.endswith("\n") else ""), encoding="utf-8")
    return changed


def adjust_jsonl_file(path: Path, paths: PathMap) -> bool:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    if not paths.mentions(raw):
        return False
    # Not splitlines(): it also ends a line at characters such as U+2028,
    # which texts from PDF files and web pages hold.
    lines, changed = raw.split("\n"), False
    for index, line in enumerate(lines):
        moved = paths.text(line) if line.lstrip()[:1] in "{[" else None
        if moved is not None:
            lines[index], changed = moved, True
    if changed:
        path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return changed


def is_secret_settings(item: str, relative: str) -> bool:
    lowered = relative.replace("\\", "/").lower()
    if item == "learning-settings":
        return "/settings/" in "/" + lowered
    if item == "workspace-agent":
        return lowered.endswith(("mcp-servers.json", "extension-transaction.json"))
    return False


def adjust_item(item: str, staged: Path, paths: PathMap, credentials: dict) -> dict:
    stats = {"paths": 0, "secrets_removed": [], "damaged": 0}
    for database in sqlite_files(staged):
        relative = os.path.relpath(database, longpath(staged)).replace("\\", "/")
        # The backend relocates its own catalog. Still fold the log, so that it
        # opens one complete file.
        rebound = item == "learning-settings" and relative in REBOUND_BY_BACKEND
        try:
            stats["paths"] += adjust_sqlite(database, PathMap(()) if rebound else paths, credentials)
        except sqlite3.DatabaseError as error:
            # Damaged in the older version too, or a learner's own file of a
            # kind this SQLite does not know: it moves as it is. The keys in
            # the learning records must be checked, so those do not.
            if item == "learning-records" or getattr(error, "sqlite_errorcode", 0) & 0xFF not in UNUSABLE_DATABASE:
                raise
            stats["damaged"] += 1
    for current, _directories, names in os.walk(longpath(staged)):
        for name in names:
            path = Path(current) / name
            relative = os.path.relpath(path, longpath(staged)).replace("\\", "/")
            lowered = name.lower()
            if item == "learning-settings" and relative in REBOUND_BY_BACKEND:
                continue
            if lowered.endswith(".json"):
                secrets = stats["secrets_removed"] if is_secret_settings(item, relative) else None
                seal = credentials.get("seal", seal_keys) if item == "learning-settings" else None
                if adjust_json_file(path, paths, secrets, seal):
                    stats["paths"] += 1
            elif lowered.endswith(".jsonl"):
                if adjust_jsonl_file(path, paths):
                    stats["paths"] += 1
            elif lowered == "credentials.dpapi" and item == "workspace-agent":
                try:
                    blob = path.read_text(encoding="ascii").strip()
                except (OSError, UnicodeError):
                    blob = ""
                if blob and not credentials.get("can_open", dpapi_can_open)(blob):
                    path.unlink()
                    credentials.setdefault("reenter", []).append("workspace_agent_grants")
    return stats


# ------------------------------------------------------------- the journal

class Migration:
    def __init__(self, program_root: Path = ROOT, *, ports: Iterable[int] = SERVICE_PORTS,
                 can_open: Callable[[str], bool] | None = None, seal: Callable | None = None,
                 free_space: Callable[[Path], int] | None = None,
                 desktop_check: Callable[[Path], bool] = desktop_alive):
        self.storage = select_storage(Path(program_root))
        self.program_root = self.storage.program_root
        self.state_root = self.storage.state_root
        self.work = self.state_root / WORK_FOLDER
        self.journal_path = self.work / "journal.json"
        self.ports = tuple(ports)
        self.credentials = {name: tool for name, tool in (("can_open", can_open), ("seal", seal)) if tool}
        self.free_space = free_space or (lambda folder: shutil.disk_usage(folder).free)
        self.desktop_check = desktop_check
        self.version = marker_version(self.program_root) or ""

    # journal ------------------------------------------------------------
    def journal(self) -> dict:
        value = read_json(self.journal_path)
        return value if isinstance(value, dict) and value.get("version") == JOURNAL_VERSION else {}

    def save(self, journal: dict) -> None:
        journal["updated_at"] = now()
        write_json(self.journal_path, journal)

    def finish(self, journal: dict, state: str, reason: str | None = None) -> dict:
        journal.update(state=state, finished_at=now())
        if reason:
            journal["reason"] = reason
        self.save(journal)
        # Staging copies and replaced defaults are no longer needed.
        for name in ("staging", "replaced", STARTED_NOTE):
            target = self.work / name
            if longpath(target).exists():
                try:
                    remove_owned(target, self.work)
                except OSError:
                    pass
        return journal

    # checks -------------------------------------------------------------
    def destination_used(self) -> bool:
        return any(longpath(self.state_root / relative).exists() for relative in USED_MARKERS)

    def old_install_busy(self, source: dict) -> bool:
        return not services_stopped(self.ports) or self.desktop_check(Path(source["state_root"]))

    def used_meanwhile(self, journal: dict) -> bool:
        """Whether the services have run since the move stopped.

        The note of the desktop says so. Without it, a database that this move
        has not put there yet does.
        """
        if longpath(self.work / STARTED_NOTE).exists():
            return True
        return any(journal["items"].get(key, {}).get("state", "waiting") in {"waiting", "copying", "staged"}
                   and longpath(self.state_root / relative).exists() for key, relative in MARKER_ITEMS.items())

    # phases -------------------------------------------------------------
    def roots(self, source: dict, base: str) -> tuple[Path, Path]:
        if base == "program":
            return Path(source["program_root"]), self.program_root
        return Path(source["state_root"]), self.state_root

    def plan(self, explicit_source: Path | None = None) -> dict:
        """Decide once whether there is anything to carry over."""
        journal = self.journal()
        if journal.get("state") in FINAL_STATES or journal.get("state") in {"profile_done", "copying"}:
            return journal
        journal = {"version": JOURNAL_VERSION, "state": "pending", "started_at": journal.get("started_at") or now(),
                   "items": journal.get("items") or {}, "target_version": self.version}
        if self.destination_used():
            return self.finish(journal, "skipped", "destination_in_use")
        source = find_source(self.program_root, self.version, explicit_source)
        if not source:
            return self.finish(journal, "none")
        if same_path(source["state_root"], self.state_root):
            return self.finish(journal, "none", "shared_data_folder")
        journal["source"] = {key: source[key] for key in ("program_root", "state_root", "version")}
        if self.old_install_busy(source):
            journal["reason"] = "previous_running"
            self.save(journal)
            return journal
        needed = 0
        for key, relative, _phase, base in ITEMS:
            path = self.roots(source, base)[0] / relative
            if longpath(path).exists() and not is_link(path):
                needed += measure(path, key)[0]
        journal["bytes_total"] = needed
        self.work.mkdir(parents=True, exist_ok=True)
        if self.free_space(self.work) < needed + needed // 10 + 512 * 1024 * 1024:
            journal["reason"] = "not_enough_space"
            self.save(journal)
            return journal
        journal.pop("reason", None)
        journal["state"] = "copying"
        self.save(journal)
        return journal

    def run(self, phase: str, explicit_source: Path | None = None, *, without_profile: bool = False) -> dict:
        journal = self.plan(explicit_source)
        if journal.get("state") in FINAL_STATES or journal.get("state") == "pending":
            return journal  # finished, nothing to do, or deferred (older app open, space short)
        source = journal["source"]
        if phase == "data" and self.used_meanwhile(journal):
            # The new version was used meanwhile: never overwrite that, and
            # name every part that stays in the older one.
            for key, relative, _phase, base in ITEMS:
                entry = journal["items"].setdefault(key, {"state": "waiting"})
                if entry["state"] in {"done", "absent", "failed"}:
                    continue
                source_root, destination_root = self.roots(source, base)
                self.give_up(key, destination_root / relative)
                if longpath(source_root / relative).exists():
                    entry.update(state="failed", error="destination_in_use")
                else:
                    entry.update(state="absent")
            return self.finish(journal, "partial", "destination_in_use")
        if self.old_install_busy(source):
            journal["reason"] = "previous_running"
            self.save(journal)
            return journal
        if phase == "data" and not self._phase_done(journal, "profile"):
            if not without_profile:
                # The window's profile can only be copied before the window
                # opens: the desktop restarts itself once for it.
                journal["reason"] = "profile_pending"
                self.save(journal)
                return journal
            for key, _relative, item_phase, _base in ITEMS:
                entry = journal["items"].setdefault(key, {"state": "waiting"})
                if item_phase == "profile" and entry["state"] not in {"done", "absent", "failed"}:
                    entry.update(state="failed", error="profile_in_use")
        mapping = PathMap(
            (old, str(self.roots(source, base)[1] / relative))
            for _key, relative, _phase, base in ITEMS
            for old in spellings(self.roots(source, base)[0] / relative)
            if longpath(self.roots(source, base)[0] / relative).exists())
        done_bytes = [sum(entry.get("bytes", 0) for entry in journal["items"].values() if entry.get("state") == "done")]
        total = journal.get("bytes_total") or 0
        last = [0.0]

        def progress(count: int) -> None:
            done_bytes[0] += count
            moment = time.monotonic()
            if moment - last[0] >= 0.5:
                last[0] = moment
                emit(event="progress", done=min(done_bytes[0], total), total=total)

        for key, relative, item_phase, base in ITEMS:
            if item_phase != phase:
                continue
            entry = journal["items"].setdefault(key, {"state": "waiting"})
            if entry["state"] in {"done", "absent", "failed"}:
                continue
            source_root, destination_root = self.roots(source, base)
            try:
                self.move_item(journal, key, source_root / relative, destination_root / relative, mapping, progress)
            except Exception as error:  # noqa: BLE001 - never stop the app start
                if entry["state"] == "done":
                    raise  # it is in place, only the journal could not be written: the next try sees that
                self.give_up(key, destination_root / relative)
                if disk_full(error):
                    entry.update(state="waiting")
                    journal["reason"] = "not_enough_space"
                    self.save(journal)
                    return journal
                postponed = entry.get("postponed", 0)
                if isinstance(error, Interrupted) or held_open(error) and postponed < postponed_at_most(key):
                    # The older app touched its files, or another program has one
                    # open: stop, keep the journal and try again on the next
                    # launch. Nothing was replaced.
                    entry.update(state="waiting", postponed=postponed + 1)
                    journal["reason"] = "previous_running" if self.old_install_busy(source) else "file_in_use"
                    self.save(journal)
                    return journal
                entry.update(state="failed", error=type(error).__name__)
                self.save(journal)
        journal.pop("reason", None)
        if phase == "profile":
            journal["state"] = "profile_done"
            self.save(journal)
            return journal
        failed = [key for key, entry in journal["items"].items() if entry.get("state") == "failed" or entry.get("left_out")]
        reenter = sorted(set(self.credentials.get("reenter", []) + journal.get("reenter", [])))
        if reenter:
            journal["reenter"] = reenter
        emit(event="progress", done=total, total=total)
        return self.finish(journal, "partial" if failed else "done")

    def profile_over(self, journal: dict) -> bool:
        return journal.get("state") in FINAL_STATES or bool(journal.get("items")) and self._phase_done(journal, "profile")

    @staticmethod
    def _phase_done(journal: dict, phase: str) -> bool:
        return all(journal["items"].get(key, {}).get("state") in {"done", "absent", "failed"}
                   for key, _relative, item_phase, _base in ITEMS if item_phase == phase)

    def discard_staging(self, key: str) -> None:
        staged = self.work / "staging" / key
        if longpath(staged).exists():
            remove_owned(staged, self.work)

    def give_up(self, key: str, destination: Path) -> None:
        """Leave one item behind: the new version keeps its own defaults."""
        replaced = self.work / "replaced" / key
        try:
            for name in os.listdir(longpath(replaced)) if longpath(replaced).exists() else ():
                if not longpath(destination.parent / name).exists():
                    rename(replaced / name, destination.parent / name)
            self.discard_staging(key)
        except OSError:
            pass  # what is left in the work folder does no harm

    def move_item(self, journal, key, source: Path, destination: Path, mapping, progress) -> None:
        entry = journal["items"][key]
        staged = self.work / "staging" / key
        replaced = self.work / "replaced" / key
        single = entry.get("single")
        if entry["state"] in {"waiting", "copying"}:
            self.discard_staging(key)
            if not longpath(source).exists() or is_link(source):
                entry.update(state="absent")
                self.save(journal)
                return
            entry.update(state="copying")
            self.save(journal)
            single = longpath(source).is_file()
            before = measure(source, key)[0]
            left_out: list = []
            files = copy_item(key, source, staged, progress, left_out,
                              postponed=entry.get("postponed", 0))
            stats = adjust_item(key, staged, mapping, self.credentials)
            entry.update(state="staged", single=single, files=files, bytes=before,
                         paths_moved=stats["paths"], secrets_removed=len(stats["secrets_removed"]),
                         left_out=len(left_out), damaged=stats["damaged"])
            if stats["secrets_removed"]:
                journal.setdefault("reenter", []).append(key)
            self.save(journal)
        if entry["state"] == "staged":
            # Set the unused defaults aside (kept until the move finishes).
            replaced.mkdir(parents=True, exist_ok=True)
            for path in self._destination_parts(destination, single):
                if longpath(path).exists() or is_link(path):
                    if longpath(replaced / path.name).exists():
                        remove_owned(replaced / path.name, self.work)
                    rename(path, replaced / path.name)
            entry.update(state="swapping")
            self.save(journal)
        if entry["state"] == "swapping":
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not longpath(staged).exists():
                # Placed, and then the journal could not be written.
                if not longpath(destination).exists():
                    raise FileNotFoundError(key)
            elif single:
                # The database comes after its log: once it is there, it counts as used.
                for part in sorted(os.listdir(longpath(staged)), reverse=True):
                    target = destination.parent / part
                    if not longpath(target).exists():
                        rename(staged / part, target)
            elif not longpath(destination).exists():
                rename(staged, destination)
            if longpath(staged).exists():
                if not single or os.listdir(longpath(staged)):
                    raise FileExistsError(key)  # somebody else has written there
                try:
                    remove_owned(staged, self.work)
                except OSError:
                    pass  # an empty folder; it goes when the move has finished
            entry.update(state="done", at=now())
            self.save(journal)

    @staticmethod
    def _destination_parts(destination: Path, single: bool) -> list[Path]:
        if not single:
            return [destination]
        return [destination, Path(str(destination) + "-wal"), Path(str(destination) + "-shm"),
                Path(str(destination) + "-journal")]


def summary(journal: dict) -> dict:
    """What the desktop shows: state, source version, what needs re-entry."""
    items = journal.get("items") or {}
    return {
        "event": "result",
        "state": journal.get("state") or "pending",
        "reason": journal.get("reason"),
        "source_version": (journal.get("source") or {}).get("version"),
        "copied": sorted(key for key, entry in items.items() if entry.get("state") == "done"),
        "failed": sorted(key for key, entry in items.items() if entry.get("state") == "failed"),
        # Moved, except for files that could not be read.
        "incomplete": sorted(key for key, entry in items.items() if entry.get("left_out")),
        "reenter": sorted(set(journal.get("reenter") or [])),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("phase", choices=("profile", "data", "status"))
    parser.add_argument("--install-root", type=Path, default=ROOT)
    parser.add_argument("--source", type=Path, help="Use this older installation folder (tests and support)")
    parser.add_argument("--without-profile", action="store_true",
                        help="Data phase: give up on the window profile if it could not be copied")
    args = parser.parse_args(argv)
    try:
        migration = Migration(args.install_root)
        journal = migration.journal()
        # The window waits for the profile phase: no waiting when it is over.
        over = args.phase == "status" or args.phase == "profile" and migration.profile_over(journal)
        if not over:
            # A helper whose desktop was killed still copies. Two at once would
            # delete and rename each other's staged files.
            migration.work.mkdir(parents=True, exist_ok=True)
            with operation_lock(migration.work / "move.lock", timeout=3600):
                journal = migration.run(args.phase, args.source, without_profile=args.without_profile)
        emit(**summary(journal))
        return 0
    except Exception as error:  # noqa: BLE001 - the desktop must always start
        emit(event="result", state="error", reason=type(error).__name__)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
