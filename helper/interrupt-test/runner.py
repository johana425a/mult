"""DeepSteam Windows fault injection, confined to one disposable installation."""
from __future__ import annotations

import _winapi
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time
import traceback
import uuid
import zipfile

import psutil
import pywintypes
import win32api
import win32con
import win32file
import win32job
import win32process
import win32service

API = "http://127.0.0.1:8011"
PORTS = {3791, 3792, 3793, 3794, 3796, 8011}
EXE = "runtime/desktop/DeepSteam Desktop.exe"
MIGRATION = "scripts/previous_install_migration.py"
JOURNAL = "data/.previous-install/journal.json"
CASES = ("first", "chat", "book")
APP_DIRS = {"scripts", "integration", "portal", "runtime-dependencies"}
RUNTIME = {"chromium", "deeptutor-packages", "desktop", "ffmpeg", "harness",
           "native-frontends", "native-frontend.json", "node", "openmaic-standalone",
           "python", "render-service", "tiktoken-cache", "pglite"}
ROOT_FILES = {".deepsteam-installed", "RELEASE-IDENTITY.json", "DeepSteam.ico"}


class Blocked(Exception):
    """Only constant reason identifiers go into reports."""


def require(condition, reason):
    if not condition:
        raise Blocked(reason)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def poll_json(path):
    """Observe a live JSON file without preventing the writer's atomic replace."""
    share = win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE
    try:
        handle = win32file.CreateFile(str(path), win32con.GENERIC_READ, share, None,
                                      win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None)
        try:
            size = win32file.GetFileSize(handle)
            if not size:
                return {}
            _, data = win32file.ReadFile(handle, size)
        finally:
            handle.Close()
        return json.loads(data.decode("utf-8-sig"))
    except pywintypes.error as error:
        if error.winerror not in (2, 3, 5, 32, 33):
            raise
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass
    # Only the bounded observation loops retry. Verification still uses read().
    return {}


def plain(path):
    info = path.lstat()
    require(not (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT),
            "reparse_point")
    return info


def safe_root(path):
    require(path.is_absolute() and re.fullmatch(r"[a-zA-Z]:", path.drive)
            and ".." not in path.parts, "not_local")
    for current in reversed([path, *path.parents]):
        require(stat.S_ISDIR(plain(current).st_mode), "bad_parent")
    return path.resolve(strict=True)


def selected(rel):
    parts = rel.parts
    return (rel.as_posix() in ROOT_FILES or parts[0] in APP_DIRS or
            (len(parts) >= 2 and parts[0] == "runtime" and parts[1] in RUNTIME and
             parts[1:3] not in {("openmaic-standalone", "data"), ("render-service", ".local")}))


def unpack(value):
    return base64.b64decode(value, validate=True).decode("utf-8")


def relative(value):
    path = Path(unpack(value))
    require(not path.anchor and path.parts and ".." not in path.parts and
            not any(":" in p or p.endswith((" ", ".")) or os.path.isreserved(p)
                    for p in path.parts), "invalid_manifest_path")
    return path


