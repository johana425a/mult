"""Start services for a desktop session and stop only that session's new PIDs.

Opening the desktop beside an already-running browser session must not acquire
ownership of those services. Journals contain process identities, never model
credentials or chat data. Service-specific launchers still own their state.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime_paths import python_executable
from storage_paths import select_storage
from installation_identity import command_in_install
from runtime_lifecycle import atomic_record, process_rows, serialized

ROOT = Path(__file__).resolve().parents[1]
STORAGE = select_storage(ROOT)
PYTHON = python_executable("portal")


def identity(process):
    """Require our install path in its command; PID and creation time survive reuse."""
    import psutil
    try:
        command = process.cmdline()
        if not command_in_install(command[1:], ROOT):
            return None
        return {"pid": process.pid, "created": process.create_time(),
                "executable": str(Path(process.exe()).resolve()),
                "command_hash": hashlib.sha256(json.dumps(command).encode()).hexdigest()}
    except psutil.NoSuchProcess:
        return None


def snapshot(launch=None):
    import psutil
    result = {}
    # A listener appearing during startup is not proof this desktop launched
    # it. Read only launch records, including children not yet listening.
    files = [STORAGE.process_root / name for name in
             ("portal-process.json", "deeptutor-processes.json", "openmaic-process.json")]
    files += [STORAGE.process_root / "render-service" / ".local" / "process.json",
              STORAGE.process_root / "harness-state" / "runtime.json"]
    if STORAGE.process_root == ROOT / "runtime":
        files.append(ROOT / "upstream" / "OpenMAIC" / "render-service" / ".local" / "process.json")
    for filename in files:
        try:
            entries = process_rows(filename)
        except OSError:
            continue
        for entry in entries:
            if launch is not None and entry.get("desktop_launch") != launch:
                continue
            try:
                process = psutil.Process(entry["pid"])
                if abs(process.create_time() - entry["created"]) <= 0.01:
                    item = identity(process)
                    if item:
                        result[item["pid"]] = item
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    return result


def claim_file(claim):
    if not re.fullmatch(r"[0-9]+-[0-9]+", claim):
        raise ValueError("Invalid desktop session identity")
    folder = STORAGE.process_root / "desktop-claims"
    STORAGE.prepare(folder)
    return folder / (claim + ".json")


@serialized(lambda: (STORAGE, STORAGE.process_root / "desktop.lock"))
def start_owned(claim, *, ensure=False):
    journal = claim_file(claim)
    if ensure:
        # A page may fail after services were ready. Reuse this claim and
        # revalidate the launchers without stopping healthy background work.
        prior = json.loads(journal.read_text("utf-8"))
        if (prior.get("claim") != claim or not isinstance(prior.get("processes"), list)
                or not re.fullmatch(r"[a-f0-9]{32}", str(prior.get("launch", "")))):
            raise RuntimeError("Cannot verify the desktop session for a retry")
        launch = prior["launch"]
        retained = {row["pid"]: row for row in process_rows(journal, strict=True)}
    else:
        if journal.exists():
            raise RuntimeError("This desktop session has already started")
        launch = uuid4().hex
        retained = {}
    before = snapshot()
    if not ensure:
        atomic_record(journal, {"claim": claim, "launch": launch, "processes": []})
    env = os.environ.copy()
    for key in list(env):
        if key.endswith("_API_KEY") or key in {"OPENAI_BASE_URL", "ANTHROPIC_AUTH_TOKEN"}:
            env.pop(key, None)
    env.update(STORAGE.child_environment())
    env["DEEPSTEAM_DESKTOP_LAUNCH"] = launch
    try:
        result = subprocess.run([str(PYTHON), "-I", "-B", str(ROOT / "scripts" / "portal_runtime.py"), "start"],
                                cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
        return result.returncode
    finally:
        after = snapshot(launch)
        retained.update({pid: item for pid, item in after.items()
                         if pid not in before or item["created"] != before[pid]["created"]})
        atomic_record(journal, {"claim": claim, "launch": launch, "processes": list(retained.values())})


@serialized(lambda: (STORAGE, STORAGE.process_root / "desktop.lock"))
@serialized(lambda: (STORAGE, STORAGE.process_root / "services.lock"))
def stop_owned(claim):
    import psutil
    journal = claim_file(claim)
    if not journal.exists():
        return 0
    value = json.loads(journal.read_text("utf-8"))
    if value.get("claim", claim) != claim or not isinstance(value.get("processes"), list):
        raise RuntimeError("Desktop ownership journal does not match this session")
    owned = {item["pid"]: item for item in process_rows(journal, strict=True)}
    if value.get("launch") and not owned:
        # Recover if the coordinator exited after launching but before it
        # replaced the initial empty journal.
        owned = snapshot(value["launch"])
    # The Harness host drains sessions and credential jobs on /shutdown. Only
    # call its launcher when that exact host belongs to this desktop session.
    harness_state = STORAGE.process_root / "harness-state" / "runtime.json"
    try:
        harness = json.loads(harness_state.read_text("utf-8"))
        expected = owned.get(harness["pid"])
        if expected and expected["created"] == harness["created"] and identity(psutil.Process(harness["pid"])) == expected:
            subprocess.run([str(PYTHON), "-I", "-B", str(ROOT / "scripts" / "harness_runtime.py"), "stop",
                            "--expected-pid", str(expected["pid"]), "--expected-created", str(expected["created"])],
                           cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=40, check=False)
    except (OSError, ValueError, TypeError, KeyError, psutil.NoSuchProcess, psutil.AccessDenied, subprocess.TimeoutExpired):
        pass
    targets = {}
    denied = False
    for item in reversed(list(owned.values())):
        try:
            process = psutil.Process(item["pid"])
            if identity(process) != item:
                continue
            for child in process.children(recursive=True):
                targets[child.pid] = child
            targets[process.pid] = process
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            denied = True
    for process in targets.values():
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(list(targets.values()), timeout=10)
    for process in alive:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
    _, remaining = psutil.wait_procs(alive, timeout=3)
    if denied or remaining:
        return 1
    journal.unlink()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start-owned", "ensure-owned", "stop-owned"))
    parser.add_argument("--claim", required=True)
    args = parser.parse_args()
    sys.exit(stop_owned(args.claim) if args.action == "stop-owned"
             else start_owned(args.claim, ensure=args.action == "ensure-owned"))
