"""A conversation survives a Host that ended and a turn with large images (ADR 0025).

Synthetic data only: no service is started, no model or account is used.
"""
import asyncio
import base64
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

_data = tempfile.TemporaryDirectory()
os.environ['EDUAGENT_DATA'] = str(Path(_data.name) / 'data')
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts')]

from fastapi.testclient import TestClient
import desktop_runtime
import harness_runtime
import portal_runtime
import runtime_lifecycle
from storage_paths import StoragePaths
from integration import harness_recovery, turn_images
from integration.harness_bridge import HarnessError
from integration.harness_execution import ExecutionClient
from integration.harness_recovery import HostRecovery
from portal import app as api

GONE = HarnessError('host_unavailable', 'offline', 503)


class SlowStartTests(unittest.TestCase):
    """An old computer: the first start takes minutes. One that hangs is still ended soon."""

    def start(self, ready_after, works=True, models=None):
        clock = [0.0]
        process = Mock(**{'poll.return_value': None})
        storage = StoragePaths(ROOT, Path(self.folder.name).resolve(), True)
        state = storage.process_root / 'harness-state'
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        with patch.multiple(harness_runtime, STORAGE=storage, STATE=state, TOKEN=state / 'control-token',
                            PROFILE=state / 'profile', RECORD=state / 'runtime.json', PORT=port,
                            status=lambda: {'running': clock[0] >= ready_after}, http=Mock(side_effect=models),
                            record_child=Mock(), private_directory=Mock(), node_executable=lambda: Path(sys.executable),
                            Activity=lambda pid: NS(idle_seconds=lambda: 0 if works else clock[0]),
                            time=NS(monotonic=lambda: clock[0], time=lambda: 0.0,
                                    sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))), \
                patch.object(harness_runtime.subprocess, 'Popen', return_value=process), \
                patch.object(Path, 'is_dir', return_value=True):
            try:
                answer = harness_runtime._start()
            except RuntimeError as error:
                answer = str(error)
            return answer, clock[0], process.terminate.call_count

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def test_a_host_that_still_works_is_waited_for(self):
        self.assertEqual(self.start(ready_after=400), ({'running': True}, 400, 0))

    def test_a_host_that_stands_still_is_ended_after_a_minute(self):
        self.assertEqual(self.start(ready_after=400, works=False), ('Harness startup timed out', 60, 1))

    def test_a_host_that_works_without_end_is_ended(self):
        self.assertEqual(self.start(ready_after=10_000), ('Harness startup timed out', 600, 1))
        self.assertGreater(harness_recovery.START_SECONDS, harness_runtime.STARTUP_SECONDS)

    def test_a_ready_host_that_is_still_busy_is_asked_again(self):
        self.assertEqual(self.start(ready_after=5, models=[TimeoutError(), TimeoutError(), {}]), ({'running': True}, 6, 0))

    def test_what_a_process_does_is_seen(self):
        for work, idle in (('sum(iter(int, 1))', False), ('import time; time.sleep(60)', True)):
            with subprocess.Popen([sys.executable, '-c', 'print(1, flush=True); ' + work], stdout=subprocess.PIPE) as child:
                try:
                    child.stdout.readline()
                    activity = runtime_lifecycle.Activity(child.pid)
                    activity.idle_seconds()
                    time.sleep(1.5)
                    self.assertEqual(activity.idle_seconds() > 1, idle, work)
                finally:
                    child.kill()


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.up = False
        self.recovery = HostRecovery(ROOT)
        self.starts = 0

    async def host(self, method, path, body=None, timeout=45):
        if not self.up:
            raise GONE
        return {'healthy': True}

    def start(self, result=True):
        def run():
            self.starts += 1
            self.up = result
            return 0 if result else 1
        return patch.object(self.recovery, '_start', side_effect=run)

    async def test_simultaneous_conversations_share_one_start(self):
        with self.start(), self.assertLogs(harness_recovery.logger):
            results = await asyncio.gather(*(self.recovery.ensure(self) for _ in range(5)))
        self.assertEqual((results, self.starts), ([True] * 5, 1))

    async def test_healthy_host_is_never_started(self):
        self.up = True
        with self.start():
            self.assertTrue(await self.recovery.ensure(self))
        self.assertEqual(self.starts, 0)

    async def test_failed_start_is_not_repeated_for_every_message(self):
        with self.start(False), self.assertLogs(harness_recovery.logger):
            self.assertFalse(await self.recovery.ensure(self))
            self.assertFalse(await self.recovery.ensure(self))
            self.assertEqual(self.starts, 1)
            self.recovery.retry_at = 0
            self.assertFalse(await self.recovery.ensure(self))
        self.assertEqual(self.starts, 2)

    async def test_stop_of_one_caller_keeps_the_start_for_the_others(self):
        gate = asyncio.Event()
        async def slow(_transport):
            await gate.wait()
            return True
        with patch.object(self.recovery, '_ensure', slow):
            first = asyncio.create_task(self.recovery.ensure(self))
            second = asyncio.create_task(self.recovery.ensure(self))
            await asyncio.sleep(0)
            first.cancel()
            gate.set()
            self.assertTrue(await second)

    async def test_launcher_problem_is_a_failed_start(self):
        for effect in (OSError('missing'), subprocess.TimeoutExpired('x', 1)):
            with patch.object(harness_recovery.subprocess, 'run', side_effect=effect):
                self.assertIsNone(self.recovery._start())
        with patch.object(harness_recovery.subprocess, 'run', return_value=NS(returncode=0)) as run:
            self.assertEqual(self.recovery._start(), 0)
            self.assertEqual(run.call_args.args[0][-1], 'ensure-harness')
            self.recovery._start(True)
        self.assertEqual(run.call_args.args[0][-2:], ['ensure-harness', '--replace-hung'])

    async def test_silent_host_is_replaced_only_after_it_stays_silent(self):
        for answers_again in (False, True):
            self.up, self.recovery.retry_at = False, 0
            calls = []
            def start(replace=False):
                calls.append(replace)
                if replace:
                    self.up = True
                return 0 if replace else harness_recovery.HOST_HUNG
            checks = 0
            async def pause(_seconds):
                nonlocal checks
                checks += 1
                self.up = self.up or answers_again
            with patch.object(self.recovery, '_start', side_effect=start), \
                    patch.object(harness_recovery.asyncio, 'sleep', pause), \
                    self.assertLogs(harness_recovery.logger):
                self.assertTrue(await self.recovery.ensure(self))
            self.assertEqual((calls, checks), ([False], 1) if answers_again else ([False, True], 5))

    async def test_client_reports_an_unreachable_portal_as_unavailable(self):
        with patch('integration.harness_execution._internal_http_client', side_effect=HarnessError('x', 'x')):
            self.assertFalse(await ExecutionClient(transport=Mock()).ensure_host())


