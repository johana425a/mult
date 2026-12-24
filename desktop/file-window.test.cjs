'use strict';

const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { test } = require('node:test');
const { createFileWindows, sizeOnScreen } = require('./file-window.cjs');
const { applicationOrigin } = require('./transport.cjs');
const { isExternalPage } = require('./policy.cjs');

const PDF = 'deepsteam://app/files/attachments/s/a/notes.pdf?dt_workspace=';

const display = (width, height) => ({ getPrimaryDisplay: () => ({ workAreaSize: { width, height } }) });

function fixture({ load = async () => {} } = {}) {
  const windows = [];
  const opened = [];
  let nextId = 10;
  class TestWindow extends EventEmitter {
    constructor(options) {
      super();
      this.options = options;
      this.shown = 0;
      this.webContents = Object.assign(new EventEmitter(), { id: nextId++, setWindowOpenHandler: (handler) => { this.windowOpen = handler; } });
      windows.push(this);
    }
    setMenuBarVisibility() {}
    loadURL(url) { this.url = url; return load(url); }
    show() { this.shown++; }
    focus() { this.focused = true; }
    isDestroyed() { return Boolean(this.destroyed); }
    destroy() { this.destroyed = true; this.emit('closed'); }
  }
  const files = createFileWindows({ BrowserWindow: TestWindow, screen: display(1920, 1040), applicationOrigin, isExternalPage, openExternalPage: async (url) => { opened.push(url); }, icon: 'icon.png' });
  return { files, windows, opened };
}

test('a window is not larger than the screen beside the taskbar', () => {
  const wanted = { width: 1320, height: 900 };
  assert.deepEqual(sizeOnScreen(wanted, display(1920, 1040)), wanted);
  // 1366 x 768 at 125 %, and 1920 x 1080 at 150 %.
  assert.deepEqual(sizeOnScreen(wanted, display(1092, 566)), { width: 1092, height: 566 });
  assert.deepEqual(sizeOnScreen(wanted, display(1280, 672)), { width: 1280, height: 672 });
});

test('files get a window of their own and pages do not', () => {
  const { files } = fixture();
  assert.equal(files.isFile(PDF), true);
  assert.equal(files.isFile('deepsteam://app/api/knowledge-bases/kb/files/page.png'), true);
  assert.equal(files.isFile('deepsteam://classroom/classroom/abc'), false);
  assert.equal(files.isFile('deepsteam://app/chat/files/one'), false);
  assert.equal(files.isFile('https://example.com/files/a.pdf'), false);
});

test('a file window has no authority beyond reading its own file', () => {
  const { files, windows } = fixture();
  files.open(PDF + '#page=3');
  const [window] = windows;
  const preferences = window.options.webPreferences;
  assert.equal(preferences.preload, undefined);
  assert.equal(preferences.sandbox, true);
  assert.equal(preferences.nodeIntegration, false);
  assert.equal(window.url, PDF + '#page=3');
  const request = { webContentsId: window.webContents.id, method: 'GET', url: PDF };
  assert.equal(files.allows(request), true);
  assert.equal(files.allows({ ...request, method: 'POST' }), false);
  assert.equal(files.allows({ ...request, url: 'deepsteam://app/api/sessions' }), false);
  assert.equal(files.allows({ ...request, webContentsId: 1 }), false);
  assert.equal(files.allows({ ...request, webContentsId: undefined }), false);
  window.destroy();
  assert.equal(files.allows(request), false);
});

test('only a PDF is served to a file window without a sandbox policy', async () => {
  const { files } = fixture();
  const headers = files.requestHeaders({ url: PDF, requestHeaders: { accept: '*/*' } });
  assert.equal(headers.origin, 'deepsteam://app');
  const own = new Request(PDF, { headers: { 'x-deepsteam-file-window': headers['x-deepsteam-file-window'] } });
  const answer = (type) => new Response('body', { status: 206, headers: { 'content-type': type, 'content-range': 'bytes 0-3/9' } });
  for (const type of ['text/html; charset=utf-8', 'image/svg+xml', 'application/xhtml+xml', 'text/plain', '']) {
    const shown = files.present(own, answer(type));
    assert.equal(shown.headers.get('content-security-policy'), 'sandbox', type);
    assert.equal(shown.headers.get('x-content-type-options'), 'nosniff', type);
    assert.equal(shown.status, 206);
    assert.equal(shown.headers.get('content-range'), 'bytes 0-3/9');
    assert.equal(await shown.text(), 'body');
  }
  assert.equal(files.present(own, answer('application/pdf')).headers.get('content-security-policy'), null);
  const page = answer('text/html');
  assert.equal(files.present(new Request(PDF), page), page);
});

test('the same file comes to the front instead of opening twice', () => {
  const { files, windows } = fixture();
  files.open(PDF);
  files.open(PDF + '#page=2');
  assert.equal(windows.length, 1);
  assert.equal(windows[0].focused, true);
  files.open('deepsteam://app/files/attachments/s/b/other.png');
  assert.equal(windows.length, 2);
  files.close();
  assert.ok(windows.every((window) => window.destroyed));
});

test('links leave a file window for the browser or go nowhere', () => {
  const { files, windows, opened } = fixture();
  files.open(PDF);
  const [window] = windows;
  let prevented = 0;
  const event = { preventDefault: () => { prevented++; } };
  window.webContents.emit('will-navigate', event, 'https://example.com/');
  window.webContents.emit('will-navigate', event, 'deepsteam://app/chat');
  window.webContents.emit('will-redirect', event, 'file:///etc/passwd');
  assert.equal(prevented, 3);
  assert.equal(window.windowOpen({ url: 'https://example.org/' }).action, 'deny');
  assert.equal(window.windowOpen({ url: 'deepsteam://app/chat' }).action, 'deny');
  assert.deepEqual(opened, ['https://example.com/', 'https://example.org/']);
});

test('a file that can only be downloaded shows no empty window and is not cut off', async () => {
  let fail;
  const { files, windows } = fixture({ load: () => new Promise((_resolve, reject) => { fail = reject; }) });
  files.open(PDF);
  const [window] = windows;
  const item = new EventEmitter();
  files.downloading(window.webContents, item);
  fail(new Error('ERR_FAILED'));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(window.shown, 0);
  assert.equal(window.isDestroyed(), false);
  item.emit('done');
  assert.equal(window.isDestroyed(), true);
  files.downloading({ id: 1 }, new EventEmitter());
});

test('a file that cannot be loaded leaves no window behind', async () => {
  const { files, windows } = fixture({ load: async () => { throw new Error('ERR_FAILED'); } });
  files.open(PDF);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(windows[0].isDestroyed(), true);
});
