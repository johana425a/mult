"""Offline lifecycle regression tests. Real service, network and desktop calls are disabled."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import deeptutor_runtime as dt
import desktop_runtime as desktop
import harness_runtime as harness
import openmaic_runtime as classroom
import portal_runtime as portal
import render_runtime as renderer
import repair_bundle
import runtime_lifecycle as lifecycle
from storage_paths import StoragePaths


class LifecycleTests(unittest.TestCase):
    def replace(self, obj, name, **kwargs):
        return self.enterContext(patch.object(obj, name, **kwargs))

    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory())).resolve()
        storage = StoragePaths(ROOT, temp, True)
        folder = storage.process_root
        storage.prepare(folder / "harness-state", storage.logs)
        self.enterContext(patch.dict(os.environ, {"DEEPSTEAM_DESKTOP_LAUNCH": ""}))
        for module in (dt, desktop, harness, portal, classroom, renderer):
            self.replace(module, "STORAGE", new=storage)
        for module in (dt, portal, classroom, renderer):
            self.replace(module, "STATE", new=folder / module.STATE.name)
        self.replace(dt, "LOGS", new=storage.logs)
        self.replace(harness, "STATE", new=folder / "harness-state")
        self.replace(harness, "RECORD", new=harness.STATE / "runtime.json")
        self.replace(harness, "TOKEN", new=harness.STATE / "control-token")
        self.replace(StoragePaths, "child_environment", return_value={})
        self.replace(repair_bundle, "apply_pending", return_value=[])
        self.replace(portal, "configure_tokenizer_cache")
        self.replace(dt, "initialize", return_value=False)
        self.replace(dt, "resolve_frontend", return_value=NS(
            command=["node", str(ROOT / "runtime" / "native-frontends" / "test" / "server.js")], cwd=temp))
        self.replace(dt, "status", return_value={"ok": True})
        self.replace(dt, "probe", return_value=200)
        self.socket = self.replace(socket, "socket").return_value.__enter__.return_value
        self.socket.connect_ex.return_value = 10061
        self.popen = self.replace(subprocess, "Popen", side_effect=AssertionError("real startup blocked"))
        self.run = self.replace(subprocess, "run", side_effect=AssertionError("real command blocked"))
        self.replace(psutil, "net_connections", return_value=[])
        self.replace(psutil, "wait_procs", return_value=([], []))
        self.processes = {}
        self.replace(psutil, "Process", side_effect=self.lookup)
        self.replace(portal.urllib.request, "build_opener", side_effect=AssertionError("network blocked"))
        self.replace(harness, "http", side_effect=AssertionError("Harness requests blocked"))
        self.output = self.replace(portal, "print", create=True)
        self.replace(harness, "print", create=True)

    def lookup(self, pid):
        if pid not in self.processes:
            raise psutil.NoSuchProcess(pid)
        return self.processes[pid]

    def process(self, pid, command):
        proc = Mock(pid=pid)
        proc.create_time.return_value = float(pid)
        proc.cmdline.return_value = command
        proc.exe.return_value = str(ROOT / "runtime" / "node" / "node.exe")
        proc.children.return_value = []
        proc.is_running.return_value = True
        proc.status.return_value = psutil.STATUS_RUNNING
        self.processes[pid] = proc
        return proc

    def spawn(self, command, **kwargs):
        return self.process(100 + self.popen.call_count, command)

    def tutor(self, alive, expected):
        self.popen.side_effect = self.spawn
        dt.start(coordinated=True)
        old = lifecycle.process_rows(dt.STATE)
        for row in old:
            if row["name"] not in alive:
                del self.processes[row["pid"]]
        self.popen.reset_mock()
        self.popen.side_effect = lambda cmd, **kw: self.process(200 + self.popen.call_count, cmd)
        dt.start(coordinated=True)
        rows = lifecycle.process_rows(dt.STATE)
        self.assertEqual({row["name"] for row in rows}, {"backend", "frontend"})
        self.assertEqual([row["name"] for row in rows if row["pid"] > 200], expected)
        self.assertEqual(self.popen.call_count, len(expected))
        for row in old:
            if row["name"] in alive:
                self.assertIn(row, rows)

    def test_recover_frontend(self):
        self.tutor({"backend"}, ["frontend"])

    def test_recover_backend(self):
        self.tutor({"frontend"}, ["backend"])

    def test_reuse_both(self):
        self.tutor({"frontend", "backend"}, [])

    def test_cold_restart(self):
        self.tutor(set(), ["backend", "frontend"])

    def test_simultaneous_start_spawns_each_role_once(self):
        self.popen.side_effect = self.spawn
        barrier = threading.Barrier(2)
        def request_start():
            barrier.wait(timeout=3)
            dt.start(coordinated=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(request_start) for _ in range(2)]
            for future in futures:
                future.result(timeout=5)
        self.assertEqual(self.popen.call_count, 2)
        self.assertEqual(len(lifecycle.process_rows(dt.STATE)), 2)

    def test_damaged_state_recover_when_ports_free(self):
        dt.STATE.write_text('{"processes":[', "utf-8")
        self.popen.side_effect = self.spawn
        dt.start(coordinated=True)
        self.assertEqual(len(lifecycle.process_rows(dt.STATE)), 2)

    def test_damaged_state_never_replaces_foreign_listener(self):
        dt.STATE.write_text('{"processes": null}', "utf-8")
        self.socket.connect_ex.return_value = 0
        with self.assertRaises(SystemExit):
            dt.start(coordinated=True)
        self.popen.assert_not_called()
        dt.initialize.assert_not_called()
        with self.assertRaises(RuntimeError):
            dt.stop()
        self.assertEqual(dt.STATE.read_text("utf-8"), '{"processes": null}')

    def test_failed_journal_only_terminates_new_handle(self):
        proc = Mock(pid=41)
        proc.poll.return_value = None
        self.process(41, ["fixture"])
        with patch.object(lifecycle, "atomic_record", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                lifecycle.record_child(dt.STATE, proc)
        proc.terminate.assert_called_once()
        proc.wait.assert_called_once()

    def test_partial_record_retains_other_valid_rows(self):
        row = {"pid": 33, "created": 33, "name": "frontend"}
        lifecycle.atomic_record(dt.STATE, {"processes": [None, {"pid": -1}, row]})
        self.assertEqual(lifecycle.process_rows(dt.STATE), [row])
        with self.assertRaises(RuntimeError):
            lifecycle.process_rows(dt.STATE, strict=True)

    def test_disappeared_first_child_does_not_hide_second(self):
        self.process(42, ["node", str(ROOT / "runtime" / "frontend.js")])
        lifecycle.atomic_record(dt.STATE, {"processes": [
            {"pid": pid, "created": pid, "desktop_launch": "session"} for pid in (41, 42)]})
        self.assertEqual(list(desktop.snapshot("session")), [42])

    def test_claim_only_owns_newly_started_services(self):
        command = ["node", str(ROOT / "runtime" / "frontend.js")]
        p1, p2 = self.process(41, command), self.process(42, command)
        def register(*args, env, **kwargs):
            lifecycle.atomic_record(dt.STATE, {"processes": [
                {"pid": 41, "created": 41, "desktop_launch": "different-window"},
                {"pid": 42, "created": 42, "desktop_launch": env["DEEPSTEAM_DESKTOP_LAUNCH"]}]})
            return NS(returncode=1)
        self.run.side_effect = register
        self.assertEqual(desktop.start_owned("1-2"), 1)
        self.assertEqual(desktop.stop_owned("1-2"), 0)
        p1.terminate.assert_not_called()
        p2.terminate.assert_called_once()
        self.assertFalse(desktop.claim_file("1-2").exists())

    def test_expected_host_changed_before_stop(self):
        lifecycle.atomic_record(harness.RECORD, {"pid": 41, "created": 42})
        with self.assertRaisesRegex(RuntimeError, "ownership"):
            harness.stop(41, 41)
        harness.http.assert_not_called()

    def test_page_recheck_preserves_claim_and_adds_only_its_new_children(self):
        command = ["node", str(ROOT / "runtime" / "frontend.js")]
        first = self.process(41, command)
        new = self.process(42, command)
        unrelated = self.process(43, command)
        def register(*args, env, **kwargs):
            label = env["DEEPSTEAM_DESKTOP_LAUNCH"]
            rows = [{"pid": 41, "created": 41, "desktop_launch": label}]
            if self.run.call_count > 1:
                rows.extend([{"pid": 42, "created": 42, "desktop_launch": label},
                             {"pid": 43, "created": 43, "desktop_launch": "unrelated"}])
            lifecycle.atomic_record(dt.STATE, {"processes": rows})
            return NS(returncode=0)
        self.run.side_effect = register
        self.assertEqual(desktop.start_owned("3-4"), 0)
        self.assertEqual(desktop.start_owned("3-4", ensure=True), 0)
        first.terminate.assert_not_called()
        self.assertEqual(desktop.stop_owned("3-4"), 0)
        first.terminate.assert_called_once()
        new.terminate.assert_called_once()
        unrelated.terminate.assert_not_called()

    def test_invalid_retry_claim_never_launches(self):
        lifecycle.atomic_record(desktop.claim_file("3-4"), {"claim": "4-5", "processes": []})
        with self.assertRaisesRegex(RuntimeError, "verify"):
            desktop.start_owned("3-4", ensure=True)
        self.run.assert_not_called()

    def test_unrelated_listener_prevents_all_starts(self):
        self.replace(portal, "listeners", return_value=[{"host": "127.0.0.1", "port": 3792, "pid": 13}])
        result = portal.start_services()["startup"]
        self.assertEqual(result["reason"], "unverified_listener")
        self.assertEqual(result["missing"], [{"service": "deeptutor_ui", "port": 3792}])
        self.run.assert_not_called()

    def test_slow_classroom_remains_registered(self):
        # Use a synthetic installed classroom package; a source checkout has
        # neither the standalone server nor OpenMAIC's node_modules.
        standalone = Path(self.enterContext(TemporaryDirectory())) / "openmaic-standalone"
        standalone.mkdir()
        (standalone / "server.js").write_text("", encoding="utf-8")
        self.replace(classroom, "STANDALONE", new=standalone)
        self.replace(classroom, "NODE", new=Path(sys.executable))
        self.replace(classroom, "environment", return_value={})
        self.popen.side_effect = self.spawn
        self.replace(classroom, "_stop", side_effect=AssertionError("premature shutdown"))
        self.assertTrue(classroom.start(coordinated=True)["registered"])
        self.assertEqual(lifecycle.process_rows(classroom.STATE)[0]["pid"], 101)
        self.assertEqual(self.popen.call_args.args[0],
                         [sys.executable, "--require", str(ROOT / "scripts" / "patient_files.cjs"), str(standalone / "server.js")])
        classroom._stop.assert_not_called()

    def test_renderer_port_occupied(self):
        self.replace(renderer, "prepare")
        self.socket.bind.side_effect = OSError("busy")
        with self.assertRaisesRegex(RuntimeError, "occupied"):
            renderer.start(coordinated=True)
        self.popen.assert_not_called()

    def gateway(self, reject=None, sibling_exit=0, missing=(), broken=False):
        self.paths, self.called = [], []
        lifecycle.atomic_record(harness.RECORD, {"pid": 3796, "created": 3796})
        host = self.process(3796, ["node", str(ROOT / "runtime" / "harness" / "sidecar.mjs")])
        self.replace(harness, "_owned_listener", return_value=host)
        def http(path, body=None):
            self.paths.append(path)
            if path == reject:
                raise PermissionError("fixture")
            if path == "/shutdown":
                host.is_running.return_value = False
            return {"healthy": True, "port": 3796, "implementation": "official-harness-plugins"}
        harness.http.side_effect = http
        def launch(args, **kwargs):
            name, action = Path(args[3]).name, args[4]
            self.called.append(name)
            if name == "harness_runtime.py":
                with patch.object(sys, "argv", args[3:]):
                    try:
                        harness.main()
                    except SystemExit as error:
                        return NS(returncode=error.code)
            elif action == "start":
                self.assertIn("--coordinated", args)
            if name == "render_runtime.py" and broken:
                raise OSError("fixture")
            return NS(returncode=sibling_exit if name == "openmaic_runtime.py" else 0)
        self.run.side_effect = launch
        self.replace(portal, "start_portal")
        self.replace(portal, "stop_portal")
        ports = set(portal.SERVICE_PORTS.values()) - set(missing)
        self.replace(portal, "recorded_processes", return_value=({port: {port} for port in ports}, set(missing)))
        status = {"healthy": True, "auxiliary_http": {"deeptutor_ui": True, "renderer": True,
                  "harness": True}, "listeners": [
                      {"host": "127.0.0.1", "port": port, "pid": port} for port in ports],
                  "services": {"services": {"deeptutor": {"ok": True}, "openmaic": {"ok": True}}}}
        self.replace(portal, "status", return_value=status)

    def test_old_host_rejected_even_when_healthy(self):
        self.gateway(reject="/models")
        self.assertEqual(portal.main(["start"]), 1)
        report = json.loads(self.output.call_args.args[0])
        self.assertEqual(report["startup"]["reason"], "harness_start_failed")
        self.assertEqual(self.paths, ["/health", "/models"])
        self.assertEqual(report["services"][0]["exit_code"], 1)

    def test_old_host_authenticates(self):
        self.gateway()
        self.assertEqual(portal.main(["start"]), 0)
        self.assertEqual(self.paths, ["/health", "/models"])

    def test_slow_sibling_ready_later(self):
        self.gateway(sibling_exit=1)
        self.assertEqual(portal.main(["start"]), 0)

    def test_missing_frontend_service(self):
        self.gateway(missing=(3792,))
        self.assertEqual(portal.start_services()["startup"]["reason"], "service_exited")

    def test_missing_launcher_and_process_fail_fast(self):
        self.gateway(missing=(3794,), broken=True)
        self.assertEqual(portal.start_services()["startup"]["reason"], "service_start_failed")
        portal.status.assert_not_called()

    def test_cancellation_before_launch(self):
        self.gateway()
        with self.assertRaises(KeyboardInterrupt):
            portal.start_services(cancelled=lambda: True)
        self.run.assert_not_called()

    def test_harness_stop_rejected(self):
        self.gateway(reject="/shutdown")
        self.assertEqual(portal.main(["stop"]), 1)
        self.assertEqual(self.paths, ["/shutdown"])
        self.assertEqual(len(self.called), 4)

    def test_sibling_stop_failed(self):
        self.gateway(sibling_exit=1)
        self.assertEqual(portal.main(["stop"]), 1)
        self.assertEqual(len(self.called), 4)

    def test_launcher_stop_failed(self):
        self.gateway(broken=True)
        self.assertEqual(portal.main(["stop"]), 1)
        self.assertEqual(len(self.called), 4)

    def test_portal_stop_failed(self):
        self.gateway()
        portal.stop_portal.side_effect = RuntimeError("fixture")
        self.assertEqual(portal.main(["stop"]), 1)
        self.assertEqual(len(self.called), 4)

    def test_clean_shutdown(self):
        self.gateway()
        self.assertEqual(portal.main(["stop"]), 0)
        self.assertEqual(len(self.called), 4)


class LifecycleInventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prepare = runpy.run_path(str(ROOT / "installer" / "prepare_harness_delivery.py"))
        cls.deploy = runpy.run_path(str(ROOT / "installer" / "deploy_harness_overlay.py"))
        cls.files = set(cls.prepare["build"].LIFECYCLE_FILES)

    def test_installation_and_overlay_include_every_launcher_importing_the_helper(self):
        launchers = {p.relative_to(ROOT).as_posix() for p in (ROOT / "scripts").glob("*_runtime.py")
                     if "from runtime_lifecycle import " in p.read_text("utf-8")}
        self.assertEqual(self.files, launchers | {"scripts/runtime_lifecycle.py"})
        self.assertTrue(self.files.issubset(self.prepare["OVERLAY_FILES"]))
        self.assertTrue(self.files.issubset(self.deploy["ALLOWED_FILES"]))
        install = (ROOT / "installer" / "prepare_install.py").read_text("utf-8")
        for item in self.files:
            self.assertIn(repr(item), install)
            self.assertTrue((ROOT / item).is_file())

    def test_explicit_overlay_rejects_missing_helper_or_coordinated_child(self):
        check = self.prepare["check_lifecycle_inventory"]
        check(self.files)
        check(["README.md"])
        with self.assertRaisesRegex(RuntimeError, "runtime_lifecycle"):
            check(self.files - {"scripts/runtime_lifecycle.py"})
        for item in self.prepare["build"].COORDINATED_LAUNCHERS:
            with self.assertRaisesRegex(RuntimeError, "coordinated"):
                check(self.files - {item})


if __name__ == "__main__":
    unittest.main()