class PortalTests(unittest.TestCase):
    def setUp(self):
        bridge = api.harness_bridge()
        self.host = self.enterContext(patch.object(bridge.transport, 'host', AsyncMock()))
        self.enterContext(patch.object(bridge.transport, 'native_service', AsyncMock(return_value={
            'owner': 'student', 'native_workspace_id': 'native_1', 'path': str(Path(_data.name) / 'workspace'),
            'kind': 'workspace', 'ready': True, 'archived': False})))
        self.enterContext(patch.object(bridge, 'authenticate_internal', side_effect=lambda v: v == 'Bearer fixture-service-token'))
        self.enterContext(patch.object(bridge, 'restore_host_routes', AsyncMock()))
        self.ensure = self.enterContext(patch.object(api.HOST_RECOVERY, 'ensure', AsyncMock(return_value=True)))
        self.client = TestClient(api.app)
        self.headers = {'authorization': 'Bearer fixture-service-token'}
        self.url = '/api/harness/internal/execution-tasks'

    def test_poll_and_message_continue_on_a_restarted_host(self):
        self.host.side_effect = [GONE, {'task': {'id': 'task-1', 'status': 'interrupted'}}]
        response = self.client.get(self.url + '/task-1?owner=student', headers=self.headers)
        self.assertEqual((response.status_code, response.json()['task']['status']), (200, 'interrupted'))
        self.host.side_effect = [GONE, {'workspaces': []}, {'workspace': {'id': 'harness_1'}}, {'task': {'id': 'task-2'}}]
        response = self.client.post(self.url, headers=self.headers, json=self.payload())
        self.assertEqual(response.status_code, 200, response.text)

    def test_unrecoverable_host_and_other_errors_are_reported_once(self):
        self.ensure.return_value = False
        self.host.side_effect = GONE
        self.assertEqual(self.client.get(self.url + '?owner=student', headers=self.headers).status_code, 503)
        self.assertEqual(self.host.await_count, 1)
        self.ensure.reset_mock()
        self.host.side_effect = HarnessError('execution_task_missing', 'gone', 404)
        self.assertEqual(self.client.get(self.url + '/task-1?owner=student', headers=self.headers).status_code, 404)
        self.ensure.assert_not_awaited()

    def test_only_the_service_can_ask_for_a_start(self):
        url = '/api/harness/internal/host/ensure'
        self.assertEqual(self.client.post(url).status_code, 401)
        self.ensure.assert_not_awaited()
        self.assertEqual(self.client.post(url, headers=self.headers).json(), {'healthy': True})

    def payload(self, images=()):
        return {'owner': 'student', 'native_workspace_id': 'native_1', 'text': 'Explain', 'source': 'chat',
                'task_key': 'key', 'interaction': {'images': list(images)}}

    def test_turn_with_large_images_is_admitted_and_resumed(self):
        images = ['A' * (12 * 1024 * 1024)] * 2
        self.host.side_effect = [{'workspaces': []}, {'workspace': {'id': 'harness_1'}}, {'task': {'id': 'task-1'}}]
        response = self.client.post(self.url, headers=self.headers, json=self.payload(images))
        self.assertEqual(response.status_code, 200, response.text)
        self.host.side_effect = [{'task': {'id': 'task-1'}}]
        response = self.client.post(self.url + '/task-1/resume', headers=self.headers,
                                    json={'owner': 'student', 'interaction': {'images': images}})
        self.assertEqual(response.status_code, 200, response.text)
        # Every other workspace request keeps its smaller limit.
        response = self.client.post('/api/harness/internal/workspace-metadata', headers=self.headers, json={'path': images[0]})
        self.assertEqual(response.status_code, 422)


