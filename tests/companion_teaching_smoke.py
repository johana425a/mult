"""Standalone, offline WS -> DeepTutor -> Harness companion workflow.

Run with runtime/python/python.exe -B -I -X utf8 tests/companion_teaching_smoke.py.
All learner data and API keys are synthetic. Only the model SSE is scripted.
"""
import asyncio
from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def local_only(event, args):
    if event == 'socket.connect' and isinstance(args[1], tuple):
        if args[1][0] not in ('127.0.0.1', '::1'):
            raise RuntimeError('External connections are disabled in this test')


def seed(workspace, root, folder):
    from deeptutor.services.learning_journal import get_learning_journal_store
    from deeptutor.services.notebook import get_notebook_manager
    from deeptutor.services.workspace.context import workspace_context
    markers = [prefix + '_' + secrets.token_hex(6) for prefix in ('NOTE', 'JOURNAL', 'BOOK')]
    assert root.resolve().is_relative_to(folder)
    (root/'study.md').write_text('Length conversion ' + markers[0], encoding='utf8')
    with workspace_context(workspace):
        journal = get_learning_journal_store()
        manager = get_notebook_manager()
        assert journal.journal_path().resolve().is_relative_to(folder)
        assert manager.base_dir.resolve().is_relative_to(folder)
        assert journal.add_record(title='Practice', insight='Use a new example ' + markers[1]).accepted
        notebook = manager.get_or_create_notebook('Metric length')
        result = manager.add_record([notebook['id']], 'chat', 'Conversion', '',
                                    'One metre is 100 centimetres. ' + markers[2])
        ref = {'notebook_id': notebook['id'], 'record_ids': [result['record']['id']]}
        return ref, markers


def tool(event):
    meta = event.get('metadata') or {}
    return meta.get('tool') or meta.get('tool_name') or event.get('content')


def trace(events):
    calls = [(tool(e), e['metadata']['call_id']) for e in events if e['type'] == 'tool_call']
    results = [(tool(e), e['metadata']['call_id']) for e in events if e['type'] == 'tool_result']
    assert calls and len(calls) == len(set(calls)), calls
    assert sorted(calls) == sorted(results), (calls, results)
    completed = set()
    for e in events:
        meta = e.get('metadata') or {}
        if meta.get('call_state') == 'error' or e['type'] in ('error', 'protocol_error'):
            raise AssertionError((e['type'], tool(e), str(e.get('content'))[:120]))
        if meta.get('call_state') == 'complete':
            completed.add(meta.get('call_id'))
    assert all(call_id in completed for _, call_id in calls), (calls, completed)
    return [name for name, _ in calls]


def tool_rows(events):
    return [(e['seq'], e['type'], tool(e), e['metadata']['call_id'])
            for e in events if e['type'] in ('tool_call', 'tool_result')]


async def check_tasks(session, workspace, turns, receipts, digest):
    from urllib.parse import urlencode
    from deeptutor.multi_user.context import get_current_user
    from integration.harness_execution import ExecutionClient

    client = ExecutionClient()
    query = '?' + urlencode({'owner': get_current_user().id})
    tasks = (await client.request('GET', query))['tasks']
    first, follow = [t for t in tasks if t.get('conversation_id') == session]
    assert first['id'] != follow['id'] and first['session_id'] == follow['session_id']
    assert first['run_id'] != follow['run_id'] and first['end_seq'] <= follow['start_seq']
    assert len(first['artifacts']) == 1 and first['artifacts'][0]['sha256'] == digest
    assert not follow['artifacts'], 'The first delivery leaked into the follow-up'
    for task, events, steps in zip((first, follow), turns, (receipts[:9], receipts[9:]), strict=True):
        assert task['native_workspace_id'] == workspace and task['workspace_access'] == 'workspace'
        assert task['resume_binding']['native_branch']['turn'] == events[-1]['turn_id']
        assert task['status'] == 'completed'
        snapshot = await client.request('GET', '/' + task['id'] + query)
        host = snapshot['events']
        assert host and all(e['run_id'] == task['run_id'] for e in host)
        expected = [r['name'] for r in steps if r['name'] != 'text']
        assert [e['tool_name'] for e in host if e['type'] == 'tool/call'] == expected
        assert [e['tool_name'] for e in host if e['type'] == 'tool/result' and not e.get('is_error')] == expected
        # Domain callbacks and polled calls must retain the same ordering.
        observed = [name for name in trace(events) if name != 'workspace_present']
        actual = [r['action'] for r in steps if r['name'] != 'text']
        assert observed == actual, ('Tool order differs', actual, observed)


