"""Local integration test. Run as a standalone process with the bundled Python.

Uses the real DeepTutor WebSocket, application gateway and Harness agent.
Only the official SDK's outgoing HTTP transport is replaced with scripted SSE.
"""
import asyncio
from contextlib import asynccontextmanager, suppress
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@asynccontextmanager
async def serve(app, number):
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=number,
        log_level='warning', access_log=False, timeout_graceful_shutdown=4))
    job = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(60):
            while not server.started:
                if job.done():
                    await job
                    raise RuntimeError('Test service exited')
                await asyncio.sleep(.05)
        yield
    finally:
        server.should_exit = True
        await job


async def exercise(folder, *, transport='fixture-harness-transport.mjs', scenario=None):
    import httpx
    import websockets
    sys.path[:0] = [str(ROOT/'runtime/deeptutor-packages'), str(ROOT), str(ROOT/'scripts')]
    import deeptutor_runtime as dt
    from storage_paths import StoragePaths
    isolated = StoragePaths(ROOT, folder, True)
    dt.STORAGE, dt.HOME, dt.CONTENT, dt.LOGS = isolated, isolated.deeptutor_home, isolated.deeptutor_content, isolated.logs
    dt.configure_environment()
    os.environ['EDUAGENT_DATA'] = str(isolated.data)
    dt.initialize()
    from initialize_deepsteam import initialize
    workspace = initialize()['workspace_id']
    (dt.CONTENT/'fixture.txt').write_text('FIXTURE_FILE_731', encoding='utf8')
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
    mode = folder/'mode'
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
        HARNESS_FIXTURE_LOG=str(log), HARNESS_FIXTURE_MODE=str(mode))
    node = subprocess.Popen([str(ROOT/'runtime/node/node.exe'), '--import',
        (ROOT/'tests'/transport).as_uri(), str(ROOT/'runtime/harness/sidecar.mjs')],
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
            async with websockets.connect(f'ws://127.0.0.1:{native}/ws?dt_workspace={workspace}',
                    proxy=None, max_size=8*1024*1024, ping_timeout=60) as ws:
                session = None
                async def send(**values):
                    await ws.send(json.dumps({'protocol_version':'2.0', **values}))
                if scenario is not None:
                    return await scenario(ws=ws, send=send, workspace=workspace, profile_id=profile_id,
                                          key=key, mode=mode, requests=requests, folder=folder)
                actions = ['read','stop','follow','regenerate']
                branches = '--branches' in sys.argv
                if branches:
                    actions += ['branch', 'next', 'root', 'last', 'selected', 'return']
                if '--questions' in sys.argv:
                    actions.append('ask')
                if '--metering' in sys.argv:
                    actions.append('stopafter')
                for i, action in enumerate(actions):
                    stopping = action in ('stop', 'stopafter')
                    receipt = 'b9b283ea-abb6-4eba-80ec-1f9d476bc232' if action == 'selected' else None
                    mode.write_text(action, 'ascii')
                    previous = len(requests())
                    if action == 'regenerate':
                        await send(type='regenerate',session_id=session,overrides={'llm_selection':None})
                    elif action == 'selected':
                        await send(type='regenerate', session_id=session,
                                   overrides={'target_assistant_id': older_answer, 'regeneration_request_id': receipt})
                    elif action == 'stopafter' and branches:
                        await send(type='regenerate', session_id=session,
                                   overrides={'target_assistant_id': replacement_answer})
                    else:
                        await send(type='start_turn', capability='chat', workspace_id=workspace,
                            **({'session_id':session} if session else {}), content='Fixture task '+action,
                            **({'parent_message_id':first_answer} if action == 'branch' else
                               {'parent_message_id':last_answer} if action == 'return' else
                               {'parent_message_id':None} if action == 'root' else {}),
                            language='en', tools=['web_search'] if not i else [],
                            llm_selection={'profile_id':profile_id, 'model_id':key,
                                           'reasoning_effort':' MAX ' if not i else 'none'})
                    events = []
                    async with asyncio.timeout(35):
                        while True:
                            event = json.loads(await ws.recv())
                            kind = event['type']
                            if os.environ.get('FIXTURE_DEBUG'):
                                print(kind, str(event.get('content', ''))[:120],
                                      list((event.get('metadata') or {}).keys())[:12], flush=True)
                            if kind == 'protocol_error':
                                raise AssertionError(str(event)[:350])
                            events.append(event)
                            if kind == 'session':
                                assert event['metadata'].get('regeneration_request_id') == receipt
                                session = event['session_id']
                                current_turn = event['turn_id']
                                if action == 'stop':
                                    while not any(r['mode']=='stop' for r in requests()):
                                        await asyncio.sleep(.05)
                                    await send(type='cancel_turn', turn_id=event['turn_id'], command_id='stop-fixture')
                            if action=='ask' and kind=='tool_result' and (event['metadata'].get('tool_metadata') or {}).get('ask_user'):
                                waiting_version = event['metadata']['waiting_version']
                                assert type(waiting_version) is int and waiting_version > 0
                                await send(type='submit_user_reply', turn_id=current_turn, text='FIXTURE_ANSWER_731',
                                           waiting_version=waiting_version, command_id='reply-fixture')
                            if action == 'stopafter' and kind == 'tool_result':
                                # Cancel after the Host has consumed the read result and
                                # started a second, deliberately incomplete model call.
                                while not any(r['mode']==action and r['hasResult'] for r in requests()[previous:]):
                                    await asyncio.sleep(.05)
                                await send(type='cancel_turn', turn_id=current_turn, command_id='stop-after-read')
                            if kind == 'error' and not stopping:
                                raise AssertionError(str(event.get('content'))[:500])
                            if kind == 'done':
                                break
                    status = event['metadata']['status']
                    text = ''.join(str(x.get('content') or '') for x in events if x['type']=='content')
                    print(action, status, [x['type'] for x in events if x['type']!='progress'], text[:110], flush=True)
                    assert status == ('cancelled' if stopping else 'completed')
                    rows = [r for r in requests()[previous:] if r['mode']==action and 'read' in r['tools']]
                    assert rows, 'Native Harness tools unavailable'
                    if branches:
                        markers = rows[0]['markers']
                        print('Wire markers', markers, flush=True)
                        if action == 'read':
                            first_answer = event['metadata']['assistant_message_id']
                        if action == 'regenerate':
                            assert 'Read verified.' in markers and 'Fixture response.' not in markers
                            assert markers.count('Fixture task follow') == 1
                        if action in ('branch', 'next'):
                            assert 'Read verified.' in markers and 'Fixture task follow' not in markers
                            assert 'Fixture task stop' not in markers
                            assert markers.count('Fixture task branch') == 1
                        if action == 'next':
                            assert markers.count('Branch replacement.') == 1
                            older_answer = event['metadata']['assistant_message_id']
                            older_question = event['metadata']['user_message_id']
                        if action == 'last':
                            last_answer = event['metadata']['assistant_message_id']
                        if action == 'selected':
                            assert event['metadata']['user_message_id'] == older_question
                            replacement_answer = event['metadata']['assistant_message_id']
                            assert 'Fixture task last' not in markers and 'Fixture task root' not in markers
                            assert markers.count('Fixture task next') == markers.count('Branch replacement.') == 1
                            assert 'Fixture response.' not in markers
                        if action in ('root', 'last', 'return'):
                            assert all(item not in markers for item in
                                ('Fixture task read', 'Read verified.', 'Fixture task follow', 'Branch replacement.', 'Fixture task next'))
                            assert markers.count('Fixture task root') == 1
                        if action == 'return':
                            assert markers.count('Fixture task last') == 1
                    assert ('web_search' in rows[0]['tools']) == (i==0)
                    if os.environ.get('FIXTURE_DEBUG'):
                        print('Wire', [(r.get('effort'),r.get('thinking'),r.get('model')) for r in rows],
                              'usage',event['metadata'].get('usage_summary'))
                    if action == 'stopafter':
                        assert len(rows) == 2 and rows[-1]['hasResult']
                        meta = event['metadata']
                        if branches:
                            assert meta['user_message_id'] == older_question
                        from contextlib import closing
                        saved_rows = []
                        for db in folder.rglob('chat_history.db'):
                            with closing(sqlite3.connect(db.as_uri()+'?mode=ro', uri=True)) as conn:
                                saved_rows.extend(conn.execute(
                                    'SELECT parent_message_id, metadata_json FROM messages WHERE id=? AND session_id=?',
                                    (meta['assistant_message_id'],session)).fetchall())
                        (parent, saved), = saved_rows
                        usage = meta.get('usage_summary') or {}
                        stored = json.loads(saved).get('usage_summary') or {}
                        print('Cancelled answer, expected parent, actual parent, live usage, saved usage',
                              meta['user_message_id'], parent, usage, stored, flush=True)
                        assert parent == meta['user_message_id']
                        assert usage.get('total_tokens') == 19 and usage.get('total_calls') == 1
                        assert stored == usage
                    elif not stopping:
                        assert event['metadata']['usage_summary']['total_tokens'] == 19 * len(rows)
                    if action=='regenerate':
                        assert rows[0].get('effort') == 'high'
                    if action=='ask':
                        assert rows[-1]['hasAnswer']
                    if action in ('stop','follow'):
                        assert rows[0].get('thinking') == 'disabled'
                    if action=='read':
                        assert all(row.get('effort') == 'max' for row in rows)
                        assert rows[-1]['hasResult'] and text.count('Read verified.') == 1
                    elif action == 'branch':
                        assert text.count('Branch replacement.') == 1
                    elif not stopping:
                        assert text.count('Fixture response.') == 1
                    assert not app.state.deepsteam_model_runtime.leases, 'Unexpected proxy execution'
        print('PASS - real chat with offline transport:', ', '.join(actions))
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
    with tempfile.TemporaryDirectory(prefix='ds-chat-', ignore_cleanup_errors=True) as tmp:
        if os.environ.get('FIXTURE_DEBUG'):
            import faulthandler
            print('Temporary state', tmp)
            faulthandler.dump_traceback_later(65)
        orig = Path.cwd()
        os.chdir(tmp)
        try:
            asyncio.run(exercise(Path(tmp)))
        finally:
            os.chdir(orig)