def stage(install, destination):
    """Read exactly the static files listed by the Windows installer, never user state."""
    manifest = install / ".deepsteam-uninstall-manifest"
    plain(manifest)
    lines = manifest.read_text(encoding="utf-8-sig").splitlines()
    require(lines[0] == "DeepSteamUninstallV1", "unknown_manifest")
    require(Path(unpack(lines[2])) == install, "wrong_installation")
    version = unpack(lines[3])
    files = {}
    links = {}
    dirs = set()
    for line in lines[4:]:
        if line.startswith("J\t"):
            _, encoded, target = line.split("\t")
            link, dest = relative(encoded), relative(target)
            require(link.parts[:2] == dest.parts[:2] == ("runtime", "openmaic-standalone")
                    and "node_modules" in link.parts and link not in links, "invalid_junction")
            links[link] = dest
            continue
        if not line.startswith("F\t"):
            continue
        _, encoded, expected, size = line.split("\t")
        rel = relative(encoded)
        if not selected(rel):
            continue
        require(rel not in files and int(size) >= 0, "bad_manifest_entry")
        files[rel] = (expected.lower(), int(size))
        dirs.update(rel.parents)
    for mandatory in (EXE, MIGRATION, "runtime/python/python.exe", ".deepsteam-installed",
                      "runtime/desktop/resources/app.asar", "runtime/native-frontend.json"):
        require(Path(mandatory) in files, "unsupported_build")
    total = sum(n for _, n in files.values())
    require(shutil.disk_usage(destination.parent).free > total + 2 * 1024**3, "disk_space")
    require(max(len(str(destination / rel)) for rel in files) < 260, "windows_path_limit")
    for rel in sorted(dirs, key=lambda d: len(d.parts)):
        require(stat.S_ISDIR(plain(install / rel).st_mode), "bad_package_directory")
        (destination / rel).mkdir()

    def copy(rel):
        src, dst = install / rel, destination / rel
        data = plain(src)
        expected, size = files[rel]
        require(stat.S_ISREG(data.st_mode) and data.st_size == size, "modified_program_file")
        # Never link files to the installed program. Hash what was actually copied.
        shutil.copyfile(src, dst)
        require(digest(dst) == expected, "modified_program_file")

    with ThreadPoolExecutor(6) as threads:
        for _ in threads.map(copy, files):
            pass
    # pnpm uses directory junctions. Recreate them *only between copied folders*.
    # Never follow the installed junctions, even when their targets look local.
    for rel, dest in links.items():
        require(dest in dirs and rel not in dirs and rel not in files, "bad_link_target")
        (destination / rel).parent.mkdir(parents=True, exist_ok=True)
    for rel, dest in links.items():
        link, target = destination / rel, destination / dest
        require(safe_root(link.parent) == link.parent and safe_root(target) == target,
                "wrong_junction_parent")
        _winapi.CreateJunction(str(target), str(link))
        require(link.resolve(strict=True) == target, "wrong_junction_target")
    require((destination / ".deepsteam-installed").read_text(encoding="utf-8-sig")
            .splitlines()[0].strip() == "DeepSteam " + version, "wrong_version")
    return {"version": version, "verified_files": len(files), "bytes": total, "junctions": len(links),
            "desktop_sha256": files[Path(EXE)][0]}


def child_env(work):
    # Do not inherit user credentials, model configuration, browser profiles or startup hooks.
    keys = ("SYSTEMROOT", "WINDIR", "COMSPEC", "OS", "PATHEXT", "PROCESSOR_ARCHITECTURE",
            "NUMBER_OF_PROCESSORS", "PROGRAMFILES", "PROGRAMFILES(X86)", "COMMONPROGRAMFILES")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    system = Path(env["SYSTEMROOT"])
    binary = system / "System32"
    env["PATH"] = os.pathsep.join(map(str, [binary, system, binary / "WindowsPowerShell/v1.0"]))
    for key, name in {"APPDATA": "roaming", "LOCALAPPDATA": "local", "TEMP": "tmp",
                      "TMP": "tmp", "USERPROFILE": "home", "HOME": "home",
                      "CODEX_HOME": "codex", "XDG_CONFIG_HOME": "config"}.items():
        path = work / "profile" / name
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    env["HOMEDRIVE"], env["HOMEPATH"] = os.path.splitdrive(env["USERPROFILE"])
    env.update(NO_PROXY="127.0.0.1,localhost,::1", PYTHONDONTWRITEBYTECODE="1",
               NEXT_TELEMETRY_DISABLED="1", HF_HUB_OFFLINE="1")
    return env


def listeners():
    return [(c.laddr.port, c.pid) for c in psutil.net_connections(kind="tcp")
            if c.status == psutil.CONN_LISTEN and c.laddr.port in PORTS | {3795}]