async def check_workflow(native, workspace, selection, root, folder, requests):
    import httpx
    import websockets
    reference, markers = seed(workspace, root, folder)
    locator = 'nb-' + reference['record_ids'][0]
    url = f'ws://127.0.0.1:{native}/ws?dt_workspace={workspace}'

    async def connect():
        return await websockets.connect(url, proxy=None, max_size=8*1024*1024, ping_timeout=60)

    async def send(ws, **fields):
        await ws.send(json.dumps({'protocol_version': '2.0', **fields}))

    async def receive(ws):
        event = json.loads(await ws.recv())
        if event['type'] in ('protocol_error', 'error'):
            raise AssertionError((event['type'], str(event.get('content'))[:200]))
        return event

    async def run(content, session=None):
        ws = await connect()
        events = []
        resumed = False
        initial = len(requests())
        try:
            await send(ws, type='start_turn', capability='chat', workspace_id=workspace,
                       workspace_access='workspace', language='en', tools=[], content=content,
                       llm_selection=selection, **({'session_id': session} if session else
                                                  {'notebook_references': [reference]}))
            async with asyncio.timeout(75):
                while True:
                    event = await receive(ws)
                    events.append(event)
                    if (not session and not resumed and event['type'] == 'tool_call'
                            and tool(event) == 'learning_status'):
                        # Close the socket, keeping the actual agent alive. Resume
                        # after this exact card and verify its matching result.
                        await ws.close()
                        ws = await connect()
                        await send(ws, type='resume_from', turn_id=event['turn_id'], seq=event['seq'])
                        resumed = True
                    if event['type'] == 'done':
                        break
        finally:
            await ws.close()
        receipts = requests()[initial:]
        for receipt in receipts:
            assert not receipt['error'] and not receipt.get('missing'), receipt
            assert {'read', 'write', 'present', 'surface_tools', 'invoke_surface_tool'} <= set(receipt['tools'])
            assert 'web_search' not in receipt['tools']
        assert receipts and (session or resumed)
        assert len({e['turn_id'] for e in events}) == 1
        assert event['metadata']['status'] == 'completed'
        assert event['metadata']['usage_summary']['total_tokens'] == 19 * len(receipts)
        calls = trace(events)
        print('Turn', 'follow-up' if session else 'with reconnect', calls, flush=True)
        assert 'learning_status' in calls and 'read_source' in calls and 'read' in calls
        return events

    first = await run('Create review.md from study.md, the attached notebook and recent learning '
                      'journal. Verify the file, then deliver it with the source references.')
    session = first[-1]['session_id']
    assert {'present', 'write', 'workspace_present'} <= set(trace(first))
    items = [item for e in first if e['type'] == 'tool_result'
             for item in (e['metadata'].get('tool_metadata') or {}).get('workspace_items', [])]
    item, = items
    data = (root/'review.md').read_bytes()
    assert all(x.encode() in data for x in [*markers, locator])
    assert item['sha256'] == hashlib.sha256(data).hexdigest()
    assert item['url'].startswith('/files/workspace-items/')
    async with httpx.AsyncClient(trust_env=False) as client:
        response = await client.get(f'http://127.0.0.1:{native}' + item['url'],
                                    params={'dt_workspace': workspace})
        response.raise_for_status()
        assert response.content == data

    second = await run('Recheck my report and notebook. How many centimetres is 2.4 m?', session)
    assert second[-1]['session_id'] == session and first[-1]['turn_id'] != second[-1]['turn_id']
    # Reload exactly as the UI would. Chat storage keeps the canonical tool
    # history under turn_events, with a compact preview on the message.
    session_url = f'http://127.0.0.1:{native}/api/sessions/{session}'
    async with httpx.AsyncClient(trust_env=False, params={'dt_workspace': workspace}) as client:
        response = await client.get(session_url)
        response.raise_for_status()
        question, answer, follow, check = response.json()['messages']
        for live, message in ((first, answer), (second, check)):
            assert message['id'] == live[-1]['metadata']['assistant_message_id']
            response = await client.get(f"{session_url}/messages/{message['id']}/events")
            response.raise_for_status()
            stored = response.json()
            assert stored['complete'] and stored['turn_id'] == live[-1]['turn_id']
            assert trace(stored['events']) == trace(live)
            assert tool_rows(stored['events']) == tool_rows(live)
    assert question['role'] == follow['role'] == 'user' and answer['role'] == check['role'] == 'assistant'
    for parent, child in ((question, answer), (answer, follow), (follow, check)):
        assert parent['id'] == child['parent_message_id']
    assert locator in answer['content'] and locator in check['content'] and '240 cm' in check['content']
    attachment, = answer['attachments']
    assert attachment['url'] == item['url'] and attachment['sha256'] == item['sha256']
    assert len(requests()) == 13
    await check_tasks(session, workspace, (first, second), requests(), item['sha256'])
    print('PASS - verified WS recovery, source references, journal, delivery hash and persisted tools')


