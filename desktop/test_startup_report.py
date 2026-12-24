"""Startup report, fail-fast and crash-recovery fixtures for desktop_runtime.

No service is started and no process is stopped: psutil, subprocesses and the
state folder are replaced by fixtures. These prove the report's shape and its
privacy, not a live Windows start.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import types
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def fake_psutil(alive=None, listeners=(), names=None, commands=None):
    """A tiny psutil: ``alive`` maps pid -> create_time."""
    module = types.ModuleType("psutil")

    class NoSuchProcess(Exception):
        pass

    class AccessDenied(Exception):
        pass

    alive = alive if alive is not None else {}

    class Process:
        def __init__(self, pid):
            if pid not in alive:
                raise NoSuchProcess(pid)
            self.pid = pid

        def create_time(self):
            return alive[self.pid]

        def name(self):
            return (names or {}).get(self.pid, "python.exe")

        def cmdline(self):
            return (commands or {}).get(self.pid, ["X:/elsewhere/program.exe"])

        def exe(self):
            return self.cmdline()[0]

    module.NoSuchProcess, module.AccessDenied, module.Process = NoSuchProcess, AccessDenied, Process
    module.STATUS_ZOMBIE = "zombie"
    # The same surface as desktop/test_runtime.py's stand-in: without a real
    # psutil this module is installed for the whole test session.
    module.wait_procs = lambda procs, timeout=None: ([], [])
    module.net_connections = lambda kind="inet": [
        SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(ip="127.0.0.1", port=port), pid=pid)
        for port, pid in listeners]
    return module


sys.modules.setdefault("psutil", fake_psutil())
import desktop_runtime as runtime  # noqa: E402
import portal_runtime  # noqa: E402


class ReportFixture(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="startup-report-")
        self.addCleanup(self.folder.cleanup)
        self.state = Path(self.folder.name)
        storage = SimpleNamespace(process_root=self.state / "runtime", state_root=self.state, logs=self.state / "logs",
                                  prepare=lambda *paths: [path.mkdir(parents=True, exist_ok=True) for path in paths],
                                  child_environment=lambda: {})
        (self.state / "runtime").mkdir()
        self.enterContext(patch.object(runtime, "STORAGE", storage))
        self.enterContext(patch.dict(sys.modules, {"psutil": fake_psutil()}))

    def psutil(self, **kwargs):
        self.enterContext(patch.dict(sys.modules, {"psutil": fake_psutil(**kwargs)}))


class BuildReportTests(ReportFixture):
    def test_port_held_by_another_program_names_the_program_and_never_its_command(self):
        self.psutil(alive={4242: 1.0}, listeners=[(3791, 4242)], names={4242: "node.exe"},
                    commands={4242: ["C:/Users/me/tool/node.exe", "--token=abc"]})
        portal = {"startup": {"ready": False, "reason": "unverified_listener", "missing": [{"service": "portal", "port": 3791}]}}
        report = runtime.build_report(portal, 1)
        self.assertEqual(report["reason"], "port_in_use")
        self.assertEqual(report["services"], [{"service": "portal", "port": 3791, "state": "port_in_use",
                                               "holder": "node.exe", "holder_kind": "other"}])
        self.assertNotIn("token", json.dumps(report))
        self.assertNotIn("Users", json.dumps(report))

    def test_port_held_by_an_earlier_deepsteam_is_recognized(self):
        from pathlib import PureWindowsPath
        install = PureWindowsPath("X:/DeepSteam")
        self.psutil(alive={77: 1.0}, listeners=[(8011, 77)], names={77: "python.exe"},
                    commands={77: ["python.exe", "X:\\DeepSteam\\scripts\\deeptutor_backend.py"]})
        portal = {"startup": {"ready": False, "reason": "unverified_listener", "missing": [{"service": "deeptutor_api", "port": 8011}]}}
        with patch.object(runtime, "ROOT", install):
            report = runtime.build_report(portal, 1)
        self.assertEqual(report["services"][0]["holder_kind"], "deepsteam")
        self.assertEqual(report["services"][0]["holder"], "python.exe")

    def test_another_version_that_is_still_open_is_called_deepsteam(self):
        portal = {"startup": {"ready": False, "reason": "unverified_listener", "missing": [{"service": "portal", "port": 3791}]}}
        with tempfile.TemporaryDirectory() as folder:
            older = Path(folder, "DeepSteam-r11.7")
            for file in ("scripts/portal_runtime.py", "portal/app.py", "runtime/python/python.exe"):
                (older / file).parent.mkdir(parents=True, exist_ok=True)
                (older / file).write_text("")
            program = str(older / "runtime" / "python" / "python.exe")
            self.psutil(alive={5: 1.0}, listeners=[(3791, 5)], names={5: "python.exe"}, commands={5: [program, "-c", "pass"]})
            self.assertEqual(runtime.build_report(portal, 1)["services"][0]["holder_kind"], "deepsteam")
            (older / "portal" / "app.py").unlink()
            self.assertEqual(runtime.build_report(portal, 1)["services"][0]["holder_kind"], "other", "any other Python")

    def test_a_port_that_windows_set_aside_is_no_question_of_a_folder(self):
        portal = {"startup": {"ready": False, "reason": "service_exited", "exited": [3796],
                              "missing": [{"service": "portal", "port": 3791}, {"service": "harness", "port": 3796}]}}
        with patch.object(runtime, "missing_runtime_file", return_value=None):
            report = runtime.build_report(portal, 1, log_signals={"harness": ("port_in_use", "LOG_PORT_IN_USE")})
        self.assertEqual((report["reason"], report["codes"]), ("port_in_use", ["LOG_PORT_IN_USE"]))
        self.assertEqual(report["services"], [{"service": "harness", "port": 3796, "state": "port_in_use"}])

    def test_exited_service_with_a_lock_signal_reports_file_locked(self):
        portal = {"startup": {"ready": False, "reason": "service_exited", "exited": [8011],
                              "missing": [{"service": "deeptutor_api", "port": 8011}, {"service": "deeptutor_ui", "port": 3792}]}}
        with patch.object(runtime, "missing_runtime_file", return_value=None):
            report = runtime.build_report(portal, 1, log_signals={"deeptutor_api": ("file_locked", "LOG_FILE_LOCKED")})
        self.assertEqual(report["reason"], "file_locked")
        self.assertEqual(report["codes"], ["LOG_FILE_LOCKED"])
        self.assertEqual([row["state"] for row in report["services"]], ["exited", "not_ready"])

    def test_missing_program_file_wins_over_a_generic_failure(self):
        portal = {"startup": {"ready": False, "reason": "service_start_failed", "missing": [{"service": "openmaic", "port": 3793}]}}
        with patch.object(runtime, "missing_runtime_file", return_value="runtime/node/node.exe"):
            report = runtime.build_report(portal, 1)
        self.assertEqual((report["reason"], report["file"]), ("missing_runtime", "runtime/node/node.exe"))

    def test_timeout_names_only_services_that_are_not_ready(self):
        portal = {"startup": {"ready": False, "reason": "timeout", "missing": [{"service": "openmaic", "port": 3793}, {"service": "evil", "port": 1}]}}
        with patch.object(runtime, "missing_runtime_file", return_value=None):
            report = runtime.build_report(portal, 1, log_signals={"portal": ("permission_denied", "LOG_PERMISSION")})
        self.assertEqual(report["reason"], "timeout", "an unrelated service's log does not explain a timeout")
        self.assertEqual(report["services"], [{"service": "openmaic", "port": 3793, "state": "not_ready"}])

    def test_ready_and_exceptions(self):
        self.assertEqual(runtime.build_report({"startup": {"ready": True, "reason": "ready"}}, 0)["reason"], "ok")
        self.assertEqual(runtime.build_report({}, 1, error=TimeoutError("Another DeepSteam lifecycle operation"))["reason"], "lifecycle_busy")
        self.assertEqual(runtime.build_report({}, 1, error=PermissionError(13, "C:/Users/me"))["reason"], "permission_denied")
        locked = OSError(13, "busy")
        locked.winerror = 32
        self.assertEqual(runtime.build_report({}, 1, error=locked)["reason"], "file_locked")
        full = OSError(28, "No space")
        self.assertEqual(runtime.build_report({}, 1, error=full)["reason"], "disk_full")
        with patch.object(runtime, "missing_runtime_file", return_value=None):
            report = runtime.build_report({}, 1, error=ValueError("sk-secret C:/Users/me"))
        self.assertEqual(report["reason"], "unknown")
        self.assertNotIn("secret", json.dumps(report))


class LogSignalTests(ReportFixture):
    def test_only_text_written_during_this_attempt_counts_and_none_is_copied(self):
        logs = self.state / "logs"
        logs.mkdir()
        (logs / "portal.log").write_bytes(b"old: PermissionError: [WinError 5] Access is denied\n")
        marks = runtime._log_marks()
        self.assertEqual(runtime._log_signals(marks), {}, "an earlier failure is not this one")
        with (logs / "portal.log").open("ab") as handle:
            handle.write(b"OSError: [WinError 32] The process cannot access the file because it is being used by another process: 'C:/Users/me/x'\n")
        self.assertEqual(runtime._log_signals(marks), {"portal": ("file_locked", "LOG_FILE_LOCKED")})
        (logs / "openmaic.stderr.log").write_bytes(b"Error: Cannot find module 'next'\n")
        self.assertEqual(runtime._log_signals(marks)["openmaic"], ("missing_runtime", "LOG_MISSING_MODULE"))

    def test_a_rotated_log_is_read_from_its_start(self):
        logs = self.state / "logs"
        logs.mkdir()
        (logs / "harness.log").write_bytes(b"x" * 1000)
        marks = runtime._log_marks()
        (logs / "harness.log").write_bytes(b"listen EADDRINUSE: address already in use 127.0.0.1:3796\n")
        self.assertEqual(runtime._log_signals(marks), {"harness": ("port_in_use", "LOG_PORT_IN_USE")})


    def test_the_words_of_windows_for_a_port_it_keeps(self):
        logs = self.state / "logs"
        logs.mkdir()
        for said in ("Error: listen EACCES: permission denied 127.0.0.1:3796",
                     "PermissionError: [WinError 10013] 以一种访问权限不允许的方式做了一个访问套接字的尝试。",
                     ("ERROR:    [Errno 13] error while attempting to bind on address ('127.0.0.1', 3791): "
                      "[winerror 10013] an attempt was made to access a socket in a way forbidden by its access permissions")):
            (logs / "harness.log").write_text(said + "\n", encoding="utf-8")
            self.assertEqual(runtime._log_signals({}), {"harness": ("port_in_use", "LOG_PORT_IN_USE")}, said)
        (logs / "harness.log").write_text("Error: EACCES: permission denied, mkdir 'C:/x'\n", encoding="utf-8")
        self.assertEqual(runtime._log_signals({}), {"harness": ("permission_denied", "LOG_PERMISSION")})


class MissingFileTests(unittest.TestCase):
    def test_packaged_layout_names_the_missing_file_relative_to_the_install(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for relative in ("scripts/portal_runtime.py", "scripts/deeptutor_runtime.py", "scripts/openmaic_runtime.py",
                             "scripts/render_runtime.py", "portal/app.py"):
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).write_text("")
            with patch.object(runtime, "ROOT", root):
                self.assertIsNone(runtime.missing_runtime_file(), "a source checkout is not a broken install")
                (root / "runtime" / "node").mkdir(parents=True)
                self.assertEqual(runtime.missing_runtime_file(), "runtime/node/node.exe")
                (root / "runtime" / "node" / "node.exe").write_text("")
                (root / "runtime" / "native-frontend.json").write_text(json.dumps({"root": "runtime/native-frontends/gone"}))
                self.assertEqual(runtime.missing_runtime_file(), "runtime/native-frontends")
                (root / "portal" / "app.py").unlink()
                self.assertEqual(runtime.missing_runtime_file(), "portal/app.py")


class StartWithReportTests(ReportFixture):
    def run_start(self, portal_output, returncode=1, attempt="0123456789abcdef"):
        def fake_run(command, **kwargs):
            kwargs["stdout"].write(json.dumps(portal_output).encode())
            return SimpleNamespace(returncode=returncode)
        with patch.object(runtime, "snapshot", return_value={}), patch.object(runtime.subprocess, "run", side_effect=fake_run), \
                patch.object(runtime, "missing_runtime_file", return_value=None):
            code = runtime.start_with_report("123-456", attempt=attempt)
        return code, json.loads(runtime.report_file().read_text("utf-8"))

    def test_report_carries_claim_attempt_and_codes_only(self):
        portal = {"services": [{"service": "openmaic_runtime.py", "exit_code": 1}],
                  "startup": {"ready": False, "reason": "service_start_failed", "missing": [{"service": "openmaic", "port": 3793}]},
                  "listeners": [{"host": "127.0.0.1", "port": 3793, "pid": 99}], "token": "sk-should-not-appear",
                  "timings": [{"service": "portal", "elapsed_seconds": 1.0}]}
        code, report = self.run_start(portal)
        self.assertEqual(code, 1)
        self.assertEqual((report["claim"], report["attempt"], report["version"]), ("123-456", "0123456789abcdef", 1))
        self.assertEqual(report["reason"], "service_start_failed")
        self.assertEqual(report["services"], [{"service": "openmaic", "port": 3793, "state": "not_started"}])
        self.assertEqual(set(report), {"version", "ok", "reason", "services", "codes", "elapsed_seconds", "claim", "attempt", "at"})
        self.assertNotIn("sk-should-not-appear", json.dumps(report))
        self.assertFalse(list((self.state / "runtime" / "desktop-claims").glob("*.portal-output")), "the launcher output is removed")

    def test_successful_start_reports_ok_and_bad_attempt_ids_are_dropped(self):
        code, report = self.run_start({"startup": {"ready": True, "reason": "ready"}}, returncode=0, attempt="../../x")
        self.assertEqual((code, report["ok"], report["reason"], report["attempt"]), (0, True, "ok", None))

    def test_lock_timeout_becomes_a_calm_busy_report(self):
        with patch.object(runtime, "start_owned", side_effect=TimeoutError("Another DeepSteam lifecycle operation is still running")):
            self.assertEqual(runtime.main(["start-owned", "--claim", "1-2", "--attempt", "abcdef12"]), 1)
        report = json.loads(runtime.report_file().read_text("utf-8"))
        self.assertEqual((report["reason"], report["attempt"], report["codes"]), ("lifecycle_busy", "abcdef12", ["DESKTOP_TIMEOUTERROR"]))

    def test_a_report_write_failure_never_changes_the_start_result(self):
        with patch.object(runtime, "start_owned", return_value=0), patch.object(runtime, "atomic_record", side_effect=PermissionError()):
            self.assertEqual(runtime.start_with_report("1-2", attempt="abcdef12"), 0)


class CrashRecoveryTests(ReportFixture):
    def journal(self, claim, rows, launch="a" * 32):
        folder = self.state / "runtime" / "desktop-claims"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / (claim + ".json")).write_text(json.dumps({"claim": claim, "launch": launch, "processes": rows}))
        return folder / (claim + ".json")

    def test_services_of_a_crashed_window_are_adopted_so_quit_stops_them(self):
        crashed = self.journal("111-1000", [{"pid": 501, "created": 5.0}])
        live = self.journal("222-2000", [{"pid": 601, "created": 6.0}], launch="b" * 32)
        # The live window's process started at 2.0 s; the crashed one is gone.
        self.psutil(alive={222: 2.0})
        adopted = runtime.adopt_orphaned_claims("333-3000")
        self.assertEqual(list(adopted), [501])
        self.assertFalse(crashed.exists())
        self.assertTrue(live.exists(), "a running window keeps its services")

    def test_a_browser_session_portal_blocks_adoption(self):
        crashed = self.journal("111-1000", [{"pid": 501, "created": 5.0}])
        (self.state / "runtime" / "portal-process.json").write_text(json.dumps({"pid": 700, "created": 7.0}))
        self.psutil(alive={700: 7.0})
        self.assertEqual(runtime.adopt_orphaned_claims("333-3000"), {})
        self.assertTrue(crashed.exists())

    def test_start_records_adopted_rows_in_the_new_claim(self):
        self.journal("111-1000", [{"pid": 501, "created": 5.0}])
        with patch.object(runtime, "snapshot", return_value={}), \
                patch.object(runtime.subprocess, "run", return_value=SimpleNamespace(returncode=0)):
            self.assertEqual(runtime.start_owned("333-3000"), 0)
        state = json.loads(runtime.claim_file("333-3000").read_text())
        self.assertEqual([row["pid"] for row in state["processes"]], [501])


class FailFastTests(unittest.TestCase):
    """A service that died must end the wait at once, not after 180 s."""

    def setUp(self):
        self.clock = 0.0
        for item in (patch.object(portal_runtime, "harness_installed", return_value=True),
                     patch.object(portal_runtime.time, "monotonic", side_effect=lambda: self.clock),
                     patch.object(portal_runtime.time, "sleep", side_effect=self.sleep)):
            item.start()
            self.addCleanup(item.stop)

    def sleep(self, seconds):
        self.clock += seconds

    def test_exited_service_is_reported_with_its_port_without_waiting_out_the_deadline(self):
        status = {"healthy": True, "services": {"services": {"deeptutor": {"ok": True}, "openmaic": {"ok": False}}},
                  "auxiliary_http": {"deeptutor_ui": True, "renderer": True, "harness": True},
                  "listeners": [{"host": "127.0.0.1", "port": port, "pid": port} for port in portal_runtime.SERVICE_PORTS.values() if port != 3793]}
        owned = {port: {port} for port in portal_runtime.SERVICE_PORTS.values() if port != 3793}
        with patch.object(portal_runtime, "status", return_value=status), \
                patch.object(portal_runtime, "recorded_processes", return_value=(owned, {3793})):
            result = portal_runtime.wait_for_startup(timeout=180)
        self.assertEqual((result["reason"], result["exited"]), ("service_exited", [3793]))
        self.assertLess(self.clock, 1)


if __name__ == "__main__":
    unittest.main()