def free_ports():
    require(not listeners(), "port_in_use")


def point_storage(work, state, source):
    """The official --source pins the migration. Never allow automatic discovery."""
    free_ports()
    app = work / "app"
    state.mkdir()
    require(source in (work / "empty", work / "donor") and not (source / "deepsteam-storage.json").exists(),
            "not_fixture")
    (app / "deepsteam-storage.json").write_text(
        json.dumps({"version": 1, "state_root": str(state)}), encoding="utf-8")
    subprocess.run([str(app / "runtime/python/python.exe"), "-I", "-B", str(app / MIGRATION),
                    "profile", "--source", str(source)], cwd=app, env=child_env(work),
                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                   check=True, timeout=90)
    check_storage(work, state, "none" if source.name == "empty" else "profile_done")


def check_storage(work, state, required=None):
    require(state in {work / "state", work / "donor"}, "invalid_state")
    require(safe_root(state) == state and safe_root(work / "app") == work / "app", "unsafe_storage")
    config = read(work / "app" / "deepsteam-storage.json")
    require(config == {"version": 1, "state_root": str(state)}, "wrong_storage")
    journal = read(state / JOURNAL)
    valid = {"none"} if state.name == "donor" else {"profile_done", "copying", "done"}
    require(journal["version"] == 1 and journal["state"] in valid
            and (required is None or required == journal["state"]), "invalid_journal")
    if state.name == "state":
        source = journal["source"]
        donor = work / "donor"
        require(all(Path(source[k]) == donor for k in ("program_root", "state_root"))
                and safe_root(donor) == donor, "foreign_source")


def wait_until(predicate, timeout, reason):
    stop = time.monotonic() + timeout
    while time.monotonic() < stop:
        if predicate():
            return
        time.sleep(0.05)
    raise Blocked(reason)


class Desktop:
    """Create suspended, join a private non-breakaway Job, only then resume."""
    def __init__(self, work, state, desk):
        self.job = None
        self.proc = None
        self.state = state
        self.killed = False
        check_storage(work, state)
        free_ports()
        app = work / "app"
        self.events = state / "logs/desktop/startup-events.jsonl"
        self.offset = self.events.stat().st_size if self.events.exists() else 0
        self.job = win32job.CreateJobObject(None, "DeepSteamCheck-" + uuid.uuid4().hex)
        try:
            limits = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
            limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, limits)
            si = win32process.STARTUPINFO()
            si.lpDesktop = "WinSta0\\" + desk
            argv = [str(app / EXE), "--install-root=" + str(app), "--background"]
            self.proc, thread, self.pid, _ = win32process.CreateProcess(
                argv[0], subprocess.list2cmdline(argv), None, None, False,
                win32con.CREATE_SUSPENDED | win32con.CREATE_UNICODE_ENVIRONMENT,
                child_env(work), str(app), si)
            try:
                win32job.AssignProcessToJobObject(self.job, self.proc)
                require(win32job.IsProcessInJob(self.proc, self.job), "job_assignment")
                win32process.ResumeThread(thread)
            except BaseException:
                win32api.TerminateProcess(self.proc, 1)
                raise
            finally:
                thread.Close()
        except BaseException:
            self.close()
            raise

    def owns_services(self):
        require(self.proc and win32process.GetExitCodeProcess(self.proc) == 259,
                "desktop_exited")
        bound = listeners()
        for _, pid in bound:
            require(pid, "unknown_listener")
            process = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION, False, pid)
            try:
                require(win32job.IsProcessInJob(process, self.job), "foreign_listener")
            finally:
                process.Close()
        return PORTS.issubset({port for port, _ in bound})

    def ready(self):
        def check():
            if win32process.GetExitCodeProcess(self.proc) != 259:
                raise Blocked("desktop_exited")
            result = self.state / "logs/desktop/startup-report.json"
            report = poll_json(result)
            current = report.get("claim", "").startswith(f"{self.pid}-")
            if current and not report["ok"]:
                raise Blocked("startup_" + report["reason"])
            if not self.events.exists():
                return False
            with self.events.open("rb") as f:
                f.seek(self.offset)
                loaded = any(b'"phase":"page_loaded"' in line and b'"desktop-scheme"' in line
                             for line in f)
            if not loaded:
                return False
            return current and self.owns_services()
        wait_until(check, 180, "desktop_not_ready")

    def kill(self):
        require(self.job and not self.killed and win32process.GetExitCodeProcess(self.proc) == 259,
                "target_not_running")
        win32job.TerminateJobObject(self.job, 97)
        def empty():
            return win32job.QueryInformationJobObject(
                self.job, win32job.JobObjectBasicAccountingInformation)["ActiveProcesses"] == 0
        wait_until(empty, 30, "job_not_empty")
        self.killed = True
        # The Windows TCP owner table may briefly outlive a terminated Job.
        # Wait only here. A foreign listener is never stopped or reused.
        wait_until(lambda: not listeners(), 8, "ports_not_released")

    def close(self):
        if self.job is not None:
            self.job.Close()
            self.job = None
        if self.proc is not None:
            self.proc.Close()
            self.proc = None


