'use strict';

// Deterministic Electron/DOM fixtures. No services, network, or credentials.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { EventEmitter } = require('node:events');
const { pathToFileURL } = require('node:url');
const root = path.resolve(__dirname, '..');
const main = fs.readFileSync(path.join(__dirname, 'main.cjs'), 'utf8');
const preload = fs.readFileSync(path.join(__dirname, 'preload.cjs'), 'utf8');
const html = fs.readFileSync(path.join(__dirname, 'starting.html'), 'utf8');
// The DOM tests borrow jsdom from the built web frontend when one exists. A
// fresh checkout has no runtime/native-frontend.json; the main-process tests
// below still run there and only the DOM tests are skipped.
function loadJsdom() {
  const candidates = [];
  try { candidates.push(path.join(root, JSON.parse(fs.readFileSync(path.join(root, 'runtime', 'native-frontend.json'), 'utf8')).root)); } catch {}
  candidates.push(path.join(root, 'upstream', 'DeepTutor', 'web'));
  for (const folder of candidates) {
    try { return require(path.join(folder, 'node_modules', 'jsdom', 'lib', 'api.js')).JSDOM; } catch {}
  }
  return null;
}
const JSDOM = loadJsdom();
// The main process answers the startup page's own question with the learner's wording.
const { splashCopy } = require('./startup-copy.cjs');
const chineseWording = channel => (channel === 'deepsteam:startup-copy-now' ? { language: 'zh', ...splashCopy('zh') } : null);
const domTest = JSDOM ? {} : { skip: 'jsdom is not installed in this checkout' };
const flush = () => new Promise(resolve => setImmediate(resolve));
const offline = async () => { throw Object.assign(new Error('fixture: no portal'), { code: 'ECONNREFUSED' }); };

async function desktopFixture(options = {}) {
  const children = [];
  const windows = [];
  const diagnostics = [];
  const events = [];
  const ipc = new Map();
  const openedPaths = [];
  const alerts = [];
  const timers = new Map();
  const files = new Map(Object.entries(options.files || {}));
  const dialogs = [];
  const clipboardWrites = [];
  const processHandlers = new Map();
  const relaunches = [];
  let timerSequence = 0;
  const app = new EventEmitter();
  let quits = 0;
  Object.assign(app, { setPath() {}, setAppLogsPath() {}, commandLine: { appendSwitch() {} }, requestSingleInstanceLock: () => true, whenReady: () => Promise.resolve(), quit() { quits++; },
    getPreferredSystemLanguages: () => options.systemLanguages || [], getVersion: () => '9.9.9-fixture',
    relaunch: (value) => relaunches.push(value || {}), exit() { quits++; } });
  class TestWindow extends EventEmitter {
    constructor(config = {}) {
      super(); this.sent = [];
      if (config.show === false) this.hidden = true; this.navigations = []; this.webContents = new EventEmitter();
      const contents = this.webContents;
      contents.currentURL = ''; contents.loading = false;
      contents.getURL = () => contents.currentURL;
      contents.isLoadingMainFrame = () => contents.loading;
      contents.send = (...args) => this.sent.push(args);
      contents.setWindowOpenHandler = () => {};
      contents.stop = () => { contents.loading = false; };
      contents.session = { setPermissionRequestHandler() {}, setPermissionCheckHandler() {}, on() {} };
      windows.push(this);
    }
    isDestroyed() { return false; }
    hide() { this.hidden = true; }
    show() { this.hidden = false; }
    isVisible() { return !this.hidden; }
    isMinimized() { return false; }
    focus() {}
    setMenuBarVisibility() {}
    loadFile(file) { this.webContents.currentURL = pathToFileURL(file).href; queueMicrotask(() => { this.webContents.emit('dom-ready'); this.webContents.emit('did-finish-load'); }); return Promise.resolve(); }
    loadURL(url) {
      this.navigations.push(url);
      if (options.loadURL) return options.loadURL(this.webContents, url, this.navigations.length);
      this.webContents.currentURL = url;
      queueMicrotask(() => this.webContents.emit('did-finish-load'));
      return Promise.resolve();
    }
  }
  const fakeFs = {
    existsSync: file => (file === path.join(root, 'scripts', 'desktop_runtime.py') && !options.noInstall) || (file === path.join(root, 'runtime', 'python', 'python.exe') && !options.noPython)
      || (options.asset !== undefined && file.endsWith('native-frontend.json'))
      || (options.asset !== undefined && file.endsWith(path.join(options.distDir || '.next-contest-native', 'static')))
      || (options.marker !== undefined && file.endsWith('video-follow-cache-version')),
    readFileSync: file => {
      for (const [suffix, value] of files) if (file.endsWith(suffix)) return typeof value === 'function' ? value() : value;
      if (file.endsWith('video-follow-cache-version')) return options.marker;
      if (/startup-report\.json$|desktop-preferences\.json$|interface\.json$/.test(file)) throw Object.assign(new Error('missing'), { code: 'ENOENT' });
      return '{}';
    },
    renameSync: (from, to) => { files.set(path.basename(to), files.get('pending:' + from)); files.delete('pending:' + from); },
    unlinkSync() {},
    promises: {
      readFile: async file => file.endsWith('native-frontend.json')
        ? JSON.stringify({ root: 'runtime/native-frontends/fixture' }) : Buffer.from(options.asset),
      readdir: async () => [{ name: 'same-url.js', isDirectory: () => false, isFile: () => true }],
    },
    mkdirSync() { if (options.readOnlyState) throw Object.assign(new Error('fixture'), { code: 'EACCES' }); },
    writeFileSync: (file, value) => { if (String(file).endsWith('.tmp')) files.set('pending:' + file, value); else (options.writeMarker || (() => {}))(file, value); },
    appendFileSync: (_file, value) => { const entry = JSON.parse(value); events.push(entry); if (entry.code !== 'OK') diagnostics.push(entry); },
  };
  vm.runInNewContext(main, {
    __dirname: options.asar ? path.join(root, 'runtime', 'desktop', 'resources', 'app.asar') : __dirname,
    process: { argv: options.argv || [], env: { FAKE_API_KEY: 'must-not-inherit' }, pid: 1234, platform: 'win32',
      on: (name, handler) => processHandlers.set(name, handler) },
    setTimeout: (callback, milliseconds) => {
      if (milliseconds === 900 || milliseconds === 15000) return queueMicrotask(callback);
      if (options.fakeTimers) {
        const id = ++timerSequence;
        timers.set(id, { callback, milliseconds });
        return id;
      }
      return setTimeout(callback, milliseconds).unref();
    },
    clearTimeout: options.fakeTimers ? id => timers.delete(id) : clearTimeout,
    URL, AbortController, AbortSignal, setInterval: () => 1, clearInterval() {},
    require(module) {
      if (module === 'node:net') return { connect: ({ port }) => {
        const socket = Object.assign(new EventEmitter(), { destroy() {}, setTimeout() {} });
        queueMicrotask(() => (options.ended?.has(port)
          ? socket.emit('error', Object.assign(new Error('fixture'), { code: 'ECONNREFUSED' })) : socket.emit('timeout')));
        return socket;
      }};
      if (module === './service-watch.cjs') {
        const real = require('./service-watch.cjs');
        return { ...real, createServiceWatch: config => real.createServiceWatch({ ...config, checkMs: 2 }) };
      }
      if (module === 'electron') return {
        app, BrowserWindow: TestWindow, screen: { getPrimaryDisplay: () => ({ workAreaSize: { width: 1920, height: 1040 } }) }, protocol: { registerSchemesAsPrivileged() {}, handle() {} }, session: { defaultSession: { on() {}, cookies: options.cookies || new EventEmitter(), clearCache: options.clearCache || (async () => {}), protocol: { handle() {}, unhandle() {} }, webRequest: { onBeforeRequest() {}, onBeforeSendHeaders() {} } } }, net: { fetch() {} },
        dialog: { showErrorBox: (...args) => alerts.push(args), showMessageBox: async (_owner, value) => { dialogs.push(value); return { response: options.closeResponse ?? 0 }; },
          showMessageBoxSync: (_owner, value) => { dialogs.push(value); return options.closeResponse ?? 0; } },
        clipboard: { writeText: value => clipboardWrites.push(value) },
        ...(options.tray ? { Tray: class extends EventEmitter { setToolTip(value) { this.tooltip = value; } setContextMenu(value) { this.menu = value; options.tray.menus.push(value); } destroy() {} },
          Menu: { buildFromTemplate: items => items }, nativeImage: { createFromPath: () => ({ isEmpty: () => true }), createFromBitmap: () => ({}) } } : {}),
        ipcMain: { handle: (name, handler) => ipc.set(name, handler), on: (name, handler) => ipc.set(name, handler) },
        shell: { openExternal() {}, openPath: async value => { openedPaths.push(value); return ''; } },
      };
      if (module === './storage-migration.cjs') return { MIGRATION_PATH: '/__fixture__', MIGRATION_HTML: '', migrateOwnedOriginStorage: async () => {} };
      if (module === 'node:child_process') return { spawn: (_program, args, config) => { const child = new EventEmitter(); child.args = args; child.config = config; child.stdout = new EventEmitter(); children.push(child); return child; } };
      if (module === 'node:fs') return fakeFs;
      if (module === './transport.cjs') return { ...require('./transport.cjs'), loopbackFetch: options.loopbackFetch || offline };
      if (module === './policy.cjs') return require('./policy.cjs');
      return require(module);
    },
  });
  await flush();
  return { app, children, window: windows[0], diagnostics, events, ipc, openedPaths, alerts, timers, quits: () => quits,
    files, dialogs, clipboardWrites, processHandlers, relaunches };
}

