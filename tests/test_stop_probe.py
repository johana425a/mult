"""Temporary: finds out where a Stop gets lost on Windows. Always fails, so that its output is shown."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
HOOK = '''
import time, traceback, io
T0 = time.time()
LINES = []
PORTS = []
def note(*what):
    LINES.append('%8.3f ' % (time.time() - T0) + ' '.join(str(item) for item in what))

async def probe(provider, log):
    note('turn reported as cancelled; stopped =', provider.stopped.is_set())
    dumped = False
    began = time.time()
    while time.time() - began < 60 and not provider.stopped.is_set():
        await asyncio.sleep(.05)
        if not dumped and time.time() - began > 4:
            dumped = True
            import subprocess as sp
            for task in asyncio.all_tasks():
                chain, coro = [], task.get_coro()
                while coro is not None and len(chain) < 30:
                    frame = getattr(coro, 'cr_frame', None) or getattr(coro, 'ag_frame', None) or getattr(coro, 'gi_frame', None)
                    if frame:
                        chain.append(Path(frame.f_code.co_filename).name + ':' + str(frame.f_lineno) + ' ' + frame.f_code.co_name)
                    coro = getattr(coro, 'cr_await', None) or getattr(coro, 'ag_await', None) or getattr(coro, 'gi_yieldfrom', None)
                note('TASK', task.get_name(), 'cancelling', task.cancelling(), ' < '.join(chain)[:700])
            if os.name == 'nt':
                table = (await asyncio.to_thread(sp.run, ['netstat', '-ano', '-p', 'tcp'], capture_output=True, text=True)).stdout
                note('PORTS', PORTS, chr(10).join(line for line in table.splitlines() if any(':%d ' % one in line for one in PORTS)))
    note('provider saw the end' if provider.stopped.is_set() else 'NEVER SEEN in 60 s', 'after', round(time.time() - began, 3))
    note('HOST LOG', log.read_text('utf8', 'replace')[-2500:])
    print(chr(10).join(LINES), flush=True)

def watch():
    import integration.unified_model_runtime as runtime
    invoke = runtime.UnifiedModelRuntime.invoke
    async def watched(self, *args, **more):
        note('invoke begins')
        try:
            return await invoke(self, *args, **more)
        except BaseException as exc:
            note('invoke ends with', type(exc).__name__)
            raise
        finally:
            note('invoke over')
    runtime.UnifiedModelRuntime.invoke = watched
    import uvicorn, anyio, httpx, httpcore, starlette
    from importlib.metadata import version
    from anyio._backends import _asyncio as backend
    aclose = backend.SocketStream.aclose
    async def closing(self):
        note('client closes', self._transport.get_extra_info('peername'), 'closing already', self._transport.is_closing())
        try:
            await aclose(self)
        except BaseException as exc:
            note('client close ended with', type(exc).__name__)
            raise
        note('client closed')
    backend.SocketStream.aclose = closing
    from uvicorn.protocols.http import httptools_impl
    protocol = httptools_impl.HttpToolsProtocol
    lost, eof = protocol.connection_lost, protocol.eof_received
    def connection_lost(self, exc):
        note('server side lost', self.server, self.client, repr(exc))
        return lost(self, exc)
    def eof_received(self):
        note('server side eof', self.server, self.client)
        return eof(self)
    protocol.connection_lost, protocol.eof_received = connection_lost, eof_received
    note(sys.version, type(asyncio.get_running_loop()).__name__, {name: version(name) for name in ('uvicorn', 'anyio', 'httpx', 'httpcore', 'starlette', 'openai')})
'''


def test_where_a_stop_gets_lost(tmp_path):
    source = (ROOT / 'tests/harness_direct_models_smoke.py').read_text('utf8')
    source = source.replace("\nKEY = ", HOOK + "\nKEY = ", 1)
    source = source.replace("sys.path[:0] = [str(Path(__file__).resolve().parent)]", f"sys.path[:0] = [{str(ROOT / 'tests')!r}]")
    source = source.replace("await asyncio.wait_for(provider.stopped.wait(), 10)", "await probe(provider, log)")
    source = source.replace("    choose_model(f'http", "    watch()\n    PORTS.extend((host, portal, native, model))\n    choose_model(f'http", 1)
    source = source.replace("        await app(scope, receive, send)\n", """        async def heard():
            message = await receive()
            if scope.get('path', '').endswith('/internal/model/v1/chat/completions'):
                note('backend hears', message['type'], len(message.get('body', b'')))
            return message
        await app(scope, heard, send)
""", 1)
    source = source.replace("            await piece(chunk({'role': 'assistant', 'content': 'Slowly '}))", "            note('provider begins')\n            await piece(chunk({'role': 'assistant', 'content': 'Slowly '}))")
    script = tmp_path / 'probe.py'
    script.write_text(source, 'utf8')
    said = []
    for way in ('before',):
        result = subprocess.run([sys.executable, '-I', '-B', str(script), way, str(tmp_path / way)], cwd=ROOT,
                                env={**os.environ, 'PYTHONUTF8': '1'}, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
        said.append(f'===== {way}: {result.returncode}\n{result.stdout[-60000:]}\n{result.stderr[-3000:]}')
    print('\n'.join(said))
    raise AssertionError('shown above')