@contextmanager
def private_desktop():
    station = win32service.GetProcessWindowStation()
    require(win32service.GetUserObjectInformation(station, 2) == "WinSta0", "no_desktop_session")
    name = "DSIT-" + uuid.uuid4().hex
    handle = win32service.CreateDesktop(name, 0, 0xC7, None)
    try:
        require(win32service.GetUserObjectInformation(handle, 2) == name, "private_desktop_failed")
        yield name
    finally:
        handle.CloseDesktop()


def data_files(state):
    for name in ("data", "runtime/deeptutor-home", "runtime/harness-state/profile"):
        root = state / name
        if not root.exists():
            continue
        def stop(error):
            raise error
        for folder, dirs, files in os.walk(root, onerror=stop):
            base = Path(folder)
            plain(base)
            if base == root and name == "data" and ".previous-install" in dirs:
                dirs.remove(".previous-install")
            for entry in dirs:
                plain(base / entry)
            for file in files:
                path = base / file
                require(stat.S_ISREG(plain(path).st_mode), "non_file")
                yield path.relative_to(state)


def backup(work, state, label, report):
    """Offline backup of generated test rows and any WAL, verified before launching."""
    require(state in {work / "donor", work / "state", work / "input"}, "backup_scope")
    require(safe_root(state) == state, "unsafe_backup")
    archive = work / ("before-" + label + ".zip")
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as z:
        for rel in data_files(state):
            z.write(state / rel, rel.as_posix())
    with zipfile.ZipFile(archive) as z:
        require(z.namelist(), "empty_backup")
        for name in z.namelist():
            with z.open(name) as member:
                expected = hashlib.file_digest(member, "sha256").hexdigest()
            require(digest(state / name) == expected, "backup_verification")
    report["backups"][label] = {"name": archive.name, "sha256": digest(archive),
                                "files": len(z.namelist())}


def recovered_files(work, scenario):
    """Distinguish inaccessible records from missing ones, with the app stopped."""
    from contextlib import closing
    import sqlite3

    prefix = "data/deeptutor/.deeptutor/data/user/"
    state = work / "state"
    db = state / prefix / "chat_history.db"
    checks = {"disk_conversation": False}
    try:
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
            rows = conn.execute(
                "SELECT role,content FROM messages WHERE session_id=? ORDER BY id",
                (scenario.session,),
            ).fetchall()
        checks["disk_conversation"] = rows == [
            ("user", scenario.provider.prompts[0]), ("assistant", scenario.provider.replies[0])]
    except sqlite3.Error:
        pass
    # The fixture stores no installation paths in these JSON documents.
    folders = {"disk_notes": "notebook/*.json",
               "disk_progress": "book/*/progress.json",
               "disk_pages": "book/*/pages/*.json"}
    with zipfile.ZipFile(work / "before-first.zip") as saved:
        for key, pattern in folders.items():
            matches = [name for name in saved.namelist()
                       if Path(name).match(prefix + "workspace/" + pattern)]
            try:
                checks[key] = bool(matches) and all(
                    read(state / name) == json.loads(saved.read(name)) for name in matches)
            except (OSError, ValueError):
                checks[key] = False
    return checks


