"""Offline checks for the desktop portal's job endpoints and local-origin policy."""
import ast
import json
from pathlib import Path
import re
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock
from urllib.parse import urlencode


def load_routes(host):
    """Load only pure route functions. No portal startup, real settings or HTTP."""
    path = Path(__file__).resolve().parents[1] / 'portal' / 'app.py'
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    wanted = {'workspace_identifier', 'workspace_input', 'harness_jobs', 'harness_job_cancel',
              'harness_workspace_cancel', 'local_origin'}
    tree.body = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and node.name in wanted]
    for node in tree.body:
        node.decorator_list = []
    scope = dict(Request=object, HarnessError=ValueError, json=json, re=re, urlencode=urlencode,
                 harness_bridge=lambda: NS(transport=NS(host=host)), ALLOWED_ORIGINS={'desktop'},
                 JSONResponse=lambda body, status_code: NS(status_code=status_code, body=body),
                 # Portal not launched by the desktop: the per-launch UI check is off (ADR-0017).
                 DESKTOP_UI=NS(check=lambda *args: None))
    exec(compile(tree, str(path), 'exec'), scope)
    return NS(**{key: scope[key] for key in wanted})


def request(body=None, query=(), origin='desktop', method='GET'):
    return NS(body=AsyncMock(return_value=json.dumps(body or {}).encode()), url=NS(path='/api/harness/jobs'),
              method=method, headers={'origin': origin}, query_params=NS(multi_items=lambda: query))


class JobPortalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.host = AsyncMock()
        self.routes = load_routes(self.host)

    async def test_job_lists_require_the_application_origin_and_are_not_cached(self):
        handler = AsyncMock(return_value=NS(headers={}))
        for origin in (None, 'unrelated'):
            denied = await self.routes.local_origin(request(origin=origin), handler)
            self.assertEqual(denied.status_code, 403)
        handler.assert_not_called()
        allowed = await self.routes.local_origin(request(), handler)
        self.assertEqual(allowed.headers['Cache-Control'], 'no-store')

    async def test_listing_preserves_scope_and_fails_closed_on_ambiguous_filters(self):
        await self.routes.harness_jobs(request())
        self.host.assert_awaited_once_with('GET', '/jobs')
        await self.routes.harness_jobs(request(query=[('task_id', 'task-A'), ('run_id', 'run-A')]))
        self.host.assert_awaited_with('GET', '/jobs?task_id=task-A&run_id=run-A')
        for query in ([('session_id', '')], [('session_id', 'X'), ('session_id', 'Y')], [('owner', 'wrong')]):
            with self.assertRaises(ValueError):
                await self.routes.harness_jobs(request(query=query))
        self.assertEqual(self.host.await_count, 2)

    async def test_one_job_stop_requires_a_session_and_never_forwards_a_command(self):
        await self.routes.harness_job_cancel('job-X', request({'session_id': 'workspace-one'}))
        for body in ({}, {'session_id': []}, {'session_id': 'x', 'command': 'unexpected'}):
            with self.assertRaises(ValueError):
                await self.routes.harness_job_cancel('job-X', request(body))
        self.host.assert_awaited_once_with('POST', '/jobs/job-X/cancel', {'session_id': 'workspace-one'})

    async def test_run_id_is_not_dropped_when_stopping_the_current_task(self):
        await self.routes.harness_workspace_cancel('workspace-one', request({'run_id': 'run-B'}))
        self.host.assert_awaited_once_with('POST', '/sessions/workspace-one/cancel', {'run_id': 'run-B'})
        for bad in (None, '', [], 'A/B'):
            with self.assertRaises(ValueError):
                await self.routes.harness_workspace_cancel('workspace-one', request({'run_id': bad}))
        self.assertEqual(self.host.await_count, 1)
        await self.routes.harness_workspace_cancel('workspace-one', request({}))
        self.host.assert_awaited_with('POST', '/sessions/workspace-one/cancel', {})


if __name__ == '__main__':
    unittest.main()