async def exercise(folder):
    sys.path[:0] = [str(ROOT/'runtime/deeptutor-packages'), str(ROOT), str(ROOT/'scripts'), str(ROOT/'tests')]
    from harness_chat_smoke import port, serve
    import httpx
    import storage_paths
    from unittest.mock import patch
    isolated = storage_paths.StoragePaths(ROOT, folder, True)
    with patch.object(storage_paths, 'select_storage', return_value=isolated):
        import deeptutor_runtime as dt
    dt.configure_environment()
    os.environ['EDUAGENT_DATA'] = str(isolated.data)
    dt.initialize()
    from initialize_deepsteam import initialize
    workspace = initialize()['workspace_id']
    host, portal, native = port(), port(), port()
    from integration import harness_bridge, harness_execution
    harness_bridge.GATEWAY = f'http://127.0.0.1:{host}'
    harness_execution.PORTAL = f'http://127.0.0.1:{portal}'
    os.environ['DEEPSTEAM_HARNESS_ORIGIN'] = harness_bridge.GATEWAY
    from integration.deeptutor_shared_provider import install_routes
    from deeptutor.api.main import app
    from deeptutor.services.config import get_model_catalog_service
    from integration.model_limits import managed_model_limits
    import portal.app as gateway
    bridge = gateway.harness_bridge()
    bridge.transport.dt_url = f'http://127.0.0.1:{native}'
    install_routes(app)
    assert gateway.DATA == isolated.data and dt.HOME.is_relative_to(folder)
    state = folder/'runtime/harness-state'
    profile = state/'profile'
    profile.mkdir(parents=True)
    token = state/'control-token'
    token.write_text(secrets.token_urlsafe(48), 'ascii')
    log = folder/'requests.jsonl'
    log.touch()
    model, key = 'deepseek-flash', 'dsroute_fixture'
    guard = secrets.token_urlsafe(36)
    profile_id = 'deepsteam-harness-' + key
    route = dict(route='apikey', model=model, guard=guard, targets=['learning'],
        profile_id=profile_id, route_id=key, capabilities={'text': True, 'vision': False},
        context_metadata_revision=1, learning_defaults_revision=1,
        secret_ref=gateway.store.put_harness_secret('offline-fixture-transport-only'))
    gateway.store.save_harness_state(route, 'current')
    def prepare(catalog):
        llm = catalog['services']['llm']
        llm.pop('selection_required', None)
        llm.update(active_profile_id=profile_id, active_model_id=key, profiles=[{
            'id':profile_id,'binding':'openai','api_format':'openai_chat','name':'Offline fixture',
            'base_url':harness_bridge.GATEWAY+'/v1','api_key':guard,'managed_by':'deepsteam-harness',
            'read_only':True,'models':[{'model':key,'actual_model':model,'id':key,'name':model,
                'capabilities':{'tools':True,'vision':False,'reasoning':True},
                'codex_supported_reasoning_levels':['none','low','high','max'],
                **managed_model_limits(model, 'apikey')}]}])
    catalog = get_model_catalog_service()
    assert catalog.path.is_relative_to(folder)
    catalog.update(prepare)
    env = {k:v for k,v in os.environ.items() if not any(item in k.upper() for item in (
        'API_KEY','SECRET','PASSWORD','TOKEN','NODE_OPTIONS'))}
    env.update(DEEPSTEAM_HARNESS_PORT=str(host), DEEPSTEAM_HARNESS_PYTHON=sys.executable,
        DEEPSTEAM_HARNESS_PROFILE=str(profile), DEEPSTEAM_HARNESS_TOKEN_FILE=str(token),
        DSH_HOME=str(profile), DEEPSTEAM_PORTAL_ORIGIN=harness_execution.PORTAL,
        COMPANION_WIRE_LOG=str(log))
    node = subprocess.Popen([str(ROOT/'runtime/node/node.exe'), '--import',
        (ROOT/'tests/companion-teaching-transport.mjs').as_uri(), str(ROOT/'runtime/harness/sidecar.mjs')],
        env=env, cwd=folder, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    def requests():
        return [json.loads(x) for x in log.read_text('utf8').splitlines()]
    try:
        async with httpx.AsyncClient(trust_env=False) as client, asyncio.timeout(30):
            while True:
                if node.poll() is not None:
                    raise RuntimeError('Harness exited')
                with suppress(httpx.ConnectError):
                    if (await client.get(harness_bridge.GATEWAY+'/health')).status_code == 200:
                        break
                await asyncio.sleep(.1)
        async with serve(app, native), serve(gateway.app, portal):
            await check_workflow(native, workspace, {'profile_id':profile_id, 'model_id':key},
                                 dt.CONTENT, folder, requests)
            assert not app.state.deepsteam_model_runtime.leases, 'Unexpected execution via proxy'
    finally:
        if node.poll() is None:
            with suppress(Exception):
                async with httpx.AsyncClient(trust_env=False, timeout=4) as client:
                    await client.post(harness_bridge.GATEWAY+'/shutdown', json={},
                        headers={'Authorization':'Bearer '+token.read_text('ascii')})
                await asyncio.to_thread(node.wait, 6)
            if node.poll() is None:
                node.terminate()
                node.wait(10)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions must be enabled')
    with tempfile.TemporaryDirectory(prefix='ds-teach-', ignore_cleanup_errors=True) as tmp:
        previous = Path.cwd()
        os.chdir(tmp)
        try:
            for name in list(os.environ):
                if name.startswith(('DEEPSTEAM_', 'DSH_')) or name.endswith(('_API_KEY', '_PROXY')):
                    os.environ.pop(name)
            for name in ('APPDATA', 'LOCALAPPDATA', 'HOME', 'USERPROFILE'):
                os.environ[name] = tmp
            os.environ['NO_PROXY'] = '*'
            sys.addaudithook(local_only)
            asyncio.run(exercise(Path(tmp).resolve()))
        finally:
            os.chdir(previous)
