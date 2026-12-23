"""Start and stop only DeepSteam's isolated official Harness sidecar."""
from __future__ import annotations
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import time
from urllib import request
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from storage_paths import select_storage
from runtime_paths import node_executable, node_options, python_executable
from runtime_lifecycle import Activity, operation_lock, record_child, terminate_owned

STORAGE = select_storage(ROOT)
STATE = STORAGE.process_root / "harness-state"
PROFILE = STATE / "profile"
TOKEN = STATE / "control-token"
RECORD = STATE / "runtime.json"
PORT = 3796
BASE = "http://127.0.0.1:3796"
# Exit code: this installation's own Host holds the port but does not answer.
HOST_HUNG = 3
# A new Host answers after 5 seconds on a fast computer. With less than half a processor core for
# all services together it took 150. Ended after 60 seconds, it began anew at every try. So one
# that still works goes on, and one that stands still is ended after a minute.
STANDSTILL_SECONDS = 60
STARTUP_SECONDS = 600


class HostHung(RuntimeError):
    pass


def http(path: str, value=None):
    headers = {}
    if path != "/health":
        headers["Authorization"] = "Bearer " + TOKEN.read_text(encoding="utf-8").strip()
    if value is not None:
        headers["Content-Type"] = "application/json"
    req = request.Request(BASE + path, data=json.dumps(value).encode() if value is not None else None, headers=headers)
    opener = request.build_opener(request.ProxyHandler({}))
    with opener.open(req, timeout=5) as response:
        return json.load(response)

def _own_account() -> str:
    """The learner's account by its number, the way icacls takes one.

    whoami writes the name in the code page of the console, and Python reads it in the one of
    the computer. On most European computers these differ: "José" became an account that does
    not exist, and the Harness did not start. The number is the same in every code page.
    """
    said = subprocess.check_output(["whoami.exe", "/user", "/fo", "csv", "/nh"])
    number = re.search(rb"S-1(?:-\d+)+(?=\W*$)", said)
    if not number:
        raise RuntimeError("Could not protect Harness storage")
    return "*" + number.group().decode("ascii")

def private_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        # The parent ACL is inherited by token, grant and session files.
        result = subprocess.run(["icacls.exe", str(path), "/inheritance:r", "/grant:r", _own_account() + ":(OI)(CI)F"], capture_output=True)
        if result.returncode:
            raise RuntimeError("Could not protect Harness storage")
    else:
        path.chmod(0o700)

def _owned_listener(record):
    if record.get("root") != str(ROOT) or record.get("entry") not in {
            str(ROOT / folder / "harness" / "sidecar.mjs") for folder in ("runtime", "integration")}:
        raise RuntimeError("Harness process ownership does not match this installation")
    process = psutil.Process(record["pid"])
    if (abs(process.create_time() - record["created"]) > .01
            or Path(process.exe()).resolve() != Path(record["executable"]).resolve()
            or record["entry"] not in process.cmdline()):
        raise RuntimeError("Harness process ownership no longer matches")
    if not any(conn.status == psutil.CONN_LISTEN and conn.laddr.ip == "127.0.0.1"
               and conn.laddr.port == PORT for conn in process.net_connections(kind="tcp")):
        raise RuntimeError("The registered Harness process does not own this port")
    return process

def _ensure_token():
    # This is only the private IPC token, never a user credential. The Node
    # host rejects tokens shorter than 40 bytes. Repair truncated files only
    # while no service is listening and the launcher holds the startup lock.
    try:
        token = TOKEN.read_text(encoding="utf-8").strip()
    except (FileNotFoundError, UnicodeError):
        token = ""
    if len(token) < 40 or not token.isascii() or not token.isprintable():
        pending = TOKEN.with_suffix(".new")
        pending.write_text(secrets.token_urlsafe(48), encoding="utf-8")
        pending.replace(TOKEN)

@contextmanager
def _launch_lock():
    # Two simultaneous desktop starts must not overwrite the winner's PID or
    # control token. The OS releases the lock even on an interrupted launch.
    STORAGE.prepare(STATE)
    with operation_lock(STATE / "launch.lock", timeout=STARTUP_SECONDS + 10):
        yield

def status():
    try:
        record = json.loads(RECORD.read_text(encoding="utf-8"))
        _owned_listener(record)
        health = http("/health")
        healthy = (health.get("healthy") is True and health.get("port") == PORT
                   and health.get("implementation") == "official-harness-plugins")
        return {"running": healthy, "port": PORT, "pid": record.get("pid"), "implementation": health.get("implementation"), "version": health.get("version")}
    except Exception:
        return {"running": False, "port": PORT}