function eventFor(fixture) { return { sender: fixture.window.webContents }; }
function stages(fixture) {
  return fixture.window.sent.filter(([channel]) => channel === 'deepsteam:startup-status').map(([, stage]) => stage);
}
async function startServices(fixture, code = 0) { fixture.children[0].emit('exit', code); await flush(); }

test('an unfinished move is tried once more, and noted before the services start', async () => {
  const journal = JSON.stringify({ state: 'profile_done' });
  const notes = [];
  const options = { files: { 'journal.json': journal }, writeMarker: file => notes.push(path.basename(String(file))) };
  const fixture = await desktopFixture(options);
  const isMove = child => child.args.some(value => String(value).endsWith('previous_install_migration.py'));
  assert.deepEqual(fixture.children.map(isMove), [true]);
  fixture.children[0].emit('exit', 1);  // it died without a result
  await flush();
  assert.deepEqual(fixture.children.map(isMove), [true, true]);
  assert.ok(!notes.includes('services-started'));
  fixture.children[1].emit('exit', 1);
  await flush();
  assert.equal(notes.filter(name => name === 'services-started').length, 1);
  assert.deepEqual(fixture.children.map(isMove), [true, true, false]);
  const copies = fixture.window.sent.filter(([channel]) => channel === 'deepsteam:startup-copy');
  assert.match(JSON.stringify(copies.at(-1)), /still complete in the earlier version/);
});

test('a postponed move does not start the services, and says what to do', async () => {
  for (const [reason, advice] of [['previous_running', /Exit the earlier DeepSteam|earlier DeepSteam/i], ['file_in_use', /security software/i]]) {
    const notes = [];
    const fixture = await desktopFixture({ files: { 'journal.json': JSON.stringify({ state: 'copying' }) },
      writeMarker: file => notes.push(path.basename(String(file))) });
    const helper = fixture.children[0];
    helper.stdout.emit('data', `{"event":"result","state":"copying","reason":"${reason}"}\n`);
    helper.emit('exit', 0);
    await flush();
    assert.equal(fixture.children.length, 1);
    assert.ok(!notes.includes('services-started'));
    assert.equal(stages(fixture).at(-1), 'error-services');
    const failure = fixture.window.sent.filter(([channel]) => channel === 'deepsteam:startup-failure').at(-1);
    assert.match(JSON.stringify(failure), advice);
  }
});

test('same URL with changed static bytes refreshes only HTTP cache, and unchanged bytes reuse it', async () => {
  const markers = [];
  let clears = 0;
  const options = { asar: true, asset: 'first', clearCache: async () => { clears++; },
    writeMarker: (_file, value) => markers.push(value) };
  await desktopFixture(options);
  assert.match(markers[0], /^desktop-static-v3-[0-9a-f]{64}$/);
  await desktopFixture({ ...options, marker: markers[0] });
  assert.equal(clears, 1);
  await desktopFixture({ ...options, marker: markers[0], asset: 'other' });
  assert.equal(clears, 2);
  assert.notEqual(markers[0], markers[1]);
});

test('cache and video session failures cannot block the desktop or expose private diagnostics', async () => {
  const fixture = await desktopFixture({
    clearCache: async () => { throw Object.assign(new Error('sensitive details'), { code: 'LOCKED' }); },
    writeMarker: () => assert.fail('Do not mark a failed cache refresh as complete'),
    cookies: { on() { throw new Error('sensitive details'); } },
  });
  assert.equal(fixture.children.length, 1);
  assert.deepEqual(fixture.diagnostics.map(item => item.phase), ['asset_cache', 'video_observer']);
  assert.doesNotMatch(JSON.stringify(fixture.diagnostics), /sensitive/);
});