def collect(work, report, scenario, desk):
    donor, state = work / "donor", work / "state"
    desktop = None
    def guard():
        require(desktop is not None and desktop.owns_services(), "services_unavailable")
        return True

    def start(folder, *, wait=True):
        nonlocal desktop
        scenario.state = folder
        desktop = Desktop(work, folder, desk)
        if wait:
            desktop.ready()

    def stop():
        nonlocal desktop
        if desktop:
            try:
                if not desktop.killed:
                    desktop.kill()
            finally:
                desktop.close()
                desktop = None

    scenario.guard = guard
    try:
        # Only the donor bootstrap receives an empty, explicit source.
        (work / "empty").mkdir()
        point_storage(work, donor, work / "empty")
        start(donor)
        scenario.prepare(API)
        report["baseline"] = scenario.baseline(API)
        require(report["baseline"]["status"] == "PASS", "baseline_mismatch")
        stop()
        shutil.copyfile(work / "app/.deepsteam-installed", donor / ".deepsteam-installed")

        # Give the real copier an observable interval even on a fast SSD.
        probes = donor / "data/deeptutor/interrupt-test"
        probes.mkdir()
        for number in range(256):
            (probes / f"probe-{number}.txt").write_bytes((f"sample {number}\n" * 1024).encode())
        report["phase"] = "first"
        backup(work, donor, "first", report)
        point_storage(work, state, donor)
        start(state, wait=False)

        def copying():
            entry = poll_json(state / JOURNAL).get("items", {}).get("learning-content", {})
            stage_dir = state / "data/.previous-install/staging/learning-content"
            return entry.get("state") == "copying" and stage_dir.is_dir()

        wait_until(copying, 45, "copy_not_observed")
        desktop.kill()
        marker = read(state / JOURNAL)["items"]["learning-content"]["state"]
        require(marker == "copying", "missed_first_kill")
        report["cuts"]["first"] = "learning-content/copying"
        stop()
        try:
            start(state)
            check_storage(work, state, "done")
            outcome = scenario.baseline(API)
            outcome["checks"]["desktop_reopened"] = True
        except Blocked as error:
            # A desktop startup rejection following a verified cut is a failure.
            if not str(error).startswith(("startup_", "desktop_exited", "desktop_not_ready")):
                raise
            log = state / "logs/harness.log"
            mismatch = (log.exists() and
                        b"and cwd identify" in log.read_bytes() and b"corrupt session log" in log.read_bytes())
            outcome = {"checks": {"desktop_reopened": False}, "error": str(error),
                       "session_directory_mismatch": mismatch, "records_in_ui": "NOT RUN"}
        finally:
            stop()
        outcome["checks"]["migration_done"] = read(state / JOURNAL)["state"] == "done"
        outcome["checks"].update(recovered_files(work, scenario))
        copied = state / "data/deeptutor/interrupt-test"
        outcome["checks"]["probe_integrity"] = all(
            (copied / p.name).is_file() and digest(copied / p.name) == digest(p)
            for p in probes.iterdir())
        outcome["checks"]["donor_unchanged"] = same_backup(work / "before-first.zip", donor)
        outcome["status"] = "PASS" if all(outcome["checks"].values()) else "FAIL"
        report["results"]["first"] = outcome
        # Continue on the original, verified *test* workspace, preserving the
        # failed migration entirely, including all original Harness headers.
        require(outcome["checks"]["donor_unchanged"], "unsafe_fixture")
        state = donor
        (work / "app/deepsteam-storage.json").write_text(
            json.dumps({"version": 1, "state_root": str(donor)}), encoding="utf-8")
        check_storage(work, state, "none")
        for case in ("chat", "book"):
            report["phase"] = case
            backup(work, state, case, report)
            start(state)
            require(scenario.baseline(API)["status"] == "PASS", "pre_interrupt_mismatch")
            scenario.interrupt(API, case, desktop.kill)
            require(desktop.killed, "interruption_not_observed")
            report["cuts"][case] = {"chat": "chat_stream", "book": "chapter_generating"}[case]
            stop()
            start(state)
            report["results"][case] = scenario.verify(API, case)
            stop()
        report["phase"] = "finished"
    finally:
        stop()


