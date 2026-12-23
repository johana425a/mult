"""Start services for a desktop session and stop only that session's new PIDs.

Opening the desktop beside an already-running browser session must not acquire
ownership of those services. Journals contain process identities, never model
credentials or chat data. Service-specific launchers still own their state.

Each start leaves ``logs/desktop/startup-report.json``: fixed reason codes,
service names, ports and an install-relative file name, so the window can
explain a failure and offer one fix. It never holds log text, paths outside
the install, command lines or credentials.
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
import time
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


def _claim_alive(claim):
    """The desktop that wrote ``<pid>-<start ms>`` is still running."""
    import psutil
    try:
        pid, started_ms = (int(part) for part in claim.split("-", 1))
        created = psutil.Process(pid).create_time()
    except (ValueError, psutil.NoSuchProcess):
        return False
    except psutil.AccessDenied:
        return True  # cannot prove it is gone; leave its services alone
    return -2 <= started_ms / 1000 - created <= 600


def _foreign_portal_running(launch):
    """A browser session (or another desktop) runs its own portal now."""
    import psutil
    try:
        rows = process_rows(STORAGE.process_root / "portal-process.json")
    except OSError:
        return False
    for row in rows:
        if row.get("desktop_launch") == launch:
            continue
        try:
            if abs(psutil.Process(row["pid"]).create_time() - row["created"]) <= 0.01:
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def adopt_orphaned_claims(current):
    """Take over the journals of desktop windows that crashed.

    After a crash its services keep running and this launch reuses them. The
    learner's "quit" must then stop them too, so their journal rows move into
    this claim (every row is identity-checked again before any stop). A claim
    is left alone while its window lives, when it cannot be read, or when
    another session's portal is running beside it.
    """
    folder = claim_file(current).parent
    adopted = {}
    try:
        journals = sorted(folder.glob("*.json"))
    except OSError:
        return adopted
    for journal in journals:
        other = journal.stem
        if other == current or not re.fullmatch(r"[0-9]+-[0-9]+", other) or _claim_alive(other):
            continue
        try:
            value = json.loads(journal.read_text("utf-8"))
            rows = process_rows(journal, strict=True)
        except (OSError, ValueError, RuntimeError):
            continue
        launch = value.get("launch") if isinstance(value, dict) else None
        if launch and _foreign_portal_running(launch):
            continue
        if not rows and launch:
            rows = list(snapshot(launch).values())
        adopted.update({row["pid"]: row for row in rows})
        try:
            journal.unlink()
        except OSError:
            continue
    return adopted


@serialized(lambda: (STORAGE, STORAGE.process_root / "desktop.lock"))
def start_owned(claim, *, ensure=False, outcome=None):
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
        try:
            retained.update(adopt_orphaned_claims(claim))
        except Exception:
            pass  # adoption is housekeeping; it never blocks a start
        if retained:
            atomic_record(journal, {"claim": claim, "launch": launch, "processes": list(retained.values())})
    env = os.environ.copy()
    for key in list(env):
        if key.endswith("_API_KEY") or key in {"OPENAI_BASE_URL", "ANTHROPIC_AUTH_TOKEN"}:
            env.pop(key, None)
    env.update(STORAGE.child_environment())
    env["DEEPSTEAM_DESKTOP_LAUNCH"] = launch
    # The launcher's JSON summary goes to a file (never a pipe a long-lived
    # service could inherit); only codes from it reach the startup report.
    output_file = journal.with_name(claim + ".portal-output")
    marks = _log_marks()
    try:
        with output_file.open("wb") as output:
            result = subprocess.run([str(PYTHON), "-I", "-B", str(ROOT / "scripts" / "portal_runtime.py"), "start"],
                                    cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=output,
                                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
        if outcome is not None:
            outcome["portal"] = _read_portal_output(output_file)
            outcome["log_signals"] = _log_signals(marks)
        return result.returncode
    finally:
        try:
            output_file.unlink()
        except OSError:
            pass
        after = snapshot(launch)
        retained.update({pid: item for pid, item in after.items()
                         if pid not in before or item["created"] != before[pid]["created"]})
        atomic_record(journal, {"claim": claim, "launch": launch, "processes": list(retained.values())})


# ---------------------------------------------------------------------------
# Startup report: what failed, the likely cause, nothing private.
# The desktop window turns these codes into a calm explanation and one fix.

SERVICE_PORTS = {"portal": 3791, "deeptutor_ui": 3792, "openmaic": 3793,
                 "renderer": 3794, "harness": 3796, "deeptutor_api": 8011}
REPORT_REASONS = {"ok", "port_in_use", "service_exited", "service_start_failed", "timeout", "missing_runtime",
                  "permission_denied", "file_locked", "disk_full", "lifecycle_busy", "cancelled", "unknown"}
# Order matters: the first match wins. Patterns are matched only inside the
# bytes a service wrote during this attempt; no log text is ever copied.
LOG_SIGNALS = (
    ("disk_full", "LOG_DISK_FULL", re.compile(rb"winerror 112\b|no space left on device|enospc|errno 28\b", re.I)),
    ("file_locked", "LOG_FILE_LOCKED", re.compile(rb"winerror 3[23]\b|being used by another process|ebusy|winerror 225\b|contains a virus", re.I)),
    # Before the permissions: Windows also says "access denied" (10013, EACCES) for a port that
    # Hyper-V or WSL has set aside for itself. No folder is to blame, a restart usually frees it.
    ("port_in_use", "LOG_PORT_IN_USE", re.compile(rb"winerror 100(?:48|13)\b|address already in use|eaddrinuse|listen eacces\b|errno 98\b|only one usage of each socket address", re.I)),
    ("permission_denied", "LOG_PERMISSION", re.compile(rb"winerror 5\b|permissionerror|access is denied|eacces|eperm\b", re.I)),
    ("missing_runtime", "LOG_MISSING_MODULE", re.compile(rb"modulenotfounderror|no module named|cannot find module|err_module_not_found|dll load failed", re.I)),
)
_TAIL = 256 * 1024


def _logs():
    logs = getattr(STORAGE, "logs", None)
    return Path(logs) if logs is not None else Path(STORAGE.state_root) / "logs"


def _service_logs():
    logs = _logs()
    renderer = [Path(STORAGE.state_root) / "runtime" / "render-service" / ".local" / "service.log",
                ROOT / "upstream" / "OpenMAIC" / "render-service" / ".local" / "service.log"]
    return {"portal": [logs / "portal.log"], "deeptutor_api": [logs / "deeptutor-backend.log"],
            "deeptutor_ui": [logs / "deeptutor-frontend.log"],
            "openmaic": [logs / "openmaic.stderr.log", logs / "openmaic.stdout.log"],
            "harness": [logs / "harness.log"], "renderer": renderer}


def _log_marks():
    marks = {}
    for files in _service_logs().values():
        for file in files:
            try:
                marks[str(file)] = file.stat().st_size
            except OSError:
                marks[str(file)] = 0
    return marks


def _log_signals(marks):
    """Fixed cause codes per service from what it logged during this attempt."""
    found = {}
    for service, files in _service_logs().items():
        for file in files:
            try:
                size = file.stat().st_size
                start = marks.get(str(file), 0)
                start = 0 if size < start else max(start, size - _TAIL)
                with file.open("rb") as handle:
                    handle.seek(start)
                    chunk = handle.read(_TAIL)
            except OSError:
                continue
            for reason, code, pattern in LOG_SIGNALS:
                if pattern.search(chunk):
                    found.setdefault(service, (reason, code))
                    break
    return found


def _read_portal_output(file):
    try:
        text = file.read_text("utf-8", errors="replace").strip()
        value = json.loads(text[text.index("{"):]) if "{" in text else {}
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def missing_runtime_file():
    """An install-relative file the packaged layout needs but does not have."""
    required = ["scripts/portal_runtime.py", "scripts/deeptutor_runtime.py", "scripts/openmaic_runtime.py",
                "scripts/render_runtime.py", "portal/app.py"]
    for relative in required:
        if not (ROOT / relative).is_file():
            return relative
    runtime = ROOT / "runtime"
    if (runtime / "python").is_dir() and not (runtime / "python" / "python.exe").is_file() and os.name == "nt":
        return "runtime/python/python.exe"
    if (runtime / "node").is_dir() and not any((runtime / "node" / name).is_file()
                                              for name in ("node.exe", "bin/node.exe", "bin/node", "node")):
        return "runtime/node/node.exe"
    manifest = runtime / "native-frontend.json"
    if manifest.is_file():
        try:
            folder = (ROOT / json.loads(manifest.read_text("utf-8"))["root"]).resolve()
            if not folder.is_dir():
                return "runtime/native-frontends"
        except (OSError, ValueError, KeyError, TypeError):
            return "runtime/native-frontend.json"
    elif (runtime / "native-frontends").is_dir():
        return "runtime/native-frontend.json"
    return None


def _holder(port):
    """Name and kind of the program listening on ``port``; no command line."""
    try:
        return _holder_unchecked(port)
    except Exception:
        return None, None


def _in_an_installation(program):
    """Whether a program belongs to a DeepSteam: this one, or another version in its own folder."""
    if command_in_install([program], ROOT):
        return True
    program = Path(program)
    return program.is_absolute() and any(
        (folder / "scripts" / "portal_runtime.py").is_file() and (folder / "portal" / "app.py").is_file()
        for folder in program.parents)


def _holder_unchecked(port):
    import psutil
    try:
        pids = {conn.pid for conn in psutil.net_connections(kind="inet")
                if conn.status == "LISTEN" and conn.laddr.port == port and conn.pid}
    except (psutil.AccessDenied, OSError):
        return None, None
    for pid in pids:
        try:
            process = psutil.Process(pid)
            name = process.name()
            try:
                ours = command_in_install(process.cmdline()[1:], ROOT) or _in_an_installation(process.exe())
            except psutil.AccessDenied:
                ours = False
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            return None, "other"
        safe = name if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,63}", name) else None
        return safe, "deepsteam" if ours else "other"
    return None, None


def _name_holders(services):
    for row in services:
        row["state"] = "port_in_use"
        holder, kind = _holder(row["port"])
        if holder:
            row["holder"] = holder
        if kind:
            row["holder_kind"] = kind


def build_report(portal, returncode, *, log_signals=None, error=None, elapsed=None):
    """Turn the launcher summary or an exception into codes for the window."""
    startup = portal.get("startup") if isinstance(portal, dict) else None
    startup = startup if isinstance(startup, dict) else {}
    reason = str(startup.get("reason") or "")
    ready = returncode == 0 and startup.get("ready") is True
    services = []
    exited = set(startup.get("exited") or []) if isinstance(startup.get("exited"), list) else set()
    for row in startup.get("missing") or []:
        if isinstance(row, dict) and row.get("service") in SERVICE_PORTS and row.get("port") == SERVICE_PORTS[row["service"]]:
            services.append({"service": row["service"], "port": row["port"],
                             "state": "exited" if row["port"] in exited else "not_ready"})
    codes = []
    file = None
    if error is not None:
        reason = _classify_error(error)
        codes.append("DESKTOP_" + type(error).__name__.upper()[:30])
        if reason in ("unknown", "missing_runtime"):
            file = missing_runtime_file()
            reason = "missing_runtime" if file else reason
    elif ready:
        reason = "ok"
    elif reason == "unverified_listener":
        reason = "port_in_use"
        _name_holders(services)
    elif reason == "cancelled":
        pass
    else:
        if reason == "harness_start_failed":
            reason = "service_start_failed"
        elif reason == "startup_check_failed" or reason not in REPORT_REASONS:
            reason = "unknown"
        file = missing_runtime_file()
        signals = log_signals or {}
        names = [row["service"] for row in services]
        matched = next((signals[name] for name in names if name in signals), None)
        if matched is None and reason != "timeout":
            matched = next(iter(signals.values()), None)
        if file:
            reason = "missing_runtime"
            codes.append("FILE_MISSING")
        elif matched:
            reason, code = matched
            codes.append(code)
            if reason == "port_in_use":
                # The others only waited for this one.
                services = [row for row in services if signals.get(row["service"]) == matched] or services
                _name_holders(services)
        if reason == "service_start_failed":
            for row in services:
                row["state"] = "not_started"
    report = {"version": 1, "ok": reason == "ok", "reason": reason, "services": services[:8], "codes": codes[:6]}
    if file:
        report["file"] = file
    if elapsed is not None:
        report["elapsed_seconds"] = round(max(0.0, elapsed), 1)
    return report


def _classify_error(error):
    if isinstance(error, TimeoutError):
        return "lifecycle_busy"
    if isinstance(error, FileNotFoundError):
        return "missing_runtime"
    if isinstance(error, PermissionError):
        return "file_locked" if getattr(error, "winerror", None) in (32, 33) else "permission_denied"
    if isinstance(error, OSError):
        winerror = getattr(error, "winerror", None)
        if winerror in (32, 33, 225):
            return "file_locked"
        if winerror == 112 or getattr(error, "errno", None) == 28:
            return "disk_full"
        if winerror == 5 or getattr(error, "errno", None) in (1, 13):
            return "permission_denied"
    return "unknown"


def report_file():
    return _logs() / "desktop" / "startup-report.json"


def write_report(report, claim, attempt):
    """Best effort; a report must never turn a start into a failure."""
    try:
        target = report_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_record(target, {**report, "claim": claim, "attempt": attempt,
                               "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    except Exception:
        pass


def start_with_report(claim, *, ensure=False, attempt=None):
    """Start (or recheck) services and leave a structured report for the window."""
    if attempt is not None and not re.fullmatch(r"[a-f0-9]{8,32}", attempt):
        attempt = None
    started = time.monotonic()
    outcome = {}
    try:
        code = start_owned(claim, ensure=ensure, outcome=outcome)
        report = build_report(outcome.get("portal") or {}, code, log_signals=outcome.get("log_signals"),
                              elapsed=time.monotonic() - started)
    except Exception as error:  # the window shows a calm explanation instead
        code = 1
        report = build_report({}, 1, error=error, elapsed=time.monotonic() - started)
    if code != 0 and report["reason"] == "ok":
        report.update(ok=False, reason="unknown")
    write_report(report, claim, attempt)
    return code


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
    # A Harness host that ended was started again by the running portal, so it
    # is not in the journal. It carries the launch label of that portal.
    for row in process_rows(STORAGE.process_root / "portal-process.json"):
        label = row.get("desktop_launch")
        if label and owned.get(row["pid"], {}).get("created") == row["created"]:
            owned.update(snapshot(label))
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


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start-owned", "ensure-owned", "stop-owned"))
    parser.add_argument("--claim", required=True)
    parser.add_argument("--attempt", default=None)
    args = parser.parse_args(argv)
    if args.action == "stop-owned":
        return stop_owned(args.claim)
    return start_with_report(args.claim, ensure=args.action == "ensure-owned", attempt=args.attempt)


if __name__ == "__main__":
    sys.exit(main())