test('startup waits for the actual service result, works from app.asar, and inherits no API key', async () => {
  const fixture = await desktopFixture({ asar: true });
  assert.equal(fixture.window.navigations.length, 0);
  assert.equal(stages(fixture).includes('opening'), false);
  assert.equal(fixture.children[0].config.env.FAKE_API_KEY, undefined);
  assert.equal(fixture.children[0].config.stdio, 'ignore');
  await startServices(fixture);
  assert.equal(stages(fixture).includes('opening'), true);
  assert.equal(fixture.window.navigations[0], 'deepsteam://app/connect');
  assert.equal(fixture.alerts.length, 0);
  assert.equal(fixture.events.some(entry => entry.phase === 'page_loaded' && entry.port === 3792 && entry.code === 'OK'), true);
});

test('a service that ends while a page is open is started again, and quitting waits for it', async () => {
  const ended = new Set();
  const fixture = await desktopFixture({ ended });
  await startServices(fixture);
  const settle = () => new Promise(resolve => setTimeout(resolve, 60));
  await settle();
  assert.equal(fixture.children.length, 1, 'nothing is started while every service answers');
  ended.add(8011);
  await settle();
  assert.equal(fixture.children.length, 2, 'one restart at a time');
  assert.equal(fixture.children[1].args.includes('ensure-owned'), true);
  assert.equal(fixture.window.navigations.length, 1, 'the open page stays');
  fixture.app.emit('before-quit', { preventDefault() {} });
  await flush();
  assert.equal(fixture.children.length, 2);
  ended.clear();
  fixture.children[1].emit('exit', 0);
  await flush(); await flush();
  assert.equal(fixture.children[2].args.includes('stop-owned'), true);
  assert.deepEqual(fixture.events.filter(entry => entry.services).map(entry => [entry.phase, ...entry.services, entry.code]),
    [['service_lost', 'engine', 'OK'], ['service_restarted', 'engine', 'OK']]);
});

test('a failed service start is separate from a failed page and diagnostics contain only fixed fields', async () => {
  const fixture = await desktopFixture();
  await startServices(fixture, 1);
  assert.equal(stages(fixture).includes('error-services'), true);
  assert.equal(fixture.window.navigations.length, 0);
  assert.equal(fixture.events.some(entry => entry.phase === 'page_loaded'), false);
  assert.deepEqual(Object.keys(fixture.diagnostics[0]).sort(), ['code', 'phase', 'port', 'timestamp']);
  assert.equal(fixture.diagnostics[0].phase, 'service_start');
  assert.equal(fixture.diagnostics[0].code, 'EXIT_1');
});

test('a real page failure remains visible without reporting a service failure', async () => {
  const fixture = await desktopFixture({ loadURL: () => Promise.reject(Object.assign(new Error('https://secret.test/?api_key=not-for-logs'), { code: 'ERR_CONNECTION_REFUSED', errno: -102 })) });
  await startServices(fixture);
  assert.equal(stages(fixture).includes('error-page'), true);
  assert.equal(stages(fixture).includes('error-services'), false);
  assert.equal(fixture.diagnostics[0].phase, 'page_open');
  assert.equal(fixture.diagnostics[0].port, 3792);
  assert.equal(fixture.diagnostics[0].code, 'NET_-102');
  assert.doesNotMatch(JSON.stringify(fixture.diagnostics), /secret|api_key|https|stack/);
  assert.equal(fixture.alerts.length, 0);
  assert.equal(fixture.events.some(entry => entry.phase === 'page_loaded'), false);
});

test('ERR_ABORTED is accepted only when an observed local login redirect actually finishes', async () => {
  const fixture = await desktopFixture({ loadURL: contents => {
    contents.loading = true;
    contents.emit('did-start-navigation', {}, 'deepsteam://app/register', false, true);
    setImmediate(() => {
      contents.currentURL = 'deepsteam://app/register';
      contents.emit('did-finish-load');
      contents.loading = false;
      contents.emit('did-stop-loading');
    });
    return Promise.reject(Object.assign(new Error('aborted'), { code: 'ERR_ABORTED', errno: -3 }));
  } });
  await startServices(fixture); await flush();
  assert.equal(stages(fixture).some(stage => stage.startsWith('error-')), false);
  assert.equal(fixture.window.webContents.getURL(), 'deepsteam://app/register');
  assert.equal(fixture.diagnostics.length, 0);
  assert.equal(fixture.alerts.length, 0);
  assert.equal(fixture.events.some(entry => entry.phase === 'page_loaded'), true);
});

test('ERR_ABORTED without a successful local navigation is a real visible failure', async () => {
  const fixture = await desktopFixture({ loadURL: () => Promise.reject(Object.assign(new Error('aborted'), { code: 'ERR_ABORTED', errno: -3 })) });
  await startServices(fixture);
  assert.equal(stages(fixture).includes('error-page'), true);
  assert.equal(fixture.diagnostics[0].code, 'NET_-3');
});

test('a redirected main-frame load that fails is not hidden behind ERR_ABORTED', async () => {
  const fixture = await desktopFixture({ loadURL: contents => {
    contents.loading = true;
    contents.emit('did-start-navigation', {}, 'deepsteam://app/login', false, true);
    setImmediate(() => contents.emit('did-fail-load', {}, -102, 'do not log raw errors', 'deepsteam://app/login', true));
    return Promise.reject(Object.assign(new Error('aborted'), { code: 'ERR_ABORTED', errno: -3 }));
  } });
  await startServices(fixture); await flush();
  assert.equal(stages(fixture).includes('error-page'), true);
  assert.equal(fixture.diagnostics[0].code, 'NET_-102');
});

test('a redirected load that stops without finish remains a failure', async () => {
  const fixture = await desktopFixture({ loadURL: contents => {
    contents.loading = true;
    contents.emit('did-start-navigation', {}, 'deepsteam://app/login', false, true);
    setImmediate(() => { contents.loading = false; contents.emit('did-stop-loading'); });
    return Promise.reject(Object.assign(new Error('aborted'), { code: 'ERR_ABORTED', errno: -3 }));
  } });
  await startServices(fixture); await flush();
  assert.equal(stages(fixture).includes('error-page'), true);
});

test('stop-before-ERR_ABORTED-rejection immediately shows a recoverable error', async () => {
  const fixture = await desktopFixture({ loadURL: contents => {
    contents.loading = true;
    contents.emit('did-start-navigation', {}, 'deepsteam://app/login', false, true);
    contents.loading = false;
    contents.emit('did-stop-loading');
    return Promise.reject(Object.assign(new Error('aborted'), { code: 'ERR_ABORTED', errno: -3 }));
  } });
  await startServices(fixture);
  assert.equal(stages(fixture).includes('error-page'), true);
  assert.equal(fixture.diagnostics[0].code, 'NET_-3');
  assert.equal(fixture.events.some(entry => entry.phase === 'page_loaded'), false);
  assert.equal(fixture.ipc.get('deepsteam:retry-startup')(eventFor(fixture)), true);
  await flush();
  assert.equal(fixture.children[1].args[3], 'ensure-owned');
  fixture.children[1].emit('exit', 0); await flush();
});