def same_backup(archive, state):
    with zipfile.ZipFile(archive) as z:
        if {p.as_posix() for p in data_files(state)} != set(z.namelist()):
            return False
        for name in z.namelist():
            with z.open(name) as member:
                if digest(state / name) != hashlib.file_digest(member, "sha256").hexdigest():
                    return False
    return True


def run():
    install = safe_root(Path(sys.argv[1]))
    drive = sys.argv[2]
    require(re.fullmatch(r"[A-Za-z]", drive), "invalid_drive")
    scratch = drive + ":\\"
    require(win32file.GetDriveType(scratch) == win32file.DRIVE_FIXED and
            win32api.GetVolumeInformation(scratch)[-1] == "NTFS", "local_ntfs_required")
    work = safe_root(Path(scratch)) / ("ds-it-" + secrets.token_hex(3))
    work.mkdir()
    print(f"Test folder: {work}", flush=True)
    report = {"fixture": "offline-loopback", "phase": "setup", "backups": {}, "cuts": {},
              "results": {name: {"status": "NOT RUN"} for name in CASES}}
    started = time.monotonic()
    try:
        sys.path.insert(0, str(Path(__file__).parent))
        from scenario import Scenario
        report["scripts"] = {
            name: digest(Path(__file__).parent / name)
            for name in ("runner.py", "scenario.py", "fixture.py", "run.ps1")
        }
        free_ports()
        (work / "workspace").mkdir()
        inputs = work / "input/data"
        inputs.mkdir(parents=True)
        with Scenario(work) as scenario, private_desktop() as desk:
            (inputs / "fixture.json").write_text(json.dumps({
                "messages": scenario.provider.prompts, "answers": scenario.provider.replies,
                "chapters": scenario.provider.chapters, "paragraphs": scenario.provider.paragraphs,
                "note": scenario.note, "margin": scenario.margin,
            }), encoding="utf-8")
            backup(work, work / "input", "setup", report)
            report["app"] = stage(install, work / "app")
            print("Program copy verified", flush=True)
            collect(work, report, scenario, desk)
    except Exception as error:
        # Do not copy log lines, command lines, HTTP bodies, environment or credentials.
        reason = str(error) if type(error) in (Blocked, RuntimeError) else type(error).__name__
        if not re.fullmatch(r"[A-Za-z0-9_]{1,56}", reason):
            reason = type(error).__name__
        report["error"] = {"reason": reason, "where": [
            f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(error.__traceback__)
            if Path(f.filename).parent == Path(__file__).parent]}
        if report["phase"] in CASES and report["results"][report["phase"]]["status"] == "NOT RUN":
            report["results"][report["phase"]] = {"status": "BLOCKED"}
    finally:
        report["seconds"] = round(time.monotonic() - started, 2)
        results = {v["status"] for v in report["results"].values()}
        report["status"] = ("FAIL" if "FAIL" in results else "PASS"
                            if results == {"PASS"} and "error" not in report else "BLOCKED")
        (work / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
        print(report["status"], work / "report.json", flush=True)
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(run())

