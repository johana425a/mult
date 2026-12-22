"""Use an installed, running DeepSteam the way its features do, without a model account.

windows_smoke.ps1 runs this with the installed Python after the services are healthy.
Each check touches a feature that sits next to files installer/unused_payload.py removes
(ADR 0027) or that loads packages no bundler checks (ADR 0028), so a file missing from the
installer fails here and not on a user's computer.
"""
import argparse
import http.server
import io
import json
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import wave
import zipfile

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SCREENS = {'DeepTutor': 'http://127.0.0.1:3792/chat', 'OpenMAIC': 'http://127.0.0.1:3793/'}
RENDERER = 'http://127.0.0.1:3794'
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # loopback never uses a proxy


def run(command, timeout, **options):
    result = subprocess.run([str(part) for part in command], capture_output=True, text=True,
                            encoding='utf-8', errors='replace', timeout=timeout,
                            creationflags=NO_WINDOW, **options)
    if result.returncode:
        raise RuntimeError(f'exit {result.returncode}: ' + (result.stderr or result.stdout)[-1500:])
    return result.stdout


class ModelStub(http.server.BaseHTTPRequestHandler):
    """An OpenAI-compatible endpoint with one fixed answer."""
    calls = 0

    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length', 0)))
        ModelStub.calls += 1
        body = json.dumps({'id': 'probe', 'object': 'chat.completion', 'created': 1, 'model': 'probe',
                           'choices': [{'index': 0, 'finish_reason': 'stop',
                                        'message': {'role': 'assistant', 'content': 'Probe summary.'}}],
                           'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


LIBRARIES = '''
import io, json
import win32api, win32con, pythoncom, win32com.client
assert win32api.GetTickCount() > 0
win32com.client.Dispatch('Scripting.FileSystemObject').GetTempName()
import cv2, numpy
ok, png = cv2.imencode('.png', numpy.zeros((8, 8, 3), numpy.uint8))
assert ok and cv2.imdecode(png, cv2.IMREAD_COLOR).shape == (8, 8, 3)
import pymupdf
document = pymupdf.open(); document.new_page().insert_text((72, 72), 'probe')
again = pymupdf.open('pdf', document.tobytes())
assert 'probe' in again[0].get_text() and again[0].get_pixmap().width > 0
import boto3
for service in ('bedrock-runtime', 'bedrock', 'sts', 'sso', 'sso-oidc'):
    boto3.client(service, region_name='us-east-1', aws_access_key_id='x', aws_secret_access_key='x')
import mcp.server.fastmcp, mcp.client.stdio, mcp.client.streamable_http
print(json.dumps({'boto3': boto3.__version__, 'cv2': cv2.__version__, 'pymupdf': pymupdf.__version__}))
'''

# mode None is what DeepTutor sends for a local PageIndex library.
PAGEINDEX = '''
import json, sys, tempfile
from pathlib import Path
if __name__ == '__main__':
    from offline_tokenizer import configure_tokenizer_cache
    configure_tokenizer_cache()   # as scripts/deeptutor_runtime.py does for the app
    from reportlab.pdfgen.canvas import Canvas
    from pageindex import PageIndexLocalClient
    folder = Path(tempfile.mkdtemp(prefix='probe-pageindex-'))
    canvas = Canvas(str(folder / 'book.pdf'))
    for chapter in range(1, 4):
        canvas.setFont('Helvetica-Bold', 22); canvas.drawString(72, 760, f'{chapter} Chapter number {chapter}')
        canvas.setFont('Helvetica', 11)
        for line in range(40):
            canvas.drawString(72, 720 - line * 15, f'Line {line} of chapter {chapter} explains the enzyme example.')
        canvas.showPage()
    canvas.save()
    model = 'openai/probe'
    client = PageIndexLocalClient(storage_path=str(folder / 'store'), index_model=model, summary_model=model,
                                  index_backend={'api_key': 'probe', 'api_base': sys.argv[1]})
    result = client.submit_document(str(folder / 'book.pdf'), mode=None, wait=True)
    assert result.get('doc_id'), result
    import litellm
    answer = litellm.completion(model=model, api_key='probe', api_base=sys.argv[1],
                                messages=[{'role': 'user', 'content': 'hi'}])
    assert answer.choices[0].message.content == 'Probe summary.', answer
    print(json.dumps({'document': result['doc_id'][:6], 'litellm': 'answered'}))
'''

MODULES = '''
import contextlib, importlib, io, json, os, pkgutil, sys
sys.path.insert(0, sys.argv[1])
import deeptutor
names, failures = [], {}
def broken(name): pass
for item in pkgutil.walk_packages(deeptutor.__path__, 'deeptutor.', onerror=broken):
    if not item.name.endswith('.__main__') and '.tests' not in item.name: names.append(item.name)
for name in names:
    try:
        with contextlib.redirect_stdout(io.StringIO()): importlib.import_module(name)
    except BaseException as error:
        failures[name] = f'{type(error).__name__}: {error}'[:160]
print('PROBE ' + json.dumps({'modules': len(names), 'failed': failures}), flush=True)
os._exit(0)
'''

TERMINAL = '''
import pty from 'node-pty';
const shell = pty.spawn('cmd.exe', ['/d', '/c', 'echo probe-%OS%'], {cols: 80, rows: 24, cwd: process.cwd(), env: process.env});
let text = '';
shell.onData(chunk => { text += chunk; });
shell.onExit(({exitCode}) => setTimeout(() => {
  console.log(JSON.stringify({exitCode, answered: text.includes('probe-Windows_NT')}));
  process.exit(text.includes('probe-Windows_NT') ? 0 : 1);
}, 300));
setTimeout(() => { console.error('terminal timed out: ' + text); process.exit(2); }, 30000);
'''

DESKTOP = '''
await import('@deepseek-ai/dsh-experimental-computer-use-cua-driver-native');
const { CuaDriver } = await import('@trycua/cua-driver');
const driver = CuaDriver.create(undefined);
const { tools } = JSON.parse(await driver.listToolsJson({signal: AbortSignal.timeout(30000)}));
const windows = tools.find(tool => tool.name === 'list_windows');
if (!windows) throw new Error('list_windows is missing: ' + tools.map(tool => tool.name));
const answer = await driver.callTool('list_windows', '{}', {signal: AbortSignal.timeout(30000)});
console.log(JSON.stringify({tools: tools.length, list_windows_bytes: answer.rawJson.length}));
await driver.shutdown();
process.exit(0);
'''

# Upstream options whose own package DeepSteam does not bundle; the app reports them as not installed.
NOT_BUNDLED = {'deeptutor.partners.channels.matrix', 'deeptutor.partners.channels.slack',
               'deeptutor.partners.channels.telegram', 'deeptutor.services.rag.pipelines.lightrag.parser'}

# The same worker and message as lib/server/agent-runtime/import-pptx.ts. A worker inherits this
# script's --input-type, which Node.js refuses for a file, so it starts without options.
POWERPOINT = '''
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { Worker } from 'node:worker_threads';
const file = readFileSync(process.env.PROBE_DECK);
const buffer = file.buffer.slice(file.byteOffset, file.byteOffset + file.byteLength);
const worker = new Worker(join(process.cwd(), 'lib/server/agent-runtime/import-pptx-worker.mjs'), {workerData: {buffer}, execArgv: []});
worker.once('error', error => { console.error(error); process.exit(1); });
worker.once('message', ({slides, error}) => {
  const read = JSON.stringify(slides ?? '').includes('Probe slide');
  console.log(JSON.stringify({slides: slides?.length, read, error}));
  process.exit(slides?.length === 1 && read ? 0 : 1);
});
'''
DECK = '''
import sys
from pptx import Presentation
deck = Presentation()
deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = 'Probe slide'
deck.save(sys.argv[1])
'''
# An asset no lesson uses, in the first shape of the table that ensureAssetSchema brings up to date.
UNUSED_ASSET = '''
import { createRequire } from 'node:module';
import { join } from 'node:path';
const { PGlite } = createRequire(join(process.cwd(), 'package.json'))('@electric-sql/pglite');
const database = new PGlite(process.env.PROBE_DATABASE);
await database.exec(`CREATE TABLE asset_blobs (content_hash TEXT PRIMARY KEY, byte_size BIGINT NOT NULL,
  bytes BYTEA, unreferenced_at TIMESTAMPTZ);
  INSERT INTO asset_blobs VALUES ('probe', 1, 'x', now() - interval '2 days')`);
await database.close();
console.log('{}');
'''
# A slide whose chart and code are drawn by packages that ship only inside preview-slide-client.js.
PROBE_SLIDE = {
    'version': 1, 'stage': {'id': 'probe', 'name': 'Probe'},
    'viewport': {'width': 1000, 'height': 562, 'deviceScaleFactor': 1},
    'scene': {'id': 'slide', 'stageId': 'probe', 'type': 'slide', 'title': 'Probe', 'order': 0, 'content': {
        'type': 'slide', 'canvas': {
            'id': 'canvas', 'viewportSize': 1000, 'viewportRatio': 0.5625,
            'theme': {'backgroundColor': '#ffffff', 'themeColors': ['#5b9bd5'], 'fontColor': '#333333', 'fontName': 'Arial'},
            'elements': [
                {'id': 'chart', 'type': 'chart', 'left': 40, 'top': 100, 'width': 440, 'height': 400, 'rotate': 0,
                 'chartType': 'bar', 'themeColors': ['#5b9bd5'],
                 'data': {'labels': ['a', 'b', 'c'], 'legends': ['s'], 'series': [[3, 5, 2]]}},
                {'id': 'code', 'type': 'code', 'left': 520, 'top': 220, 'width': 440, 'height': 200, 'rotate': 0,
                 'language': 'python', 'lines': [{'id': '1', 'content': 'def f(x):'},
                                                 {'id': '2', 'content': '    return x + 1'}]}]}}}}
PICTURE = '''
import json, sys
from PIL import Image
image = Image.open(sys.argv[1]).convert('RGB')
count = lambda box: {color: n for n, color in image.crop(box).getcolors(1 << 24)}
print(json.dumps({'size': image.size, 'bars': count((40, 100, 480, 500)).get((91, 155, 213), 0),
                  'code_colors': len(count((560, 256, 800, 310)))}))
'''
ENVIRONMENT = '''
import json, sys
sys.path.insert(0, sys.argv[1])
import openmaic_runtime
print(json.dumps(openmaic_runtime.environment()))
'''
MISSING_MODULE = re.compile(r'Cannot find (?:module|package) .{0,120}|ModuleNotFoundError: .{0,120}')

# Every font a screen declares is loaded, not only those its first view happens to use.
SCREEN = '''async () => {
  const fonts = [...document.fonts];
  const results = await Promise.allSettled(fonts.map(font => font.load()));
  const failed = fonts.filter((_, i) => results[i].status === 'rejected').map(f => `${f.family} ${f.weight} ${f.style}`);
  const missing = performance.getEntriesByType('resource').filter(e => e.responseStatus >= 400).map(e => `${e.responseStatus} ${e.name}`);
  return {title: document.title, text: document.body.innerText.length, fonts: fonts.length, failed, missing};
}'''


class Browser:
    """The bundled Playwright MCP server with the bundled Chrome, started as the Harness starts it."""

    def __init__(self, app, work):
        chrome = app / 'runtime/chromium/chrome-win64/chrome.exe'
        self.log = (work / 'browser-mcp.log').open('wb')
        self.process = subprocess.Popen(
            [str(app / 'runtime/node/node.exe'), str(app / 'runtime/harness/node_modules/@playwright/mcp/cli.js'),
             '--browser', 'chromium', '--isolated', '--headless', '--executable-path', str(chrome),
             '--output-dir', str(work / 'browser')],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, creationflags=NO_WINDOW)
        self.lines, self.sent = queue.Queue(), 0
        threading.Thread(target=self.read, daemon=True).start()
        self.request('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                    'clientInfo': {'name': 'probe', 'version': '1'}})
        self.write({'jsonrpc': '2.0', 'method': 'notifications/initialized'})

    def read(self):
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def write(self, message):
        self.process.stdin.write(json.dumps(message).encode() + b'\n')
        self.process.stdin.flush()

    def request(self, method, params, timeout=90):
        self.sent += 1
        self.write({'jsonrpc': '2.0', 'id': self.sent, 'method': method, 'params': params})
        deadline = time.monotonic() + timeout
        while True:
            line = self.lines.get(timeout=max(.1, deadline - time.monotonic()))
            if line is None:
                raise RuntimeError('The browser server ended')
            answer = json.loads(line)
            if answer.get('id') == self.sent:
                if 'error' in answer:
                    raise RuntimeError(json.dumps(answer['error'])[:800])
                return answer['result']

    def tool(self, name, **arguments):
        result = self.request('tools/call', {'name': name, 'arguments': arguments})
        text = '\n'.join(part.get('text', '') for part in result.get('content', []))
        if result.get('isError'):
            raise RuntimeError(f'{name}: {text[:800]}')
        return text

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            self.process.kill()
        self.log.close()


def export_project(app):
    """A four-second page with text, motion and sound, like the classroom sends for export."""
    sound = io.BytesIO()
    with wave.open(sound, 'wb') as track:
        track.setparams((1, 2, 16000, 0, 'NONE', ''))
        track.writeframes(b''.join(int(8000 * math.sin(i / 12)).to_bytes(2, 'little', signed=True)
                                   for i in range(48000)))
    page = ('<!doctype html><html><head><meta charset="UTF-8"><style>body{margin:0;background:#101b35;color:white;'
            'font-family:Inter,sans-serif}#bar{width:0;height:20px;background:#83e5c3}</style></head><body>'
            '<div data-composition-id="probe" data-start="0" data-duration="4" data-width="1280" data-height="720" '
            'style="width:1280px;height:720px;position:relative;overflow:hidden"><h1>Probe \u4f60\u597d</h1>'
            '<div id="bar"></div><audio id="voice" class="clip" data-start="0" data-duration="3" data-track-index="2" '
            'data-volume="1" src="assets/voice.wav"></audio></div><script src="assets/gsap.min.js"></script><script>'
            "var line=gsap.timeline({paused:true});line.to('#bar',{width:'100%',duration:4,ease:'none'},0);"
            'window.__timelines={probe:line};</script></body></html>')
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w') as project:
        project.writestr('index.html', page)
        project.writestr('assets/voice.wav', sound.getvalue())
        project.write(app / 'runtime/openmaic-standalone/public/vendor/gsap.min.js', 'assets/gsap.min.js')
    return archive.getvalue()


def checks(app, work):
    python = [app / 'runtime/python/python.exe', '-I', '-B']
    node, harness = app / 'runtime/node/node.exe', app / 'runtime/harness'

    def libraries():
        return json.loads(run([*python, '-c', LIBRARIES], 180).splitlines()[-1])

    def local_pageindex():
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), ModelStub)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        script = work / 'pageindex_probe.py'   # a file, because PageIndex starts worker processes
        script.write_text(PAGEINDEX, 'utf-8')
        try:
            output = run([*python, script, f'http://127.0.0.1:{server.server_port}/v1'], 300)
        finally:
            server.shutdown()
        if not ModelStub.calls:
            raise RuntimeError('The model endpoint was never called')
        return {**json.loads(output.splitlines()[-1]), 'model_calls': ModelStub.calls}

    def modules():
        home = {'DEEPTUTOR_HOME': str(work / 'home'), 'DEEPTUTOR_WORKSPACE_ROOT': str(work / 'home')}
        output = run([*python, '-c', MODULES, app / 'runtime/deeptutor-packages'], 420, cwd=work,
                     env={**os.environ, **home})   # never the installation's own learner data
        found = json.loads(next(line for line in output.splitlines() if line.startswith('PROBE '))[6:])
        if found['failed'].keys() != NOT_BUNDLED:
            raise RuntimeError(json.dumps(found, ensure_ascii=False)[:3000])
        return {'modules': found['modules'], 'not_bundled': len(NOT_BUNDLED)}

    def script(source, folder=harness, **environment):
        output = run([node, '--input-type=module', '-e', source], 90, cwd=folder, env={**os.environ, **environment})
        return json.loads(output.strip().splitlines()[-1])

    def classroom_database():
        with DIRECT.open(SCREENS['OpenMAIC'] + 'api/agent/sessions', timeout=60) as response:
            answer = json.load(response)
        return {'answer': json.dumps(answer)[:200]}

    def powerpoint():
        deck = work / 'probe.pptx'
        run([*python, '-c', DECK, deck], 60)
        return script(POWERPOINT, app / 'runtime/openmaic-standalone', PROBE_DECK=str(deck))

    def classroom_cleanup():
        # The installed classroom cleans every 15 minutes; this second one, on its own database, every second.
        data = work / 'classroom'
        data.mkdir()
        database = data / 'embedded-postgres'
        script(UNUSED_ASSET, app / 'runtime/pglite', PROBE_DATABASE=str(database))
        environment = json.loads(run([*python, '-c', ENVIRONMENT, app / 'scripts'], 60).splitlines()[-1])
        environment |= {'DATABASE_URL': f'pglite:{database}', 'OPENMAIC_DATA_DIR': str(data),
                        'OPENMAIC_CLASSROOMS_DIR': str(data / 'classrooms'), 'PORT': '3799',
                        'ASSET_COLLECTION_INTERVAL_MS': '1000'}
        log = data / 'classroom.log'
        with log.open('wb') as output:
            server = subprocess.Popen([str(node), 'server.js'], cwd=app / 'runtime/openmaic-standalone', env=environment,
                                      stdout=output, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                text = log.read_text('utf-8', errors='replace')
                if 'Asset collection pass failed' in text or server.poll() is not None:
                    raise RuntimeError(text[-1500:])
                done = re.search(r'Asset collector reclaimed .*', text)
                if done:
                    return {'log': done[0]}
                time.sleep(1)
            raise RuntimeError('No cleanup within 90 s: ' + text[-1500:])
        finally:
            server.kill()
            server.wait(30)

    def service_logs():
        found = {}
        for log in (app / 'logs').rglob('*.log'):
            for line in MISSING_MODULE.findall(log.read_text('utf-8', errors='replace')):
                found.setdefault(log.name, {}).setdefault(line, 0)
                found[log.name][line] += 1
        if found:
            raise RuntimeError(json.dumps(found)[:2000])
        return {'missing_modules': 0}

    def browser():
        session, seen = Browser(app, work), {}
        try:
            for name, address in SCREENS.items():
                session.tool('browser_navigate', url=address)
                time.sleep(4)   # the first view fetches its own chunks after navigation
                text = session.tool('browser_evaluate', function=SCREEN)
                start = text.index('{')
                seen[name] = json.JSONDecoder().raw_decode(text[start:])[0]
        finally:
            session.close()
        for name, screen in seen.items():
            if screen['failed'] or screen['missing'] or not screen['text']:
                raise RuntimeError(json.dumps({name: screen}, ensure_ascii=False)[:3000])
        return seen

    def video():
        mark = 'probe' + uuid.uuid4().hex
        fields = b''.join(f'--{mark}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
                          for key, value in (('fps', '12'), ('quality', 'draft'), ('format', 'mp4')))
        body = (fields + f'--{mark}\r\nContent-Disposition: form-data; name="project"; filename="probe.zip"\r\n'
                f'Content-Type: application/zip\r\n\r\n'.encode() + export_project(app) + f'\r\n--{mark}--\r\n'.encode())
        request = urllib.request.Request(RENDERER + '/render', data=body, headers={
            'Content-Type': f'multipart/form-data; boundary={mark}', 'x-openmaic-client': 'probe'})
        with DIRECT.open(request, timeout=60) as response:
            job = json.load(response)['jobId']
        deadline = time.monotonic() + 420
        while time.monotonic() < deadline:
            with DIRECT.open(f'{RENDERER}/render/{job}', timeout=30) as response:
                state = json.load(response)
            if state['status'] in ('succeeded', 'failed', 'cancelled'):
                break
            time.sleep(2)
        if state['status'] != 'succeeded':
            raise RuntimeError(json.dumps(state)[:1500])
        movie = work / 'probe.mp4'
        with DIRECT.open(f'{RENDERER}/render/{job}/download', timeout=60) as response:
            movie.write_bytes(response.read())
        streams = json.loads(run([app / 'runtime/ffmpeg/bin/ffprobe.exe', '-v', 'error', '-count_frames',
                                  '-show_entries', 'stream=codec_type,codec_name,nb_read_frames', '-of', 'json', movie],
                                 60))['streams']
        kinds = {stream['codec_type']: stream for stream in streams}
        if int(kinds.get('video', {}).get('nb_read_frames', 0)) != 48 or 'audio' not in kinds:
            raise RuntimeError('Unexpected video: ' + json.dumps(streams))
        return {'bytes': movie.stat().st_size, 'frames': 48, 'codecs': [s['codec_name'] for s in streams]}

    def slide_preview():
        request = urllib.request.Request(RENDERER + '/preview', data=json.dumps(PROBE_SLIDE).encode(), headers={
            'Content-Type': 'application/json', 'x-openmaic-client': 'probe'})
        picture = work / 'slide.png'
        with DIRECT.open(request, timeout=120) as response:
            picture.write_bytes(response.read())
        found = json.loads(run([*python, '-c', PICTURE, picture], 60))
        if found['bars'] < 10000 or found['code_colors'] < 20:
            raise RuntimeError('The chart or the code is missing: ' + json.dumps(found))
        return found

    return {'libraries': libraries, 'local PageIndex': local_pageindex, 'DeepTutor modules': modules,
            'terminal': lambda: script(TERMINAL), 'desktop control': lambda: script(DESKTOP),
            'AI browser and fonts': browser, 'video export': video, 'slide preview': slide_preview,
            'classroom database': classroom_database, 'PowerPoint import': powerpoint,
            'classroom cleanup': classroom_cleanup,
            'service logs': service_logs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', required=True)
    parser.add_argument('--work', required=True)
    args = parser.parse_args()
    app, work = Path(args.app).resolve(strict=True), Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    failed = []
    for name, operation in checks(app, work).items():
        started = time.monotonic()
        try:
            state, detail = 'PASS', json.dumps(operation(), ensure_ascii=True)
        except Exception as error:
            failed.append(name)
            state, detail = 'FAIL', f'{type(error).__name__}: {error}'.encode('ascii', 'backslashreplace').decode()
        print(f'{name}: {state} ({time.monotonic() - started:.1f}s) {detail}', flush=True)
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