test('finish-before-ERR_ABORTED-rejection remains a successful actual local load', async () => {
  const fixture = await desktopFixture({ loadURL: contents => {
    contents.loading = true;
    contents.emit('did-start-navigation', {}, 'deepsteam://app/login', false, true);
    contents.currentURL = 'deepsteam://app/login';
    contents.emit('did-finish-load');
    contents.loading = false;
    contents.emit('did-stop-loading');
    return Promise.reject(Object.assign(new Error('aborted'), { code: 'ERR_ABORTED', errno: -3 }));
  } });
  await startServices(fixture);
  assert.equal(stages(fixture).some(stage => stage.startsWith('error-')), false);
  assert.equal(fixture.diagnostics.length, 0);
  assert.equal(fixture.events.some(entry => entry.phase === 'page_loaded'), true);
  assert.equal(fixture.window.webContents.getURL(), 'deepsteam://app/login');
});

test('a stuck page load has a bounded deadline and remains retryable without a real wait', async () => {
  const fixture = await desktopFixture({ fakeTimers: true, loadURL: contents => { contents.loading = true; return new Promise(() => {}); } });
  await startServices(fixture);
  const deadline = [...fixture.timers.values()].find(timer => timer.milliseconds === 45000);
  assert.ok(deadline);
  deadline.callback(); await flush();
  assert.equal(stages(fixture).includes('error-page'), true);
  assert.equal(fixture.diagnostics[0].code, 'PAGE_LOAD_TIMEOUT');
  assert.equal(fixture.events.some(entry => entry.phase === 'page_loaded'), false);
  assert.equal(fixture.timers.size, 0);
  assert.equal(fixture.ipc.get('deepsteam:retry-startup')(eventFor(fixture)), true);
  await flush();
  fixture.app.emit('before-quit', { preventDefault() {} }); await flush();
  assert.equal(fixture.timers.size, 0);
  assert.equal(fixture.children[1].args[3], 'ensure-owned');
  fixture.children[1].emit('exit', 0); await flush();
  assert.equal(fixture.children[2].args[3], 'stop-owned');
  fixture.children[2].emit('exit', 0); await flush();
});

test('service retry is single flight and cleans its own failed claim before starting again', async () => {
  const fixture = await desktopFixture();
  await startServices(fixture, 1);
  const retry = fixture.ipc.get('deepsteam:retry-startup');
  assert.equal(retry(eventFor(fixture)), true);
  assert.equal(retry(eventFor(fixture)), false);
  await flush();
  assert.equal(fixture.children[1].args[3], 'stop-owned');
  fixture.children[1].emit('exit', 0); await flush();
  assert.equal(fixture.children[2].args[3], 'start-owned');
  assert.equal(fixture.children[2].args[5], fixture.children[0].args[5]);
  fixture.children[2].emit('exit', 0); await flush();
  assert.equal(fixture.window.navigations.length, 1);
});

test('failed ownership cleanup prevents a retry from starting another service set', async () => {
  const fixture = await desktopFixture();
  await startServices(fixture, 1);
  fixture.ipc.get('deepsteam:retry-startup')(eventFor(fixture)); await flush();
  fixture.children[1].emit('exit', 1); await flush();
  assert.equal(fixture.children.length, 2);
  assert.equal(stages(fixture).includes('error-cleanup'), true);
});

test('page retry revalidates its claim before reloading without stopping healthy services', async () => {
  const fixture = await desktopFixture({ loadURL: (contents, url, attempt) => {
    if (attempt === 1) return Promise.reject(Object.assign(new Error('failure'), { errno: -102 }));
    contents.currentURL = url; queueMicrotask(() => contents.emit('did-finish-load')); return Promise.resolve();
  } });
  await startServices(fixture);
  assert.equal(fixture.ipc.get('deepsteam:retry-startup')(eventFor(fixture)), true);
  await flush();
  assert.equal(fixture.children[1].args[3], 'ensure-owned');
  assert.equal(fixture.children[1].args[5], fixture.children[0].args[5]);
  assert.equal(fixture.window.navigations.length, 1);
  fixture.children[1].emit('exit', 0); await flush();
  assert.equal(fixture.window.navigations.length, 2);
});

test('a failed recheck stays retryable without clearing a previously working desktop claim', async () => {
  const fixture = await desktopFixture({ loadURL: () => Promise.reject(new Error('fixture')) });
  await startServices(fixture);
  const retry = fixture.ipc.get('deepsteam:retry-startup');
  assert.equal(retry(eventFor(fixture)), true);
  await flush();
  fixture.children[1].emit('exit', 1); await flush();
  assert.equal(stages(fixture).at(-1), 'error-services');
  assert.equal(retry(eventFor(fixture)), true);
  await flush();
  assert.deepEqual(fixture.children.map(child => child.args[3]), ['start-owned', 'ensure-owned', 'ensure-owned']);
  fixture.children[2].emit('exit', 0); await flush();
});

test('closing cancels page recovery and shutdown uses the same owned claim', async () => {
  const fixture = await desktopFixture({ loadURL: contents => { contents.loading = true; return new Promise(() => {}); } });
  await startServices(fixture);
  fixture.app.emit('before-quit', { preventDefault() {} }); await flush();
  assert.equal(fixture.diagnostics.length, 0);
  assert.equal(fixture.children[1].args[3], 'stop-owned');
  assert.equal(fixture.children[1].args[5], fixture.children[0].args[5]);
  assert.equal(fixture.ipc.get('deepsteam:retry-startup')(eventFor(fixture)), false);
  fixture.children[1].emit('exit', 0); await flush();
  assert.equal(fixture.quits(), 1);
});

test('closing during service startup waits for its ownership journal then stops only that claim', async () => {
  const fixture = await desktopFixture();
  fixture.app.emit('before-quit', { preventDefault() {} });
  assert.equal(fixture.children.length, 1);
  await startServices(fixture);
  assert.equal(fixture.window.navigations.length, 0);
  assert.equal(fixture.children[1].args[3], 'stop-owned');
  fixture.children[1].emit('exit', 0); await flush();
});

test('log opening accepts only the packaged startup window and never a caller-supplied path', async () => {
  const fixture = await desktopFixture();
  await startServices(fixture, 1);
  const openLogs = fixture.ipc.get('deepsteam:open-startup-logs');
  assert.equal(await openLogs({ sender: { getURL: () => fixture.window.webContents.getURL() } }), false);
  assert.equal(await openLogs(eventFor(fixture), 'C:/not-our-data'), true);
  assert.deepEqual(fixture.openedPaths, [path.join(root, 'logs')]);
  fixture.window.webContents.currentURL = 'deepsteam://app/connect';
  assert.equal(await openLogs(eventFor(fixture)), false);
});

