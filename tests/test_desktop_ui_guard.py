"""ADR-0017: portal writes need the per-launch desktop UI value; repair checks see no secrets.

Offline. FastAPI is not imported: the guard is a plain module, and the portal
wiring is checked in its source so this runs from a fresh checkout.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from portal.desktop_auth import DENIED, HEADER, DesktopUiGuard, token_path  # noqa: E402

TOKEN = 'A' * 43


class DesktopUiGuardTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / 'desktop-ui-token'
        self.path.write_text(TOKEN, 'utf-8')
        self.guard = DesktopUiGuard(True, lambda: self.path)

    def tearDown(self):
        self.folder.cleanup()

    def test_forged_origin_without_the_value_cannot_change_access_or_answer_cards(self):
        forged = {'origin': 'http://127.0.0.1:3791'}
        for method, path in [('POST', '/api/harness/workspace-access'),
                             ('POST', '/api/harness/sessions/workspace-1/questions/question_1'),
                             ('POST', '/api/harness/approvals/a1'), ('POST', '/api/harness/sessions/workspace-1/turn'),
                             ('POST', '/api/harness/sessions/workspace-1/plan'), ('PATCH', '/api/document-policy'),
                             ('POST', '/api/settings'), ('DELETE', '/api/materials/m1'),
                             ('GET', '/api/harness/sessions/workspace-1/capabilities-state'), ('GET', '/api/harness/jobs')]:
            self.assertEqual(self.guard.check(method, path, forged), DENIED, (method, path))
            self.assertEqual(self.guard.check(method, path, {**forged, HEADER: 'B' * 43}), DENIED, (method, path))
            self.assertIsNone(self.guard.check(method, path, {**forged, HEADER: TOKEN}), (method, path))

    def test_service_routes_reads_preflight_and_signed_downloads_are_unchanged(self):
        self.assertIsNone(self.guard.check('POST', '/api/harness/internal/execution-tasks', {}))
        self.assertIsNone(self.guard.check('OPTIONS', '/api/harness/workspace-access', {}))
        self.assertIsNone(self.guard.check('GET', '/api/status', {}))
        self.assertIsNone(self.guard.check('GET', '/api/harness/workspace-access', {}))
        self.assertIsNone(self.guard.check('GET', '/api/harness/sessions/w/deliverables/1/files/0', {}, signed_delivery=True))
        # A dot segment cannot borrow the service exemption.
        self.assertEqual(self.guard.check('POST', '/api/harness/internal/../workspace-access', {}), DENIED)

    def test_a_restarted_desktop_is_accepted_and_the_old_value_is_not(self):
        self.assertIsNone(self.guard.check('POST', '/api/harness/workspace-access', {HEADER: TOKEN}))
        self.path.write_text('C' * 43, 'utf-8')
        self.assertIsNone(self.guard.check('POST', '/api/harness/workspace-access', {HEADER: 'C' * 43}))
        self.assertEqual(self.guard.check('POST', '/api/harness/workspace-access', {HEADER: TOKEN}), DENIED)

    def test_missing_or_malformed_file_denies_instead_of_opening(self):
        self.path.unlink()
        self.assertEqual(self.guard.check('POST', '/api/harness/workspace-access', {HEADER: TOKEN}), DENIED)
        self.path.write_text('short', 'utf-8')
        self.assertEqual(self.guard.check('POST', '/api/harness/workspace-access', {HEADER: 'short'}), DENIED)

    def test_only_a_desktop_launch_enforces_the_value(self):
        with patch.dict(os.environ, {'DEEPSTEAM_DESKTOP_LAUNCH': 'a' * 32, 'DEEPSTEAM_STATE_ROOT': self.folder.name}):
            guard = DesktopUiGuard.from_environment(ROOT)
            self.assertTrue(guard.enforced)
            self.assertEqual(token_path(ROOT), Path(self.folder.name) / 'runtime' / 'harness-state' / 'desktop-ui-token')
        with patch.dict(os.environ, {'DEEPSTEAM_DESKTOP_LAUNCH': ''}):
            self.assertFalse(DesktopUiGuard.from_environment(ROOT).enforced)
            self.assertIsNone(DesktopUiGuard.from_environment(ROOT).check('POST', '/api/harness/workspace-access', {}))


class PortalWiringTests(unittest.TestCase):
    """The middleware consults the guard before any route runs."""

    def setUp(self):
        self.tree = ast.parse((ROOT / 'portal' / 'app.py').read_text('utf-8'))

    def function(self, name):
        return next(node for node in ast.walk(self.tree) if isinstance(node, ast.AsyncFunctionDef) and node.name == name)

    def test_local_origin_middleware_checks_the_desktop_value_before_call_next(self):
        body = ast.unparse(self.function('local_origin'))
        self.assertIn('DESKTOP_UI.check(', body)
        self.assertLess(body.index('DESKTOP_UI.check('), body.index('await call_next(request)'))

    def test_question_answers_carry_the_card_nonce(self):
        public = ast.unparse(self.function('harness_question_answer'))
        self.assertIn("'nonce'", public)
        self.assertIn('nonce=', public)
        internal = ast.unparse(self.function('internal_execution_task_action'))
        self.assertIn("row.get('answer_nonce')", internal)


def load_repair(app, store):
    spec = importlib.util.spec_from_file_location('repair_env_under_test', ROOT / 'scripts' / 'repair_bundle.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.APP, module.STORE = Path(app), Path(store)
    return module


class RepairCheckEnvironmentTests(unittest.TestCase):
    def test_a_check_command_cannot_read_keys_or_tokens_from_the_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'copy'
            target.mkdir()
            (target / 'module.py').write_text('VALUE = 1\n', 'utf-8')
            repair = load_repair(Path(folder) / 'app', Path(folder) / 'store')
            record = repair.run({'action': 'stage', 'target_root': str(target),
                                 'files': [{'path': 'module.py', 'content': 'VALUE = 2\n'}]})
            secrets = {'DEEPSEEK_API_KEY': 'giraffe-canary-1', 'DEEPSTEAM_HARNESS_TOKEN': 'giraffe-canary-2',
                       'HTTPS_PROXY': 'http://user:giraffe-canary-3@proxy'}
            with patch.dict(os.environ, secrets):
                result = repair.run({'action': 'verify', 'id': record['id'], 'command': [
                    sys.executable, '-c', 'import json,os,sys; sys.stdout.write(json.dumps(sorted(os.environ.values())))']})
            self.assertEqual(result['validation']['command_check'], 'passed')
            self.assertNotIn('giraffe-canary', result['validation']['stdout'])

    def test_check_environment_keeps_only_system_location_variables(self):
        repair = load_repair(ROOT, ROOT / 'nonexistent-store')
        env = repair.check_environment({'PATH': '/bin', 'SystemRoot': 'C:/Windows', 'OPENAI_API_KEY': 'x',
                                        'DEEPSTEAM_STATE_ROOT': '/s', 'TEMP': '/t'})
        self.assertEqual(env, {'PATH': '/bin', 'SystemRoot': 'C:/Windows', 'TEMP': '/t', 'PYTHONUTF8': '1'})


class BrowserFallbackTests(unittest.TestCase):
    """Start-DeepSteam.ps1 without a desktop component opens a browser page.

    A portal that a desktop window started refuses the browser's writes, so the
    fallback must never open a page that cannot save anything. psutil and real
    processes are replaced; nothing is started or stopped.
    """

    def setUp(self):
        import types
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        fake = types.ModuleType('psutil')

        class NoSuchProcess(Exception):
            pass

        class AccessDenied(Exception):
            pass

        self.alive = {}

        def process(pid):
            if pid not in self.alive:
                raise NoSuchProcess(pid)
            return types.SimpleNamespace(create_time=lambda: self.alive[pid])

        fake.NoSuchProcess, fake.AccessDenied, fake.Process = NoSuchProcess, AccessDenied, process
        self.enterContext(patch.dict(sys.modules, {'psutil': fake}))
        sys.path.insert(0, str(ROOT / 'scripts'))
        import portal_runtime
        self.runtime = portal_runtime
        root = Path(self.folder.name)
        self.storage = type('Storage', (), {'process_root': root,
                                            'prepare': lambda _self, *folders: [Path(f).mkdir(parents=True, exist_ok=True) for f in folders]})()
        self.enterContext(patch.object(portal_runtime, 'STORAGE', self.storage))
        self.enterContext(patch.object(portal_runtime, 'STATE', root / 'portal-process.json'))
        self.portal_running = True
        self.enterContext(patch.object(portal_runtime, '_portal_process',
                                       side_effect=lambda **_: object() if self.portal_running else None))
        self.stopped = []
        self.enterContext(patch.object(portal_runtime, 'stop_portal', side_effect=self._stop))
        self.started = []
        self.enterContext(patch.object(portal_runtime, 'start_services', side_effect=self._start))
        self.enterContext(patch.dict(os.environ, {'DEEPSTEAM_DESKTOP_LAUNCH': ''}))

    def _stop(self):
        self.stopped.append(True)
        self.portal_running = False
        self.runtime.STATE.unlink(missing_ok=True)

    def _start(self):
        self.started.append(os.environ.get('DEEPSTEAM_DESKTOP_LAUNCH'))
        if not self.portal_running:
            self.runtime.STATE.write_text(json.dumps({'pid': 77, 'created': 77.0}), 'utf-8')
            self.portal_running = True
        return {'services': [], 'startup': {'ready': True, 'reason': 'ready'}}

    def portal_from_desktop(self, launch='b' * 32, *, window_pid=4242, window_started=1_700_000_000.0):
        self.runtime.STATE.write_text(json.dumps({'pid': 77, 'created': 77.0, 'desktop_launch': launch}), 'utf-8')
        claims = self.storage.process_root / 'desktop-claims'
        claims.mkdir(exist_ok=True)
        claim = f'{window_pid}-{int((window_started + 1.5) * 1000)}'
        (claims / (claim + '.json')).write_text(json.dumps({'claim': claim, 'launch': launch, 'processes': []}), 'utf-8')
        return window_pid, window_started

    def test_open_desktop_window_keeps_its_portal_and_no_page_is_opened(self):
        pid, started = self.portal_from_desktop()
        self.alive[pid] = started
        self.assertEqual(self.runtime.desktop_portal_owner(), 'desktop_open')
        report = self.runtime.start_for_browser()
        self.assertIs(report['browser'], False)
        self.assertEqual(self.stopped, [])
        self.assertEqual(self.started, [])
        with patch.object(self.runtime, 'print', create=True):
            self.assertEqual(self.runtime.main(['start-browser']), self.runtime.DESKTOP_WINDOW_OPEN)

    def test_portal_left_by_a_closed_window_is_replaced_by_one_the_browser_can_use(self):
        self.portal_from_desktop()  # the window process is gone
        self.assertEqual(self.runtime.desktop_portal_owner(), 'orphaned')
        report = self.runtime.start_for_browser()
        self.assertIs(report['browser'], True)
        self.assertEqual(self.stopped, [True])
        self.assertEqual(self.started, [None], 'the new portal is not tied to a desktop launch')
        self.assertEqual(self.runtime.desktop_portal_owner(), 'none')

    def test_a_reused_pid_is_not_mistaken_for_the_window(self):
        pid, started = self.portal_from_desktop()
        self.alive[pid] = started + 3600  # a later, unrelated process
        self.assertEqual(self.runtime.desktop_portal_owner(), 'orphaned')

    def test_headless_portal_is_reused_as_before(self):
        self.runtime.STATE.write_text(json.dumps({'pid': 77, 'created': 77.0}), 'utf-8')
        self.assertEqual(self.runtime.desktop_portal_owner(), 'none')
        report = self.runtime.start_for_browser()
        self.assertIs(report['browser'], True)
        self.assertEqual(self.stopped, [])
        with patch.object(self.runtime, 'print', create=True):
            self.assertEqual(self.runtime.main(['start-browser']), 0)

    def test_launcher_uses_the_browser_action_and_stays_windows_powershell_5_compatible(self):
        source = (ROOT / 'installer' / 'Start-DeepSteam.ps1').read_bytes()
        self.assertTrue(source.isascii(), 'a BOM-less script must stay ASCII for Windows PowerShell 5.1')
        text = source.decode()
        self.assertIn("portal_runtime.py') start-browser", text)
        self.assertIn('if ($startExit -eq 3)', text)
        for newer in ('??', '?.', '&&', '||'):
            self.assertNotIn(newer, text)


if __name__ == '__main__':
    unittest.main()
