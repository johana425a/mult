"""Application-owned writable paths, optionally separate from portable binaries.

An absent local ``deepsteam-storage.json`` preserves the self-contained layout.
Only that installation's explicit, non-secret JSON selects another local disk;
environment variables and other applications' settings are never consulted.
This module selects/validates paths and never copies or deletes user data.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
import threading
import time
from urllib import request as urlrequest
from urllib.parse import urlsplit

CONFIG_NAME = "deepsteam-storage.json"
REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
#: Tells our own programs that their proxy is the one in the settings of Windows.
PROXY_FROM_WINDOWS = "DEEPSTEAM_PROXY_FROM_WINDOWS"
LOOPBACK = ("127.0.0.1", "localhost", "::1")


def assert_plain_path(path: Path) -> Path:
    """Reject symlinks/junctions in every existing ancestor before resolving."""
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("DeepSteam storage paths must be absolute")
    for current in (path, *path.parents):
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & REPARSE_POINT:
            raise ValueError("DeepSteam storage cannot use a symlink or reparse point")
    return path.resolve()


@dataclass(frozen=True)
class StoragePaths:
    program_root: Path
    state_root: Path
    configured: bool = False

    @property
    def data(self) -> Path:
        return self.state_root / "data"

    @property
    def deeptutor_home(self) -> Path:
        return self.state_root / "runtime" / "deeptutor-home"

    @property
    def deeptutor_content(self) -> Path:
        return self.data / "deeptutor"

    @property
    def cache(self) -> Path:
        return self.state_root / "cache"

    @property
    def temporary(self) -> Path:
        return self.cache / "temp"

    @property
    def deeptutor_temporary(self) -> Path:
        return self.temporary if self.configured else self.program_root / "runtime" / "temp"

    @property
    def logs(self) -> Path:
        return self.state_root / "logs"

    @property
    def process_root(self) -> Path:
        return self.state_root / "runtime"

    @property
    def openmaic_data(self) -> Path:
        if self.configured or (self.program_root / "runtime" / "openmaic-standalone" / "server.js").is_file():
            return self.state_root / "runtime" / "openmaic-standalone" / "data"
        return self.program_root / "upstream" / "OpenMAIC" / "data"

    @property
    def openmaic_classrooms(self) -> Path:
        return self.openmaic_data / "classrooms" if self.configured else self.data / "openmaic" / "classrooms"

    @property
    def qwen_state(self) -> Path:
        return self.state_root / "runtime" / "local-qwen"

    def render_local(self, service_root: Path) -> Path:
        return self.state_root / "runtime" / "render-service" / ".local" if self.configured else service_root / ".local"

    def prepare(self, *paths: Path) -> None:
        """Create only validated children of the selected writable root."""
        for path in paths:
            path = assert_plain_path(path)
            if not path.is_relative_to(self.state_root):
                raise ValueError("Writable path leaves the selected DeepSteam storage root")
            path.mkdir(parents=True, exist_ok=True)
            # Recheck after mkdir so no unnoticed pre-existing junction is used.
            assert_plain_path(path)

    def child_environment(self) -> dict[str, str]:
        # Windows httpx/urllib also discover the user's system proxy when no
        # proxy variables are inherited by a desktop/background launch. Our
        # local service-to-service requests must always remain on loopback.
        # Preserve existing bypass entries and all external API proxy choices.
        # A NO_PROXY-only environment prevents Windows urllib from falling
        # back to the registry. Where Windows decides, carry its present routes
        # into this application's child environment and say whose they are.
        # These transient values are never logged, saved or applied globally.
        proxy_routes = {}
        if _windows_decides():
            proxy_routes = {PROXY_FROM_WINDOWS: "1", **_windows_proxy_variables()}
        bypass_entries = []
        seen = set()
        for raw in (os.environ.get("NO_PROXY", ""), os.environ.get("no_proxy", ""),
                    ",".join(LOOPBACK)):
            for entry in raw.split(","):
                entry = entry.strip()
                if entry and entry.casefold() not in seen:
                    seen.add(entry.casefold())
                    bypass_entries.append(entry)
        bypass = ",".join(bypass_entries)
        return {
            **proxy_routes,
            "NO_PROXY": bypass,
            "no_proxy": bypass,
            "DEEPSTEAM_STATE_ROOT": str(self.state_root),
            "DEEPSTEAM_SEPARATE_STORAGE": "1" if self.configured else "0",
            "XDG_CACHE_HOME": str(self.cache),
            "HF_HOME": str(self.cache / "huggingface"),
            "TORCH_HOME": str(self.cache / "torch"),
            "MPLCONFIGDIR": str(self.cache / "matplotlib"),
            "TEMP": str(self.temporary), "TMP": str(self.temporary),
        }


def proxy_from_windows() -> bool:
    """Whether this process was told that Windows' settings name its proxy, not the environment."""
    return os.environ.get(PROXY_FROM_WINDOWS) == "1"