class ImageTests(unittest.TestCase):
    @staticmethod
    def noise(size, mode='RGB'):
        from PIL import Image
        image = Image.frombytes(mode, size, os.urandom(size[0] * size[1] * len(mode)))
        output = io.BytesIO()
        image.save(output, 'PNG', compress_level=1)
        return 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode()

    def test_ordinary_turn_is_untouched(self):
        images = ['data:image/png;base64,AAAA']
        self.assertIs(turn_images.fit_images(images), images)

    def test_oversized_turn_is_scaled_and_keeps_small_and_unreadable_images(self):
        from PIL import Image
        small, broken = self.noise((20, 20)), 'data:image/png;base64,' + 'A' * 4096
        large, transparent = self.noise((1500, 1000)), self.noise((900, 700), 'RGBA')
        with patch.multiple(turn_images, TURN_IMAGE_BUDGET=1024 * 1024, KEEP_BELOW=3000, MAX_EDGE=600), \
                self.assertLogs(turn_images.logger, 'WARNING'):
            result = turn_images.fit_images([small, large, transparent, broken])
        self.assertEqual((result[0], result[3]), (small, broken))
        for before, after in ((large, result[1]), (transparent, result[2])):
            self.assertLess(len(after), len(before))
            with Image.open(io.BytesIO(base64.b64decode(after.partition(',')[2]))) as image:
                self.assertEqual((image.format, max(image.size)), ('JPEG', 600))


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.storage = StoragePaths(ROOT, folder, True)
        self.storage.prepare(self.storage.process_root / 'harness-state')
        for module in (portal_runtime, desktop_runtime):
            self.enterContext(patch.object(module, 'STORAGE', self.storage))
        self.enterContext(patch.object(portal_runtime, 'harness_installed', return_value=True))

    def test_host_starts_only_while_its_portal_runs(self):
        launch = self.enterContext(patch.object(portal_runtime, '_start_upstream_service', return_value={'exit_code': 0}))
        with patch.object(portal_runtime, '_portal_process', return_value=None):
            self.assertEqual(portal_runtime.main(['ensure-harness']), 1)
        launch.assert_not_called()
        with patch.object(portal_runtime, '_portal_process', return_value=Mock()):
            self.assertEqual(portal_runtime.main(['ensure-harness']), 0)
            self.assertEqual(launch.call_args.args[0], 'harness_runtime.py')
            launch.return_value = {'exit_code': 1}
            self.assertEqual(portal_runtime.main(['ensure-harness']), 1)
            launch.return_value = {'exit_code': harness_runtime.HOST_HUNG}
            self.assertEqual(portal_runtime.main(['ensure-harness']), harness_recovery.HOST_HUNG)
            launch.return_value = {'exit_code': 0}
            self.assertEqual(portal_runtime.main(['ensure-harness', '--replace-hung']), 0)
            self.assertEqual(launch.call_args.args[-1], ('--replace-hung',))

    def test_only_this_installations_silent_host_is_stopped(self):
        state = self.storage.process_root / 'harness-state'
        mine = Mock()
        self.enterContext(patch.multiple(harness_runtime, STORAGE=self.storage, STATE=state,
                                         RECORD=state / 'runtime.json', PROFILE=state / 'profile'))
        self.enterContext(patch.object(harness_runtime, 'status', return_value={'running': False}))
        connection = self.enterContext(patch.object(harness_runtime.socket, 'socket'))
        connection.return_value.__enter__.return_value.connect_ex.return_value = 0
        owned = self.enterContext(patch.object(harness_runtime, '_owned_listener'))
        # Stop the start itself right after the decision about the old process.
        self.enterContext(patch.object(harness_runtime, 'private_directory', side_effect=InterruptedError))
        stop = self.enterContext(patch.object(harness_runtime, 'terminate_owned'))
        harness_runtime.RECORD.write_text('{}', 'utf-8')
        for problem in (RuntimeError('not ours'), KeyError('entry')):
            owned.side_effect = problem
            with self.assertRaisesRegex(RuntimeError, 'occupied'):
                harness_runtime.start(replace_hung=True)
        owned.side_effect, owned.return_value = None, mine
        with self.assertRaises(harness_runtime.HostHung):
            harness_runtime.start()
        stop.assert_not_called()
        with self.assertRaises(InterruptedError):
            harness_runtime.start(replace_hung=True)
        stop.assert_called_once_with(mine)

    def test_closing_the_window_also_stops_a_restarted_host(self):
        import psutil
        rows = {pid: NS(pid=pid, create_time=lambda pid=pid: float(pid), children=lambda recursive: [],
                        terminate=Mock(), kill=Mock()) for pid in (41, 52, 63)}
        self.enterContext(patch.object(psutil, 'Process', side_effect=lambda pid: rows[pid]))
        self.enterContext(patch.object(psutil, 'wait_procs', return_value=([], [])))
        self.enterContext(patch.object(desktop_runtime, 'identity', side_effect=lambda p: {
            'pid': p.pid, 'created': float(p.pid), 'executable': 'x', 'command_hash': 'x'}))
        run = self.enterContext(patch.object(desktop_runtime.subprocess, 'run'))
        # The portal was adopted from an earlier window, so its label differs
        # from this window's. 63 belongs to another window.
        root, claim = self.storage.process_root, '1-2'
        runtime_lifecycle.atomic_record(root / 'portal-process.json', {'pid': 41, 'created': 41.0, 'desktop_launch': 'a' * 32})
        runtime_lifecycle.atomic_record(root / 'harness-state' / 'runtime.json', {'pid': 52, 'created': 52.0, 'desktop_launch': 'a' * 32})
        runtime_lifecycle.atomic_record(root / 'openmaic-process.json', {'pid': 63, 'created': 63.0, 'desktop_launch': 'c' * 32})
        journal = desktop_runtime.claim_file(claim)
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text(json.dumps({'claim': claim, 'launch': 'b' * 32,
            'processes': [desktop_runtime.identity(rows[41])]}), 'utf-8')
        self.assertEqual(desktop_runtime.stop_owned(claim), 0)
        self.assertIn('--expected-pid', run.call_args.args[0])
        rows[41].terminate.assert_called_once()
        rows[52].terminate.assert_called_once()
        rows[63].terminate.assert_not_called()


if __name__ == '__main__':
    unittest.main()