test('dark startup markup remains accessible, indeterminate and motion respectful', () => {
  assert.match(html, /role="progressbar"/);
  assert.doesNotMatch(html, /aria-valuenow/);
  assert.match(html, /aria-live="polite"/);
  assert.match(html, /prefers-reduced-motion:\s*reduce/);
  assert.match(html, /color-scheme:\s*dark/);
  assert.match(html, /--paper: #1c1814/); assert.match(html, /--panel: #241f1a/); assert.match(html, /--accent: #d97a48/);
  assert.match(html, /default-src 'none'; style-src 'unsafe-inline'/);
  assert.doesNotMatch(html.replaceAll('xmlns="http://www.w3.org/2000/svg"', ''), /<script|https?:\/\//);
});

test('startup mark turns as one rigid field and never regroups its dots', () => {
  assert.match(html, /\.bloom \.field \{[^}]*ds-field-turn \d+s linear infinite/);
  assert.match(html, /@keyframes ds-field-turn \{ to \{ rotate: 360deg; \} \}/);
  // A rule or custom property on the single dots would change their pattern.
  assert.doesNotMatch(html, /\.field circle|--k:|@property/);
});

test('preload distinguishes error phases and exposes no retry/log capability to model pages', domTest, async () => {
  const dom = new JSDOM(html, { url: pathToFileURL(path.join(__dirname, 'starting.html')).href });
  let receive; let exposed;
  vm.runInNewContext(preload, { window: dom.window, document: dom.window.document, require: () => ({
    contextBridge: { exposeInMainWorld: (_name, value) => { exposed = value; } },
    ipcRenderer: { on: (_event, handler) => { receive = handler; }, invoke: async () => false, sendSync: chineseWording },
  }) });
  dom.window.dispatchEvent(new dom.window.Event('DOMContentLoaded'));
  receive({}, 'error-page');
  assert.match(dom.window.document.getElementById('startup-status').textContent, /服务已启动/);
  assert.equal(dom.window.document.getElementById('startup-progress').hidden, true);
  assert.equal(dom.window.document.getElementById('startup-actions').hidden, false);
  assert.equal(dom.window.document.getElementById('startup-retry').disabled, false);
  receive({}, 'starting');
  assert.equal(dom.window.document.getElementById('startup-actions').hidden, true);
  assert.equal(dom.window.document.getElementById('startup-progress').hidden, false);
  receive({}, 'error-services');
  assert.match(dom.window.document.getElementById('startup-status').textContent, /未能完成启动/);
  assert.deepEqual(Object.keys(exposed).sort(), [
    'bilibiliPlayback', 'bilibiliSessionStatus', 'domesticVideo', 'importBilibiliSubtitles',
    'learnerNotice', 'onBilibiliSessionChanged', 'openBilibiliLogin', 'openOfficial', 'openRegisteredWorkspaceDirectory',
    'openUninstaller', 'openWorkspaceDirectory', 'pickWorkspaceDirectory', 'signOutBilibili', 'version', 'webSocketUrl'
  ].sort());
  dom.window.close();
});

function startupDisplayFixture(options = {}) {
  const dom = new JSDOM(html, { url: options.appPage ? 'deepsteam://app/connect' : pathToFileURL(path.join(__dirname, 'starting.html')).href, pretendToBeVisual: true });
  const timers = new Map();
  const mediaListeners = new Set();
  const media = { matches: !!options.reducedMotion, addEventListener: (_event, callback) => mediaListeners.add(callback) };
  let timerSequence = 0;
  let hidden = false;
  let receive;
  Object.defineProperty(dom.window.document, 'hidden', { get: () => hidden });
  dom.window.matchMedia = () => media;
  dom.window.setInterval = (callback, delay) => { const id = ++timerSequence; timers.set(id, { callback, delay }); return id; };
  dom.window.clearInterval = id => timers.delete(id);
  vm.runInNewContext(preload, { window: dom.window, document: dom.window.document, require: () => ({
    contextBridge: { exposeInMainWorld() {} },
    ipcRenderer: { on: (_event, handler) => { receive = handler; }, invoke: async () => false, sendSync: chineseWording },
  }) });
  dom.window.dispatchEvent(new dom.window.Event('DOMContentLoaded'));
  return {
    dom, receive, timers,
    element: id => dom.window.document.getElementById(id),
    hidden(value) { hidden = value; dom.window.document.dispatchEvent(new dom.window.Event('visibilitychange')); },
    reducedMotion(value) { media.matches = value; for (const callback of mediaListeners) callback(); },
  };
}

test('startup tips rotate readably without changing or advancing real readiness', domTest, () => {
  const fixture = startupDisplayFixture();
  const status = fixture.element('startup-status').textContent;
  const firstTip = fixture.element('startup-tip').textContent;
  assert.deepEqual([...fixture.timers.values()].map(t => t.delay).sort(), [2600,4200]);
  const timer = [...fixture.timers.values()].find(t => t.delay === 4200);
  assert.equal(timer.delay, 4200);
  for (let i = 0; i < 20; i++) timer.callback();
  assert.notEqual(fixture.element('startup-tip').textContent, firstTip);
  assert.equal(fixture.element('startup-status').textContent, status);
  assert.equal(fixture.element('startup-svc-harness').dataset.state, 'active');
  assert.equal(fixture.element('startup-step-page').dataset.state, 'pending');
  assert.equal(fixture.element('startup-progress').hasAttribute('aria-valuenow'), false);
  fixture.receive({}, 'opening');
  assert.equal(fixture.element('startup-svc-harness').dataset.state, 'complete');
  assert.equal(fixture.element('startup-step-page').getAttribute('aria-current'), 'step');
  assert.equal(fixture.element('startup-phase-label').textContent, '即将进入');
  assert.equal(fixture.timers.size, 1);
  fixture.receive({}, 'untrusted invented stage');
  assert.equal(fixture.element('startup-svc-harness').dataset.state, 'complete');
  fixture.dom.window.dispatchEvent(new fixture.dom.window.Event('pagehide'));
  assert.equal(fixture.timers.size, 0);
  fixture.dom.window.close();
});

test('hidden, failed and reduced-motion startup pages stop tip timers and resume only when appropriate', domTest, () => {
  const fixture = startupDisplayFixture({ reducedMotion: true });
  assert.equal(fixture.timers.size, 0);
  fixture.reducedMotion(false);
  assert.equal(fixture.timers.size, 2);
  fixture.hidden(true);
  assert.equal(fixture.timers.size, 0);
  assert.equal(fixture.dom.window.document.documentElement.dataset.startupPaused, 'true');
  fixture.hidden(false);
  assert.equal(fixture.timers.size, 2);
  fixture.receive({}, 'error-page');
  assert.equal(fixture.timers.size, 0);
  assert.equal(fixture.element('startup-svc-harness').dataset.state, 'complete');
  assert.equal(fixture.element('startup-progress').hidden, true);
  assert.equal(fixture.element('startup-actions').hidden, false);
  fixture.hidden(false);
  assert.equal(fixture.timers.size, 0);
  fixture.receive({}, 'starting');
  assert.equal(fixture.timers.size, 2);
  assert.equal(fixture.element('startup-svc-harness').dataset.state, 'active');
  assert.equal(fixture.element('startup-step-page').dataset.state, 'pending');
  fixture.reducedMotion(true);
  assert.equal(fixture.timers.size, 0);
  fixture.dom.window.close();
});

test('startup presentation and timers never activate on application pages', domTest, () => {
  const fixture = startupDisplayFixture({ appPage: true });
  fixture.receive({}, 'error-services');
  assert.equal(fixture.timers.size, 0);
  assert.equal(fixture.element('startup-actions').hidden, true);
  assert.equal(fixture.dom.window.document.documentElement.dataset.startupStage, 'starting');
  fixture.dom.window.close();
});

// ---- Startup reports, language, boot problems, opening page and close ----

function sentOn(fixture, channel) {
  return fixture.window.sent.filter(([name]) => name === channel).map(([, value]) => value);
}
function reportFor(fixture, index, body) {
  const child = fixture.children[index];
  return JSON.stringify({ version: 1, claim: child.args[5], attempt: child.args[7], ...body });
}

test('a failed start shows which service and port failed, the cause and one fix, never the raw error', async () => {
  let report = '';
  const fixture = await desktopFixture({ systemLanguages: ['zh'], files: { 'startup-report.json': () => report } });
  assert.equal(fixture.children[0].args[6], '--attempt');
  assert.match(fixture.children[0].args[7], /^[0-9a-f]{16}$/);
  report = reportFor(fixture, 0, { reason: 'port_in_use', ok: false, services: [{ service: 'portal', port: 3791, state: 'port_in_use', holder: 'node.exe', holder_kind: 'other' }], codes: [], log: 'Traceback sk-secret C:\\Users\\me' });
  await startServices(fixture, 1);
  assert.equal(stages(fixture).at(-1), 'error-services');
  const [failure] = sentOn(fixture, 'deepsteam:startup-failure');
  assert.equal(failure.title, '有端口被其他程序占用');
  assert.match(failure.cause, /3791/);
  assert.match(failure.fix, /关闭“node\.exe”/);
  assert.doesNotMatch(JSON.stringify(failure), /Traceback|secret|Users|EXIT_1/);
  assert.equal(await fixture.ipc.get('deepsteam:copy-startup-details')(eventFor(fixture)), true);
  assert.match(fixture.clipboardWrites[0], /Reason: port_in_use\n.*Code: EXIT_1\nService: portal port 3791 port_in_use \(held by node\.exe, other\)/s);
  assert.match(fixture.clipboardWrites[0], /Version: 9\.9\.9-fixture/);
  assert.doesNotMatch(fixture.clipboardWrites[0], /Traceback|secret|Users/);
  // Model pages and other windows cannot read the details.
  assert.equal(await fixture.ipc.get('deepsteam:copy-startup-details')({ sender: {} }), false);
});

test('a stale report from another attempt is never shown as this failure', async () => {
  let report = '';
  const fixture = await desktopFixture({ systemLanguages: ['zh'], files: { 'startup-report.json': () => report } });
  report = JSON.stringify({ version: 1, claim: fixture.children[0].args[5], attempt: 'ffffffffffffffff', reason: 'disk_full', services: [] });
  await startServices(fixture, 1);
  const [failure] = sentOn(fixture, 'deepsteam:startup-failure');
  assert.equal(failure.title, '学习服务未能启动');
});

test('startup wording follows the saved app language before the Windows language', async () => {
  const japanese = await desktopFixture({ systemLanguages: ['ja-JP', 'en-US'] });
  const [ja] = sentOn(japanese, 'deepsteam:startup-copy');
  assert.equal(ja.language, 'ja');
  assert.equal(ja.retry, 'もう一度試す');
  await startServices(japanese, 1);
  assert.equal(sentOn(japanese, 'deepsteam:startup-failure')[0].title, '学習サービスを起動できませんでした');
  const saved = await desktopFixture({ systemLanguages: ['ja-JP'], files: { 'interface.json': '{"language":"en","theme":"dark"}' } });
  assert.equal(sentOn(saved, 'deepsteam:startup-copy')[0].language, 'en');
});

test('the tray follows a language changed while the app runs', async () => {
  let saved = '{"language":"en"}';
  const menus = [];
  const fixture = await desktopFixture({ tray: { menus }, files: { 'interface.json': () => saved } });
  const quit = () => menus.at(-1).at(-1).label;
  assert.equal(quit(), 'Quit and stop services');
  const before = menus.length;
  fixture.window.emit('blur');
  assert.equal(menus.length, before);
  saved = '{"language":"zh"}';
  fixture.window.emit('blur');
  assert.equal(quit(), '退出并停止服务');
});

test('startup and failure wording default to English without a supported system language', async () => {
  for (const systemLanguages of [[], ['it-IT', 'th-TH']]) {
    const fixture = await desktopFixture({ systemLanguages });
    const [copy] = sentOn(fixture, 'deepsteam:startup-copy');
    assert.equal(copy.language, 'en');
    assert.equal(copy.retry, 'Try again');
    await startServices(fixture, 1);
    assert.equal(sentOn(fixture, 'deepsteam:startup-failure')[0].title, 'The learning services could not start');
  }
});

test('a Windows display language from the classroom list chooses its own startup wording', async () => {
  for (const [systemLanguages, language] of [[['de-DE'], 'de'], [['zh-Hant-TW'], 'zh-TW'], [['ar-SA'], 'ar'], [['pt-BR'], 'pt']]) {
    const fixture = await desktopFixture({ systemLanguages });
    const [copy] = sentOn(fixture, 'deepsteam:startup-copy');
    assert.equal(copy.language, language);
    assert.equal(copy.dir, language === 'ar' ? 'rtl' : 'ltr');
    await startServices(fixture, 1);
    assert.notEqual(sentOn(fixture, 'deepsteam:startup-failure')[0].title, 'The learning services could not start');
  }
});

test('a missing Python runtime or install folder opens the calm screen instead of throwing', async () => {
  for (const [options, title] of [[{ noPython: true }, '缺少程序文件'], [{ noInstall: true }, '找不到 DeepSteam 的安装文件'], [{ readOnlyState: true }, 'DeepSteam 无法使用数据文件夹']]) {
    const fixture = await desktopFixture({ ...options, systemLanguages: ['zh'] });
    await flush();
    assert.equal(fixture.children.length, 0, 'no service is started');
    assert.equal(stages(fixture).at(-1), 'error-services');
    const [failure] = sentOn(fixture, 'deepsteam:startup-failure');
    assert.equal(failure.title, title);
    if (options.noPython) assert.match(failure.cause, /runtime\/python\/python\.exe/);
    assert.equal(fixture.alerts.length, 0);
    assert.equal(fixture.ipc.get('deepsteam:retry-startup')(eventFor(fixture)), true);
    assert.equal(fixture.relaunches.length, 1, 'retry relaunches so a repaired install is picked up');
  }
});

test('a broken install started at login (--background) shows its calm screen instead of an invisible process', async () => {
  for (const options of [{ noPython: true }, { noInstall: true }, { readOnlyState: true }]) {
    const fixture = await desktopFixture({ ...options, tray: { menus: [] }, argv: ['DeepSteam.exe', '--background'] });
    await flush();
    assert.equal(fixture.children.length, 0, 'no service is started');
    assert.equal(fixture.window.hidden, false, JSON.stringify(options) + ': the window is shown');
    assert.equal(stages(fixture).at(-1), 'error-services');
    // No tray exists on this path: closing never asks to keep it running.
    fixture.window.emit('close', { preventDefault() {} }); await flush();
    assert.equal(fixture.dialogs.length, 0);
  }
  // A healthy login start still stays in the background, in the tray.
  const healthy = await desktopFixture({ tray: { menus: [] }, argv: ['DeepSteam.exe', '--background'] });
  await startServices(healthy);
  assert.equal(healthy.window.hidden, true, 'a healthy login start stays hidden');
});

test('an unexpected main-process exception is recorded with a fixed code and never shown raw', async () => {
  const fixture = await desktopFixture();
  assert.equal(typeof fixture.processHandlers.get('uncaughtException'), 'function');
  assert.equal(typeof fixture.processHandlers.get('unhandledRejection'), 'function');
  fixture.processHandlers.get('uncaughtException')(Object.assign(new Error('C:\\Users\\me\\token=abc'), { code: 'EPERM' }));
  assert.equal(fixture.diagnostics.at(-1).phase, 'main_process');
  assert.equal(fixture.diagnostics.at(-1).code, 'EPERM');
  assert.doesNotMatch(JSON.stringify(fixture.diagnostics), /Users|token/);
  assert.equal(fixture.alerts.length, 0);
});

test('a long first start gets a reassuring note without changing readiness', async () => {
  const fixture = await desktopFixture({ fakeTimers: true });
  const slow = [...fixture.timers.values()].find(timer => timer.milliseconds === 45000);
  assert.ok(slow);
  slow.callback();
  assert.equal(sentOn(fixture, 'deepsteam:startup-slow').length, 1);
  assert.equal(stages(fixture).at(-1), 'starting');
  const quick = await desktopFixture({ fakeTimers: true });
  await startServices(quick);
  assert.equal([...quick.timers.values()].some(timer => timer.milliseconds === 45000), false, 'a normal start clears the note timer');
  assert.equal(sentOn(quick, 'deepsteam:startup-slow').length, 0);
});

function connection(body) {
  return async (url) => {
    assert.equal(url, 'http://127.0.0.1:3791/api/models/connection');
    const text = JSON.stringify(body);
    return { ok: true, headers: { get: () => String(text.length) }, text: async () => text, body: null };
  };
}

test('with a usable model the app reopens the last learning page instead of the connection page', async () => {
  const preferences = JSON.stringify({ version: 1, last_route: '/chat/session-7', last_route_at: Date.now(), model_ready: true });
  const reopen = await desktopFixture({ loopbackFetch: connection({ selection: 'native', available: true }), files: { 'desktop-preferences.json': preferences } });
  await startServices(reopen);
  assert.equal(reopen.window.navigations[0], 'deepsteam://app/chat/session-7');
  const home = await desktopFixture({ loopbackFetch: connection({ selection: 'current', text: { verified: true } }) });
  await startServices(home);
  assert.equal(home.window.navigations[0], 'deepsteam://app/today');
  // The next day opens Today, not yesterday's page.
  const yesterday = JSON.stringify({ version: 1, last_route: '/chat/session-7', last_route_at: Date.now() - 2 * 86400000, model_ready: true });
  const newDay = await desktopFixture({ loopbackFetch: connection({ selection: 'native', available: true }), files: { 'desktop-preferences.json': yesterday } });
  await startServices(newDay);
  assert.equal(newDay.window.navigations[0], 'deepsteam://app/today');
  const firstRun = await desktopFixture({ loopbackFetch: connection({ selection: 'unconfigured', selection_source: 'default' }), files: { 'desktop-preferences.json': preferences } });
  await startServices(firstRun);
  assert.equal(firstRun.window.navigations[0], 'deepsteam://app/connect');
  // Offline or a slow check: the last launch's knowledge decides, no model call is made.
  const offlineKnown = await desktopFixture({ files: { 'desktop-preferences.json': preferences } });
  await startServices(offlineKnown);
  assert.equal(offlineKnown.window.navigations[0], 'deepsteam://app/chat/session-7');
});

test('the last learning page is remembered, but connection and sign-in pages are not', async () => {
  const fixture = await desktopFixture({ loopbackFetch: connection({ selection: 'native', available: true }) });
  await startServices(fixture);
  const contents = fixture.window.webContents;
  contents.emit('did-navigate', {}, 'deepsteam://app/learning/reading/ws_1');
  assert.equal(JSON.parse(fixture.files.get('desktop-preferences.json')).last_route, '/learning/reading/ws_1');
  contents.emit('did-navigate', {}, 'deepsteam://app/connect');
  contents.emit('did-navigate-in-page', {}, 'deepsteam://app/login', true);
  contents.emit('did-navigate', {}, 'https://example.com/chat');
  assert.equal(JSON.parse(fixture.files.get('desktop-preferences.json')).last_route, '/learning/reading/ws_1');
  contents.emit('did-navigate-in-page', {}, 'deepsteam://app/chat/s9', true);
  const saved = JSON.parse(fixture.files.get('desktop-preferences.json'));
  assert.equal(saved.last_route, '/chat/s9');
  assert.ok(Math.abs(saved.last_route_at - Date.now()) < 60000);
  assert.equal(saved.model_ready, true);
});

function closeEvent() { const event = { prevented: false, preventDefault() { event.prevented = true; } }; return event; }

test('the first close asks once, remembers "keep running", and the tray menu can change it', async () => {
  const tray = { menus: [] };
  const fixture = await desktopFixture({ systemLanguages: ['zh'], tray, closeResponse: 0 });
  await startServices(fixture);
  const first = closeEvent();
  fixture.window.emit('close', first); await flush(); await flush();
  assert.equal(first.prevented, true);
  assert.equal(fixture.dialogs.length, 1);
  assert.match(fixture.dialogs[0].message, /关闭窗口后/);
  assert.equal(fixture.dialogs[0].cancelId, 2);
  assert.equal(fixture.window.hidden, true);
  assert.equal(JSON.parse(fixture.files.get('desktop-preferences.json')).close_action, 'tray');
  assert.equal(fixture.quits(), 0);
  const second = closeEvent();
  fixture.window.emit('close', second); await flush();
  assert.equal(second.prevented, true);
  assert.equal(fixture.dialogs.length, 1, 'asked only once');
  const keep = tray.menus.at(-1).find(item => item.type === 'checkbox');
  assert.equal(keep.checked, true);
  keep.click({ checked: false });
  assert.equal(JSON.parse(fixture.files.get('desktop-preferences.json')).close_action, 'quit');
  fixture.window.emit('close', closeEvent()); await flush();
  assert.equal(fixture.quits(), 1, 'after the change a close quits and stops services');
  fixture.app.emit('before-quit', { preventDefault() {} }); await flush();
  assert.equal(fixture.children.at(-1).args[3], 'stop-owned');
});

test('choosing "quit" on the first close stops services, and a failed start simply quits', async () => {
  const tray = { menus: [] };
  const fixture = await desktopFixture({ tray, closeResponse: 1 });
  await startServices(fixture);
  fixture.window.emit('close', closeEvent()); await flush(); await flush();
  assert.equal(JSON.parse(fixture.files.get('desktop-preferences.json')).close_action, 'quit');
  assert.equal(fixture.quits(), 1);
  fixture.app.emit('before-quit', { preventDefault() {} }); await flush();
  assert.equal(fixture.children.at(-1).args[3], 'stop-owned');
  const failed = await desktopFixture({ tray: { menus: [] } });
  await startServices(failed, 1);
  failed.window.emit('close', closeEvent()); await flush();
  assert.equal(failed.dialogs.length, 0);
  assert.equal(failed.quits(), 1);
  const cancelled = await desktopFixture({ tray: { menus: [] }, closeResponse: 2 });
  await startServices(cancelled);
  cancelled.window.emit('close', closeEvent()); await flush(); await flush();
  assert.equal(cancelled.window.hidden, undefined, 'Cancel keeps the window open');
  assert.equal(cancelled.files.has('desktop-preferences.json'), false);
});

test('opening DeepSteam again while the previous window is still stopping reopens it afterwards', async () => {
  const fixture = await desktopFixture({ argv: ['DeepSteam.exe', '--install-root=' + root, '--background'] });
  await startServices(fixture);
  fixture.app.emit('before-quit', { preventDefault() {} }); await flush();
  fixture.app.emit('second-instance', {}, ['DeepSteam.exe']);
  assert.equal(fixture.relaunches.length, 0);
  fixture.children.at(-1).emit('exit', 0); await flush(); await flush();
  assert.equal(fixture.relaunches.length, 1);
  assert.deepEqual(fixture.relaunches[0].args, ['--install-root=' + root]);
  // A quit request for this install never reopens it.
  const quitting = await desktopFixture();
  await startServices(quitting);
  quitting.app.emit('before-quit', { preventDefault() {} }); await flush();
  quitting.app.emit('second-instance', {}, ['DeepSteam.exe', '--background']);
  quitting.children.at(-1).emit('exit', 0); await flush(); await flush();
  assert.equal(quitting.relaunches.length, 0);
});

/** An app window on Settings with changes nobody saved. */
async function unsavedSettings(options = {}) {
  const fixture = await desktopFixture({ tray: { menus: [] }, files: { 'desktop-preferences.json': '{"close_action":"quit"}' }, ...options });
  await startServices(fixture);
  fixture.window.webContents.currentURL = 'deepsteam://app/settings/llm';
  fixture.window.webContents.executeJavaScript = options.answer || (async (code) => { assert.match(code, /beforeunload/); return true; });
  return fixture;
}
const settle = async () => { for (let i = 0; i < 6; i++) await flush(); };

test('closing with unsaved settings asks first, before the window or a service is gone', async () => {
  const stay = await unsavedSettings({ closeResponse: 1 });
  const services = stay.children.length;
  stay.window.emit('close', closeEvent()); await settle();
  assert.equal(stay.dialogs.length, 1);
  assert.equal(stay.quits(), 0);
  assert.notEqual(stay.window.hidden, true);
  assert.equal(stay.children.length, services, 'no service was stopped');
  stay.window.emit('close', closeEvent()); await settle();
  assert.equal(stay.dialogs.length, 2, 'a later close asks again');
  const leave = await unsavedSettings({ closeResponse: 0 });
  leave.window.emit('close', closeEvent()); await settle();
  assert.equal(leave.quits(), 1);
});

test('an agreed quit is never held back by the page', async () => {
  // Electron cancelled the last close, and DeepSteam stayed as a hidden
  // process that no later start could get past.
  const fixture = await unsavedSettings({ closeResponse: 0 });
  fixture.app.emit('before-quit', { preventDefault() {} }); await settle();
  const asked = fixture.dialogs.length;
  let left = false;
  fixture.window.webContents.emit('will-prevent-unload', { preventDefault() { left = true; } });
  assert.equal(left, true);
  assert.equal(fixture.dialogs.length, asked, 'the quit is already under way');
});

test('a reload that would lose unsaved settings is the learner\'s choice', async () => {
  for (const [closeResponse, expected] of [[0, true], [1, false]]) {
    const fixture = await unsavedSettings({ closeResponse });
    let left = false;
    fixture.window.webContents.emit('will-prevent-unload', { preventDefault() { left = true; } });
    assert.equal(left, expected);
    assert.equal(fixture.dialogs.length, 1);
  }
});

test('a page that no longer answers, and an installer that waits, do not keep DeepSteam open', async () => {
  const hanging = await unsavedSettings({ fakeTimers: true, answer: () => new Promise(() => {}) });
  hanging.window.emit('close', closeEvent()); await settle();
  assert.equal(hanging.quits(), 0);
  [...hanging.timers.values()].find(timer => timer.milliseconds === 1500).callback(); await settle();
  assert.equal(hanging.quits(), 1);
  assert.equal(hanging.dialogs.length, 0);
  const installer = await unsavedSettings({ argv: ['DeepSteam.exe', '--install-root=' + root] });
  installer.app.emit('second-instance', {}, ['DeepSteam.exe', '--quit', '--install-root=' + root]); await settle();
  assert.equal(installer.quits(), 1);
  assert.equal(installer.dialogs.length, 0);
});