def _windows_decides() -> bool:
    """Whether the environment leaves the proxy for web addresses to Windows.

    A variable such as npm_config_proxy says nothing about them, but Python counts it.
    """
    return hasattr(urlrequest, "getproxies_registry") and (
        proxy_from_windows()
        or not {"http", "https", "all", "no"} & set(urlrequest.getproxies_environment()))


def _windows_proxy_variables() -> dict[str, str]:
    """The proxy that is set in Windows at this moment, ``""`` where there is none.

    Python also offers a SOCKS proxy for web addresses. No library of ours can use one, and
    httpx makes no client at all when it finds one here.
    """
    routes = urlrequest.getproxies_registry()
    return {scheme.upper() + "_PROXY": _whole(routes.get(scheme, ""), "http", "https")
            for scheme in ("http", "https", "all")}


def _whole(route: str, *kinds: str) -> str:
    """*route* if it is one of these kinds of proxy and has an address, else ``""``."""
    try:
        parts = urlsplit(route)
        return route if parts.scheme in kinds and parts.hostname else ""
    except ValueError:
        return ""


def windows_way_out(scheme: str, host: str) -> str | None:
    """The proxy for one address by the settings of Windows at this moment, ``None`` for none."""
    if host in LOOPBACK or urlrequest.proxy_bypass_registry(host):
        return None
    # Windows calls every SOCKS proxy version 4. The programs that set one serve version 5
    # at the same address, and only that one is known to the Host.
    route = urlrequest.getproxies_registry().get(scheme, "").replace("socks4://", "socks5://")
    return _whole(route, "http", "https", "socks5") or None


def follow_windows_proxy(every: float = 2) -> None:
    """Keep the environment of this process at the proxy that is set in Windows.

    The programs that set it are switched on, off and to another port while DeepSteam runs.
    Web search, imports and downloads read the variables for each connection.
    """
    if proxy_from_windows():
        threading.Thread(target=_follow, args=(every,), name="deepsteam-proxy", daemon=True).start()


def _follow(every: float) -> None:
    while proxy_from_windows():
        routes = _windows_proxy_variables()
        if any(os.environ.get(name, "") != route for name, route in routes.items()):
            os.environ.update(routes)
            # urlopen goes on with the proxy of its first call otherwise.
            urlrequest.install_opener(None)
        time.sleep(every)


def select_storage(program_root: Path) -> StoragePaths:
    program_root = assert_plain_path(Path(program_root))
    config = program_root / CONFIG_NAME
    if not config.exists() and not config.is_symlink():
        return StoragePaths(program_root, program_root)
    assert_plain_path(config)
    if not config.is_file() or config.stat().st_size > 8192:
        raise ValueError("DeepSteam storage configuration must be a small regular JSON file")
    value = json.loads(config.read_text(encoding="utf-8-sig"))
    if (not isinstance(value, dict) or set(value) != {"version", "state_root"}
            or type(value.get("version")) is not int or value["version"] != 1
            or not isinstance(value.get("state_root"), str)):
        raise ValueError("DeepSteam storage configuration requires version 1 and state_root")
    raw = value["state_root"]
    if not raw or raw != raw.strip() or "\x00" in raw or raw.startswith(("\\\\", "//")):
        raise ValueError("DeepSteam state_root must name a local absolute folder")
    target = Path(raw)
    if (not target.is_absolute()
            or any(part in {".", ".."} for part in raw.replace("\\", "/").split("/"))
            or any(":" in part or any(char in '<>"|?*' for char in part)
                   or part.endswith((" ", ".")) for part in target.parts[1:])):
        raise ValueError("DeepSteam state_root must name a local absolute folder without traversal")
    target = assert_plain_path(target)
    if target == Path(target.anchor):
        raise ValueError("A drive root cannot be used as a DeepSteam data folder")
    if target == program_root:
        return StoragePaths(program_root, program_root)
    if target.is_relative_to(program_root) or program_root.is_relative_to(target):
        raise ValueError("Separate DeepSteam storage cannot overlap the program directory")
    if target.exists() and not target.is_dir():
        raise ValueError("DeepSteam state_root is not a directory")
    return StoragePaths(program_root, target, True)
