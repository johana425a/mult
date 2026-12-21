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


if __name__ == '__main__':
    unittest.main()
