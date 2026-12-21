'use strict';

// Electron and API fixtures only. No desktop UI, remote requests or user data.
const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const vm = require('node:vm');
const { createBilibiliBridge } = require('./bilibili.cjs');
const { createDomesticMediaBridge, inspectPage } = require('./domestic-media.cjs');

const tick = () => new Promise(resolve => setImmediate(resolve));
const loginURL = 'https://passport.bilibili.com/login';
const material = { materialId: 'a'.repeat(16), workspaceId: 'ws_' + 'b'.repeat(32) };
const inSession = { code: 0, data: { isLogin: true, uname: 'Fixture', face: 'https://example.invalid/x' } };
const outSession = { code: -101, data: { isLogin: false } };
const track = { lan: 'ai-zh', subtitle_url: '//fixture.hdslb.com/captions' };
const cues = [{ from: 0.2, to: 2.5, content: 'Test' }];

function fixture(t) {
  const windows = [], diagnostics = [], posts = [], calls = [], changes = [];
  const event = {};
  const owner = Object.assign(new EventEmitter(), { webContents: new EventEmitter() });
  const cookies = Object.assign(new EventEmitter(), {
    get: async () => [], remove: async () => {}, flushStore: async () => {},
  });
  const session = {
    cookies, nav: outSession,
    player: { code: 0, data: { subtitle: { subtitles: [{ lan: 'zh', subtitle_url: '' }, track] } } },
    async fetch(url, options) {
      calls.push({ url, options });
      if (url.endsWith('/nav')) return Response.json(await this.nav);
      if (url.includes('/player/')) return Response.json(await this.player);
      if (url === 'https://fixture.hdslb.com/captions') return Response.json({ body: cues });
      throw Error('Unexpected destination');
    },
  };
  class BrowserWindow extends EventEmitter {
    constructor(options) {
      super();
      this.options = options;
      this.urls = [];
      this.webContents = Object.assign(new EventEmitter(), {
        setWindowOpenHandler: fn => { this.popup = fn; }, getURL: () => this.urls.at(-1),
        stop() {}, executeJavaScript: async () => {},
      });
      windows.push(this);
    }
    isDestroyed() { return !!this.destroyed; }
    isMinimized() { return true; }
    restore() { this.restored = true; }
    show() {}
    focus() { this.focused = true; }
    destroy() { this.destroyed = true; this.emit('closed'); }
    async loadURL(url) { this.urls.push(url); }
  }
  const bridge = createBilibiliBridge({
    BrowserWindow, getWindow: () => owner, getSession: () => session, authorize: e => e === event && !event.revoked,
    diagnostic: (...args) => diagnostics.push(args),
    onAccountChange: () => changes.push('player'),
    serviceRequest: async (path, options) => {
      if (options.method !== 'POST') return { proof: 'synthetic', bvid: 'BVabcdefghij', cid: 123 };
      posts.push({ path, options });
      return { segments: options.body.cues.length, language: options.body.language };
    },
  });
  const unsubscribe = bridge.observeSessionChanges(() => changes.push('session'));
  t.after(() => {
    unsubscribe();
    for (const win of windows) if (!win.isDestroyed()) win.destroy();
  });
  const changed = () => cookies.emit('changed', {}, { name: 'SESSDATA', domain: '.bilibili.com' });
  return { bridge, event, owner, session, windows, diagnostics, posts, calls, changes, changed };
}

test('login is single-instance and handles blocked redirects, retry and manual close', async t => {
  const { bridge, event, owner, windows, session } = fixture(t);
  assert.equal((await bridge.openLogin({})).status, 'denied');
  await bridge.openLogin(event);
  await bridge.openLogin(event);
  assert.equal(windows.length, 1);
  const [win] = windows;
  assert.ok(win.focused && win.restored);
  assert.equal(win.options.webPreferences.session, session);
  assert.equal(win.options.webPreferences.sandbox, true);
  assert.deepEqual(win.urls, [loginURL]);
  let blocked = false;
  win.webContents.emit('will-redirect', { preventDefault: () => { blocked = true; } }, 'https://outside.invalid/', false, true);
  assert.ok(blocked);
  win.webContents.emit('did-fail-load', {}, -102, 'error', loginURL, true);
  assert.match(win.urls.at(-1), /^data:text\/html/);
  win.webContents.emit('will-navigate', { preventDefault: assert.fail }, loginURL);
  win.webContents.emit('did-fail-load', {}, -102, 'error', loginURL, true);
  assert.equal(win.urls.length, 3);
  assert.equal((await bridge.sessionStatus(event)).loginOpen, true);
  win.destroy();
  assert.deepEqual(await bridge.sessionStatus(event), { status: 'signed_out', loginOpen: false });
  assert.equal(owner.listenerCount('hide'), 0);
  assert.equal(owner.webContents.listenerCount('did-start-navigation'), 0);
});

