"""One-click background jobs for optional parser engines.

The Document Parsing settings page runs two kinds of background job without the
user dropping to a shell:

* **install** — ``pip install`` an engine's optional PyPI package.
* **models**  — download an engine's model weights (e.g. Docling's layout/table
  models via ``docling-tools models download``).

Both mirror the MinerU model-download job (``mineru/models.py``): a single
background subprocess with a cursor-based line log the UI starts, polls, and
cancels. Commands come from fixed allow-lists (pip specs / downloader argv),
never user input, so the subprocess argv can't be injected. Package installs use
the bare package specs (the same strings as the ``[parse-*]`` extras) so pip
never re-resolves DeepTutor itself; after a successful install we invalidate the
import caches so the engine reports available in the same process (no restart).
"""

from __future__ import annotations

import importlib
from importlib import metadata
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess  # nosec B404 - argv from fixed allow-lists, never user input
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Optional

from ._versions import package_version

logger = logging.getLogger(__name__)

# Engine id -> pip requirement specifiers. Mirrors the optional extras in
# pyproject.toml. Engines absent here (text_only built-in, mineru external
# CLI/API) have no one-click install.
ENGINE_PIP_SPECS: dict[str, list[str]] = {
    "pymupdf4llm": ["pymupdf4llm>=1.28.2"],
    # ``all`` is upstream's supported way to install every built-in converter
    # dependency (PDF, Office, Outlook, audio, and future additions).
    "markitdown": ["markitdown[all]>=0.1.7"],
    # Keep the base converter and every format-specific dependency aligned
    # with the Docling compatibility floor.  ``format-video`` also brings the
    # ASR dependencies used by audio; legacy Office still needs LibreOffice
    # and video conversion still needs ffmpeg on the host, per Docling.
    "docling": [
        "docling[xbrl]>=2.123.1",
        "docling-slim[format-iwork,format-opendocument,format-video]>=2.123.1",
    ],
    "liteparse": ["liteparse>=2.14.2"],
}

# Engine id -> console-script argv that downloads its model weights. The script
# is resolved next to the server's python first (same env), then on PATH.
ENGINE_MODEL_DOWNLOADERS: dict[str, list[str]] = {
    "docling": ["docling-tools", "models", "download"],
}

# Shown through the web locale files, so keep the wording in step with them.
ENGINE_CONFLICT_MESSAGE = (
    "This engine needs other versions of parts that DeepSteam itself uses, so it was "
    "not installed. Nothing was changed."
)

# Buffered log lines kept in memory; older lines are dropped (the cursor
# protocol keeps clients consistent across trims).
_MAX_LINES = 2000
_LINE_MIN_INTERVAL = 0.2


def installable_engines() -> frozenset[str]:
    """Engine ids that support one-click pip install."""
    return frozenset(ENGINE_PIP_SPECS)


def model_downloadable_engines() -> frozenset[str]:
    """Engine ids that support one-click model-weight download."""
    return frozenset(ENGINE_MODEL_DOWNLOADERS)


def resolve_model_downloader(engine: str) -> Optional[list[str]]:
    """Resolve the model-download argv for ``engine``.

    Locates the console script next to the server's python first (same env so it
    matches the installed engine), then falls back to PATH. Returns ``None`` if
    the engine has no downloader or the script isn't found.
    """
    parts = ENGINE_MODEL_DOWNLOADERS.get(engine)
    if not parts:
        return None
    name = parts[0]
    # Let the platform resolver search the active Python environment too.  On
    # Windows pip installs console scripts as ``<name>.exe`` and ``which``
    # applies PATHEXT; probing the extensionless Path directly misses it.
    sibling = shutil.which(name, path=str(Path(sys.executable).parent))
    if sibling:
        return [sibling, *parts[1:]]
    found = shutil.which(name)
    if found:
        return [found, *parts[1:]]
    return None


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _keep_installed_versions(specs: list[str]) -> Path:
    """Write a pip constraint file that pins every package already installed.

    DeepSteam (ADR-0034): the engine is installed into the Python the app itself
    runs on. Without this, pip replaces a shared package whenever the engine
    wants another version, and does so while the app has it open: the app then
    does not start again. With it, pip either adds packages or changes nothing.
    """
    engine = {_canonical(re.split(r"[\[<>=!~ ]", spec, maxsplit=1)[0]) for spec in specs}
    pins = {
        _canonical(dist.metadata["Name"]): dist.version
        for dist in metadata.distributions()
        if dist.metadata["Name"] and dist.version
    }
    handle, name = tempfile.mkstemp(prefix="deepsteam-constraints-", suffix=".txt", text=True)
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        file.writelines(
            f"{package}=={version}\n"
            for package, version in sorted(pins.items())
            if package not in engine
        )
    return Path(name)


def _invalidate_import_caches() -> None:
    """Make a freshly installed package importable in this process and bust the
    cached "" version so readiness flips without a server restart."""
    try:
        importlib.invalidate_caches()
        package_version.cache_clear()
        from .markitdown.formats import markitdown_supported_formats

        # Docling format discovery is intentionally static and has no cache to
        # invalidate: importing its runtime would pull PyTorch's OpenMP runtime
        # into the FAISS backend process on macOS.
        markitdown_supported_formats.cache_clear()
    except Exception:  # noqa: BLE001 - best effort
        logger.exception("Post-install cache invalidation failed")