def start(replace_hung=False):
    with _launch_lock():
        return _start(replace_hung)

def _hung_host():
    """The recorded Host when it still owns the port; None for any other program."""
    try:
        return _owned_listener(json.loads(RECORD.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, psutil.Error):
        return None

def _start(replace_hung=False):
    current = status()
    if current["running"]:
        # A successful public health read does not verify IPC authentication.
        http("/models")
        return current
    with socket.socket() as sock:
        if sock.connect_ex(("127.0.0.1", PORT)) == 0:
            hung = _hung_host()
            if hung is None:
                raise RuntimeError("Harness port is occupied")
            if not replace_hung:
                raise HostHung("The Harness host does not answer")
            # The caller has watched it stay silent. Its saved tasks come back
            # as resumable interruptions in the new process.
            terminate_owned(hung)
    STORAGE.prepare(STATE, PROFILE, STORAGE.logs, STORAGE.temporary)
    private_directory(STATE)
    _ensure_token()
    entry = ROOT / "runtime" / "harness" / "sidecar.mjs"
    if not entry.is_file():
        entry = ROOT / "integration" / "harness" / "sidecar.mjs"
    if not (entry.parent / "node_modules").is_dir():
        raise RuntimeError("Harness dependencies are not installed")
    env = dict(os.environ)
    for key in tuple(env):
        if any(fragment in key.upper() for fragment in ("API_KEY", "TOKEN", "PASSWORD", "SECRET")) or key == "DSH_HOME":
            env.pop(key, None)
    env.update(STORAGE.child_environment())
    env.update({"DSH_HOME": str(PROFILE), "DEEPSTEAM_HARNESS_PROFILE": str(PROFILE),
                "DEEPSTEAM_HARNESS_TOKEN_FILE": str(TOKEN), "DEEPSTEAM_HARNESS_PORT": str(PORT),
                "DEEPSTEAM_HARNESS_PYTHON": str(python_executable("deeptutor")),
                "DEEPSTEAM_CHROMIUM": str(ROOT / "runtime/chromium/chrome-win64/chrome.exe"),
                "DEEPSTEAM_PORTAL_ORIGIN": "http://127.0.0.1:3791"})
    node = node_executable()
    if not node.is_file():
        raise RuntimeError("Bundled Node runtime is missing")
    with (STORAGE.logs / "harness.log").open("ab") as log:
        process = subprocess.Popen([str(node), *node_options(), str(entry)], cwd=str(ROOT), env=env, stdout=log, stderr=log,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    try:
        record_child(RECORD, process, entry=str(entry), executable=str(node), root=str(ROOT), started_at=time.time())
        deadline, activity = time.monotonic() + STARTUP_SECONDS, Activity(process.pid)
        while time.monotonic() < deadline and activity.idle_seconds() < STANDSTILL_SECONDS:
            if process.poll() is not None:
                raise RuntimeError("Harness did not initialize; see the protected local log")
            current = status()
            if current["running"]:
                try:
                    http("/models")
                    return current
                except TimeoutError:
                    pass  # It is still busy with its start.
            time.sleep(0.5)
        raise RuntimeError("Harness startup timed out")
    except BaseException:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        raise

def stop(expected_pid=None, expected_created=None):
    with _launch_lock():
        return _stop(expected_pid, expected_created)

def _stop(expected_pid=None, expected_created=None):
    if not RECORD.exists():
        return {"running": False, "port": PORT}
    record = json.loads(RECORD.read_text(encoding="utf-8"))
    if (expected_pid is not None or expected_created is not None) and (
            record.get("pid") != expected_pid or record.get("created") != expected_created):
        raise RuntimeError("Harness changed ownership before shutdown")
    try:
        process = _owned_listener(record)
    except psutil.NoSuchProcess:
        return {"running": False, "port": PORT}
    try:
        http("/shutdown", {})
    except Exception:
        if process.is_running():
            raise RuntimeError("Could not authenticate Harness shutdown")
    for _ in range(40):
        if not process.is_running():
            return {"running": False, "port": PORT}
        time.sleep(0.25)
    raise RuntimeError("Harness did not finish shutting down")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start", "stop", "status"))
    parser.add_argument("--replace-hung", action="store_true")
    parser.add_argument("--expected-pid", type=int)
    parser.add_argument("--expected-created", type=float)
    args = parser.parse_args()
    try:
        result = stop(args.expected_pid, args.expected_created) if args.action == "stop" else (
            start(args.replace_hung) if args.action == "start" else status())
        print(json.dumps(result, ensure_ascii=False))
    except HostHung as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        sys.exit(HOST_HUNG)
    except Exception as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        sys.exit(1)

if __name__ == "__main__":
    main()