test('concurrent checks share a request and cookie changes discard stale results', async t => {
  const { bridge, event, session, calls, changed } = fixture(t);
  const old = Promise.withResolvers();
  session.nav = old.promise;
  const results = Promise.all([bridge.sessionStatus(event), bridge.sessionStatus(event)]);
  await tick();
  assert.equal(calls.length, 1);
  changed();
  assert.ok(calls[0].options.signal.aborted);
  session.nav = inSession;
  old.resolve(outSession);
  for (const value of await results) {
    assert.equal(value.status, 'signed_in');
    assert.deepEqual(value.profile, { displayName: 'Fixture', avatarUrl: '' });
  }
  assert.equal((await bridge.sessionStatus(event)).status, 'signed_in');
  assert.equal(calls.length, 2);
  changed();
  session.nav = { code: -500, data: { isLogin: false } };
  assert.equal((await bridge.sessionStatus(event)).status, 'request_failed');
});

test('login confirmation survives a persistence error without logging account data', async t => {
  const { bridge, event, session, windows, changes, diagnostics } = fixture(t);
  session.nav = inSession;
  session.cookies.flushStore = async () => { throw Error('sensitive'); };
  await bridge.openLogin(event);
  windows[0].webContents.emit('did-finish-load');
  await tick();
  assert.ok(windows[0].destroyed);
  assert.deepEqual(changes, ['session', 'player']);
  assert.ok(diagnostics.some(([label]) => label === 'login_persistence_failed'));
  assert.doesNotMatch(JSON.stringify(diagnostics), /Fixture|sensitive/);
});

test('sign-out wins over pending verification and blocks reopening or importing', async t => {
  const { bridge, event, session, windows, changes, diagnostics } = fixture(t);
  const pending = Promise.withResolvers();
  session.nav = inSession;
  session.cookies.flushStore = () => pending.promise;
  await bridge.openLogin(event);
  windows[0].webContents.emit('did-finish-load');
  await tick();
  const result = bridge.signOut(event);
  assert.ok(windows[0].destroyed);
  assert.equal((await bridge.openLogin(event)).status, 'busy');
  assert.equal((await bridge.importSubtitles(event, material)).status, 'busy');
  assert.equal((await bridge.sessionStatus(event)).status, 'signing_out');
  pending.resolve();
  assert.equal((await result).status, 'signed_out');
  assert.deepEqual(changes, ['player', 'session']);
  assert.ok(!diagnostics.some(([label]) => label === 'login_verified'));
});

test('duplicate imports are scoped to one material and cannot commit after session invalidation', async t => {
  const { bridge, event, session, calls, changed, posts } = fixture(t);
  const pending = Promise.withResolvers();
  const valid = session.player;
  session.player = pending.promise;
  const first = bridge.importSubtitles(event, material);
  await tick();
  assert.equal((await bridge.importSubtitles(event, material)).status, 'busy');
  session.player = valid;
  const second = await bridge.importSubtitles(event, { ...material, materialId: '1'.repeat(16) });
  assert.equal(second.status, 'ready');
  assert.equal(posts.length, 1);
  assert.deepEqual(posts[0].options.body, { proof: 'synthetic', language: 'ai-zh', cues });
  assert.equal(calls.at(-1).options.credentials, 'omit');
  changed();
  pending.resolve(valid);
  assert.equal((await first).status, 'session_mismatch');
  assert.equal(posts.length, 1);
  assert.equal((await bridge.importSubtitles(event, material)).status, 'ready');
  assert.equal(posts.length, 2);
});