class BackgroundJobManager:
    """At most one background subprocess (install or model download), with a
    cursor-based line log.

    States: ``idle`` → ``running`` → ``done`` / ``failed`` / ``cancelled``.
    ``status(cursor)`` returns lines after ``cursor`` plus ``next_cursor`` so the
    UI can poll incrementally; ``kind`` (``install`` | ``models``) and ``engine``
    tell the UI which job/card the log belongs to.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = "idle"
        self._kind = ""
        self._engine = ""
        self._lines: list[str] = []
        self._base = 0
        self._message = ""
        self._process: subprocess.Popen | None = None
        self._cancel_requested = False

    def start_install(self, *, engine: str, specs: list[str]) -> dict[str, Any]:
        # Always refresh an installed engine so one-click setup follows the
        # newest release and picks up newly supported formats.
        with self._lock:
            if self._state == "running":
                return self._already_running()
        try:
            constraints = _keep_installed_versions(specs)
        except OSError as exc:
            return {"ok": False, "message": f"Failed to launch: {exc}"}
        cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "--no-input"]
        cmd += ["--constraint", str(constraints), *specs]
        started = self._launch(
            kind="install",
            engine=engine,
            cmd=cmd,
            env={"PIP_DISABLE_PIP_VERSION_CHECK": "1"},
            on_success=_invalidate_import_caches,
            on_exit=lambda: constraints.unlink(missing_ok=True),
        )
        if not started["ok"]:
            constraints.unlink(missing_ok=True)
        return started

    def start_model_download(self, *, engine: str, cmd: list[str]) -> dict[str, Any]:
        return self._launch(kind="models", engine=engine, cmd=cmd)

    def status(self, cursor: int = 0) -> dict[str, Any]:
        with self._lock:
            start = max(int(cursor) - self._base, 0)
            return {
                "state": self._state,
                "kind": self._kind,
                "engine": self._engine,
                "lines": list(self._lines[start:]),
                "next_cursor": self._base + len(self._lines),
                "message": self._message,
            }

    def cancel(self) -> dict[str, Any]:
        with self._lock:
            process = self._process
            running = self._state == "running"
            if running:
                self._cancel_requested = True
        if not (running and process):
            return {"ok": False, "message": "No job is running."}
        if process.poll() is None:
            try:
                process.terminate()
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "message": f"Failed to cancel: {exc}"}
        return {"ok": True, "message": ""}

    # ------------------------------------------------------------------

    def _already_running(self) -> dict[str, Any]:
        return {
            "ok": False,
            "message": f"A {self._kind or 'job'} is already running ({self._engine}).",
        }

    def _launch(
        self,
        *,
        kind: str,
        engine: str,
        cmd: list[str],
        env: Optional[dict[str, str]] = None,
        on_success: Optional[Callable[[], None]] = None,
        on_exit: Optional[Callable[[], None]] = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._state == "running":
                return self._already_running()
            try:
                # Downloaders are Python console scripts whose tqdm bars use
                # block characters. Have them write UTF-8 and read it as UTF-8:
                # an ANSI code page such as cp936 cannot decode those bytes, and
                # a dead pump leaves the child blocked on a full pipe.
                process = subprocess.Popen(  # nosec B603 - argv from fixed allow-lists
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    shell=False,
                    env={**os.environ, **(env or {}), "PYTHONUTF8": "1"},
                )
            except Exception as exc:  # noqa: BLE001
                self._state = "failed"
                self._kind = kind
                self._engine = engine
                self._message = f"Failed to launch: {exc}"
                return {"ok": False, "message": self._message}
            self._state = "running"
            self._kind = kind
            self._engine = engine
            self._lines = []
            self._base = 0
            self._message = ""
            self._process = process
            self._cancel_requested = False
            thread = threading.Thread(
                target=self._pump,
                args=(process, kind, engine, on_success, on_exit),
                daemon=True,
            )
            thread.start()
            logger.info("Parser %s job started (%s): %s", kind, engine, " ".join(cmd))
            return {"ok": True, "message": ""}

    def _pump(
        self,
        process: subprocess.Popen,
        kind: str,
        engine: str,
        on_success: Optional[Callable[[], None]],
        on_exit: Optional[Callable[[], None]] = None,
    ) -> None:
        last_emit = 0.0
        conflicted = False
        try:
            assert process.stdout is not None
            for raw_line in process.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                conflicted = conflicted or "ResolutionImpossible" in line
                now = time.monotonic()
                # Progress may be thinned out, the reason for a failure may not.
                if now - last_emit < _LINE_MIN_INTERVAL and not line.startswith("ERROR"):
                    continue
                last_emit = now
                self._append(line[:300])
        except Exception:
            logger.exception("Background job output pump failed")
        returncode = process.wait()
        if on_exit is not None:
            on_exit()
        with self._lock:
            if self._cancel_requested:
                self._state = "cancelled"
                self._message = "Cancelled."
            elif returncode == 0:
                self._state = "done"
                self._message = "Finished."
            else:
                self._state = "failed"
                self._message = (
                    ENGINE_CONFLICT_MESSAGE
                    if conflicted
                    else f"Exited with code {returncode}."
                )
            self._process = None
        if returncode == 0 and not self._cancel_requested and on_success is not None:
            on_success()
        logger.info("Parser %s job finished (%s): %s", kind, engine, self._state)

    def _append(self, line: str) -> None:
        with self._lock:
            self._lines.append(line)
            overflow = len(self._lines) - _MAX_LINES
            if overflow > 0:
                del self._lines[:overflow]
                self._base += overflow


_manager = BackgroundJobManager()


def get_background_job_manager() -> BackgroundJobManager:
    return _manager


__all__ = [
    "ENGINE_MODEL_DOWNLOADERS",
    "ENGINE_PIP_SPECS",
    "BackgroundJobManager",
    "get_background_job_manager",
    "installable_engines",
    "model_downloadable_engines",
    "resolve_model_downloader",
]
