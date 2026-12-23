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
            for task in asyncio.all_tasks():
                out = io.StringIO()
                task.print_stack(file=out)
                note('TASK', out.getvalue()[-1500:])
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
    note(sys.version, type(asyncio.get_running_loop()).__name__, {name: version(name) for name in ('uvicorn', 'anyio', 'httpx', 'httpcore', 'starlette', 'openai')})
'''


def test_where_a_stop_gets_lost(tmp_path):
    source = (ROOT / 'tests/harness_direct_models_smoke.py').read_text('utf8')
    source = source.replace("\nKEY = ", HOOK + "\nKEY = ", 1)
    source = source.replace("sys.path[:0] = [str(Path(__file__).resolve().parent)]", f"sys.path[:0] = [{str(ROOT / 'tests')!r}]")
    source = source.replace("await asyncio.wait_for(provider.stopped.wait(), 10)", "await probe(provider, log)")
    source = source.replace("    choose_model(f'http", "    watch()\n    choose_model(f'http", 1)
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
    for way in ('before', 'host'):
        result = subprocess.run([sys.executable, '-I', '-B', str(script), way, str(tmp_path / way)], cwd=ROOT,
                                env={**os.environ, 'PYTHONUTF8': '1'}, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
        said.append(f'===== {way}: {result.returncode}\n{result.stdout[-14000:]}\n{result.stderr[-3000:]}')
    print('\n'.join(said))
    raise AssertionError('shown above')