test('missing tracks, login requirements and inconsistent account APIs are distinct', async t => {
  const { bridge, event, session, changed } = fixture(t);
  const run = async () => (await bridge.importSubtitles(event, material)).status;
  session.player = { code: 0, data: {} };
  assert.equal(await run(), 'no_track');
  session.player = { code: -101 };
  assert.equal(await run(), 'login_required');
  session.player = { code: 0, data: { need_login_subtitle: true, subtitle: { subtitles: [{ subtitle_url: '' }] } } };
  session.nav = inSession;
  changed();
  assert.equal(await run(), 'session_mismatch');
  session.nav = { code: -500 };
  changed();
  assert.equal(await run(), 'request_failed');
});

test('Bilibili recommendations behind the player cannot report an in-stream ad', () => {
  const badge = {
    textContent: '广告', children: [],
    getBoundingClientRect: () => ({ left: 1031, top: 284, right:1063, bottom:303, width: 32, height: 19 }),
  };
  const player = { contains: node => node === badge && inPlayer };
  let inPlayer = false, front;
  const media = {
    duration: 656, currentTime: 83, readyState: 4, paused: false, play() {},
    closest: selector => selector === '#bilibili-player' ? player : null,
    getBoundingClientRect: () => ({ left: 0, top: 0, right: 1320, bottom: 900, width: 1320, height: 900 }),
  };
  front = media;
  const document = {
    title: 'Synthetic test', elementFromPoint: () => front,
    querySelectorAll: selector => selector==='video,bwp-video' ? [media] : [badge],
  };
  const status = () => vm.runInNewContext('('+inspectPage.toString()+')(false)', {
    document, getComputedStyle: () => ({ visibility:'visible', display:'block' })
  }).status;
  assert.equal(status(), 'ready');
  front = badge;
  assert.equal(status(), 'advertisement');
  front = media;
  inPlayer = true;
  assert.equal(status(), 'advertisement');
});

test('native login links use the verified bridge and refresh only the player, preserving position, rate and pause', async t => {
  const owner = Object.assign(new EventEmitter(), {
    webContents: Object.assign(new EventEmitter(), { getZoomFactor: () => 1 }),
    isDestroyed: () => false, getContentSize: () => [1200, 800],
    contentView: { addChildView() {}, removeChildView() {} },
  });
  const event = {};
  const urls = [], logins = [];
  const media = {
    currentTime: 32.75, duration: 100, playbackRate: 1.5, paused: true, readyState: 2,
    play() { this.paused = false; return Promise.resolve(); }, pause() { this.paused = true; },
    getBoundingClientRect: () => ({ width: 500, height: 400 }),
  };
  const document = { title: 'Fixture', querySelectorAll: s => s === 'video,bwp-video' ? [media] : [] };
  const contents = Object.assign(new EventEmitter(), {
    setWindowOpenHandler(fn) { this.popup = fn; }, isDestroyed: () => false, setZoomFactor() {}, close() {},
    getURL: () => urls.at(-1), loadURL: async url => { urls.push(url); },
    executeJavaScript: async script => vm.runInNewContext(script, { document }),
  });
  class WebContentsView {
    constructor() { this.webContents = contents; }
    setBounds() {}
    setVisible() {}
  }
  const bridge = createDomesticMediaBridge({ WebContentsView, getWindow: () => owner, authorize: e => e === event,
    getBilibiliSession: () => ({}), openBilibiliLogin: e => logins.push(e) });
  t.after(bridge.close);
  const run = action => bridge.handle(event, { action, url: 'https://www.bilibili.com/video/BVabcdefghij/?p=2',
    instance: 'fixture_1', bounds: { x: 1, y: 1, width: 500, height: 400, visible: true } });
  await run('mount');
  assert.equal((await run('state')).status, 'ready');
  assert.equal(contents.popup({ url: loginURL + '?next=example' }).action, 'deny');
  contents.popup({ url: 'https://passport.bilibili.com.other.invalid/login' });
  await tick();
  assert.deepEqual(logins, [event]);
  bridge.refreshBilibili();
  await tick();
  assert.equal(urls.length, 2);
  assert.match(urls[1], /p=2&t=32$/);
  Object.assign(media, { currentTime: 0, playbackRate: 1, paused: false });
  assert.deepEqual(await run('state'), { status: 'ready', title: 'Fixture', time: 32.75, rate: 1.5, paused: true, duration: 100, ended: false });
  const stale = run('play');
  bridge.refreshBilibili();
  assert.equal((await stale).status, 'closed');
  assert.ok(media.paused);
  await run('unmount');
  bridge.refreshBilibili();
  assert.equal(urls.length, 3);
});
