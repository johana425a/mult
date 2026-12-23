'use strict';

// Startup wording, report validation, desktop preferences and the startup
// page's preload, without Electron, jsdom, services or network.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const copy = require('./startup-copy.cjs');
const { readReport, supportText } = require('./startup-report.cjs');
const { safeRoute, createPreferences, modelUsable, chooseStartRoute } = require('./desktop-preferences.cjs');

const html = fs.readFileSync(path.join(__dirname, 'starting.html'), 'utf8');
const preload = fs.readFileSync(path.join(__dirname, 'preload.cjs'), 'utf8');

test('every language has the same splash, failure and shell keys, and no raw technical words', () => {
  const shape = value => Object.keys(value).sort();
  for (const language of copy.LANGUAGES) {
    assert.deepEqual(shape(copy.SPLASH[language]), shape(copy.SPLASH.zh), language);
    assert.deepEqual(shape(copy.FAILURES[language]), shape(copy.FAILURES.zh), language);
    assert.deepEqual(shape(copy.SHELL[language]), shape(copy.SHELL.zh), language);
    assert.deepEqual(shape(copy.SERVICE_NAMES[language]), shape(copy.SERVICE_NAMES.zh), language);
    const text = JSON.stringify([copy.SPLASH[language], copy.FAILURES[language], copy.SHELL[language]]);
    assert.doesNotMatch(text, /Traceback|Exception|stack|ECONN|EXIT_|undefined|null/);
  }
  // Every data-i18n key on the page has wording in every language.
  const keys = [...html.matchAll(/data-i18n(?:-aria)?="([^"]+)"/g)].map(match => match[1]);
  assert.ok(keys.length >= 15);
  for (const language of copy.LANGUAGES) for (const key of keys) assert.equal(typeof copy.SPLASH[language][key], 'string', `${language}:${key}`);
});

test('language follows the saved app language, then the Windows language, then English', () => {
  assert.equal(copy.detectLanguage({ saved: { language: 'en' }, system: ['ja-JP'] }), 'en');
  assert.equal(copy.detectLanguage({ saved: { language: 'zh' }, system: ['ja-JP'] }), 'zh');
  assert.equal(copy.detectLanguage({ saved: null, system: ['ja-JP', 'en-US'] }), 'ja');
  assert.equal(copy.detectLanguage({ saved: { language: 'it' }, system: ['it-IT', 'zh-Hans-CN'] }), 'zh');
  assert.equal(copy.detectLanguage({ saved: { language: 'fr' }, system: ['zh-Hans-CN'] }), 'fr');
  assert.equal(copy.detectLanguage({ system: ['en-GB'] }), 'en');
  assert.equal(copy.detectLanguage({ system: ['de-DE'] }), 'de');
  assert.equal(copy.detectLanguage({ system: ['it-IT', 'th-TH'] }), 'en');
  assert.equal(copy.detectLanguage({ system: ['zh-Hant-TW'] }), 'zh-TW');
  assert.equal(copy.detectLanguage({ system: ['zh-HK'] }), 'zh-TW');
  assert.equal(copy.detectLanguage({ system: ['zh-Hans-SG'] }), 'zh');
  assert.equal(copy.detectLanguage({ system: ['pt-PT'] }), 'pt');
  assert.equal(copy.detectLanguage({ system: ['es-ES'] }), 'es');
  assert.equal(copy.detectLanguage({ system: ['ar-EG'] }), 'ar');
  assert.equal(copy.detectLanguage(), 'en');
  assert.equal(copy.detectLanguage({ fallback: 'zh' }), 'zh');
  assert.equal(copy.detectLanguage({ fallback: 'unknown' }), 'en');
  assert.equal(copy.splashCopy('unknown'), copy.splashCopy('en'));
  assert.equal(copy.shellCopy('unknown'), copy.shellCopy('en'));
  assert.deepEqual(copy.describeFailure({}, 'unknown'), copy.describeFailure({}, 'en'));
});

test('every language the classroom offers has startup wording, and Arabic reads right to left', () => {
  assert.deepEqual([...copy.LANGUAGES].sort(), ['ar', 'de', 'en', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'vi', 'zh', 'zh-TW'].sort());
  for (const language of copy.LANGUAGES) {
    assert.equal(copy.direction(language), language === 'ar' ? 'rtl' : 'ltr');
    const text = JSON.stringify([copy.SPLASH[language], copy.FAILURES[language], copy.SHELL[language], copy.SERVICE_NAMES[language]]);
    if (!['zh', 'zh-TW', 'ja'].includes(language)) assert.doesNotMatch(text, /[\u4e00-\u9fff]/, language);
    if (language !== 'en') assert.notEqual(copy.SPLASH[language].starting, copy.SPLASH.en.starting, language);
    // Buttons named in a fix are the buttons on the page.
    assert.ok(copy.FAILURES[language].unknown.fix.includes(copy.SPLASH[language].retry), `${language} names the retry button`);
    assert.equal(copy.SPLASH[language].tips.length, copy.SPLASH.en.tips.length, language);
  }
});

test('each failure kind gives a title, a cause and one concrete fix in every language', () => {
  const reports = [
    { reason: 'port_in_use', services: [{ service: 'portal', port: 3791, holder: 'node.exe', holder_kind: 'other' }] },
    { reason: 'port_in_use', services: [{ service: 'portal', port: 3791, holder_kind: 'deepsteam' }] },
    { reason: 'port_in_use', services: [{ service: 'openmaic', port: 3793 }] },
    { reason: 'service_exited', services: [{ service: 'deeptutor_api', port: 8011, state: 'exited' }] },
    { reason: 'timeout', services: [{ service: 'openmaic', port: 3793 }, { service: 'renderer', port: 3794 }] },
    { reason: 'missing_runtime', file: 'runtime/node/node.exe', services: [] },
    ...['service_start_failed', 'permission_denied', 'file_locked', 'disk_full', 'lifecycle_busy', 'unknown', 'page', 'cleanup', 'boot_install', 'boot_storage', 'invented'].map(reason => ({ reason, services: [] })),
  ];
  for (const language of copy.LANGUAGES) for (const report of reports) {
    const result = copy.describeFailure(report, language);
    for (const field of ['title', 'cause', 'fix', 'kept']) assert.ok(result[field] && !/\{\w+\}/.test(result[field]), `${language} ${report.reason} ${field}: ${result[field]}`);
  }
  assert.match(copy.describeFailure(reports[0], 'en').cause, /port 3791 because "node\.exe"/);
  assert.match(copy.describeFailure(reports[1], 'zh').fix, /托盘中退出之前的 DeepSteam/);
  assert.match(copy.describeFailure(reports[4], 'ja').cause, /対話型教室・文書の描画/);
  assert.match(copy.describeFailure(reports[5], 'en').cause, /runtime\/node\/node\.exe.*quarantine/);
  assert.equal(copy.describeFailure(reports[3], 'en').title, 'The learning engine stopped while starting');
});

test('the sentence about a held port keeps its words apart', () => {
  for (const [language, services] of [['zh', '服务门户'], ['zh-TW', null], ['ja', null]]) {
    const { cause } = copy.describeFailure({ reason: 'port_in_use', services: [{ service: 'portal', port: 3791, holder_kind: 'deepsteam' }] }, language);
    assert.match(cause, /DeepSteam /, language);
    assert.doesNotMatch(cause, / {2}/, language);
    if (services) assert.ok(cause.startsWith(services + '需要的端口 3791 '), cause);
  }
});

test('report validation keeps only codes, known services, ports, a file name and a program name', () => {
  const raw = {
    version: 1, claim: '1-2', attempt: 'abc', reason: 'port_in_use', ok: false,
    services: [{ service: 'portal', port: 3791, state: 'port_in_use', holder: 'node.exe', holder_kind: 'other', command: 'node C:\\Users\\me\\secret.js --token=abc' },
      { service: 'evil', port: 1 }, { service: 'openmaic', port: 99999 }, { service: 'harness', port: 3796, holder: '../../x\nInjected' }],
    file: 'runtime/node/node.exe', codes: ['LOG_FILE_LOCKED', 'bad code', 'api_key=1'], elapsed_seconds: 12.345,
    log: 'Traceback: sk-secret', url: 'http://127.0.0.1:3791/?token=x',
  };
  const report = readReport(raw, { claim: '1-2', attempt: 'abc' });
  assert.deepEqual(report, { reason: 'port_in_use', ok: false,
    services: [{ service: 'portal', port: 3791, state: 'port_in_use', holder_kind: 'other', holder: 'node.exe' }, { service: 'harness', port: 3796, state: 'not_ready' }],
    file: 'runtime/node/node.exe', codes: ['LOG_FILE_LOCKED'], elapsed_seconds: 12.3 });
  assert.equal(readReport(raw, { claim: '1-2', attempt: 'other' }), null, 'another attempt is never shown');
  assert.equal(readReport({ ...raw, version: 2 }, {}), null);
  assert.equal(readReport({ ...raw, file: '../../Users/me/key.txt' }, {}).file, undefined);
  assert.equal(readReport({ ...raw, file: 'C:/Users/me/x' }, {}).file, undefined);
  assert.equal(readReport({ ...raw, reason: 'rm -rf' }, {}).reason, 'unknown');
  const text = supportText(report, { stage: 'error-services', phaseCode: 'EXIT_1', version: '1.2.3', platform: 'win32', release: '10.0.26100', at: '2026-12-21T00:00:00Z' });
  assert.match(text, /Reason: port_in_use/);
  assert.match(text, /Service: portal port 3791 port_in_use \(held by node\.exe, other\)/);
  assert.doesNotMatch(text, /secret|token|Users|Traceback|http/);
});

test('remembered routes exclude sign-in, connection, hand-off and credential-like pages', () => {
  assert.equal(safeRoute('deepsteam://app/chat/abc-123'), '/chat/abc-123');
  assert.equal(safeRoute('deepsteam://app/learning/reading/ws_1?tab=notes'), '/learning/reading/ws_1?tab=notes');
  assert.equal(safeRoute('deepsteam://app/chat?session=1&token=abc'), '/chat');
  for (const value of ['deepsteam://app/connect', 'deepsteam://app/login?next=/chat', 'deepsteam://app/register', 'deepsteam://app/session-handoff',
    'deepsteam://app/handoff', 'deepsteam://app/admin/users', 'deepsteam://app/__deepsteam_migration__', 'deepsteam://app/oauth/callback',
    'https://example.com/chat', 'deepsteam://portal/chat', 'deepsteam://app/../etc', 'file:///C:/x', 42, null]) {
    assert.equal(safeRoute(value), null, String(value));
  }
});

test('the start page opens the last learning page only with a usable model', () => {
  assert.equal(modelUsable({ selection: 'native', available: true }), true);
  assert.equal(modelUsable({ selection: 'native', available: false }), false);
  assert.equal(modelUsable({ selection: 'current', text: { verified: true } }), true);
  assert.equal(modelUsable({ selection: 'current', text: { verified: false } }), false);
  assert.equal(modelUsable({ selection: 'custom' }), true);
  assert.equal(modelUsable({ selection: 'unconfigured', selection_source: 'override' }), true, 'a local model chosen on purpose');
  assert.equal(modelUsable({ selection: 'unconfigured', selection_source: 'default' }), false);
  assert.equal(modelUsable(null), null);
  assert.equal(modelUsable({ selection: 'something-new' }), null);
  const morning = new Date(2026, 11, 22, 9, 0).getTime();
  const evening = new Date(2026, 11, 22, 21, 30).getTime();
  const nextDay = new Date(2026, 11, 23, 8, 0).getTime();
  const saved = { last_route: '/chat/s1', last_route_at: morning, model_ready: true };
  assert.equal(chooseStartRoute({ usable: true, preferences: saved, now: evening }), '/chat/s1', 'same day reopens the last page');
  assert.equal(chooseStartRoute({ usable: true, preferences: saved, now: nextDay }), '/today', 'a new day opens Today');
  assert.equal(chooseStartRoute({ usable: true, preferences: { last_route: '/chat/s1', model_ready: true }, now: evening }), '/today', 'an undated page from an older version opens Today');
  assert.equal(chooseStartRoute({ usable: true, preferences: {}, now: evening }), '/today');
  assert.equal(chooseStartRoute({ usable: false, preferences: saved, now: evening }), '/connect');
  assert.equal(chooseStartRoute({ usable: null, preferences: saved, now: evening }), '/chat/s1', 'offline or slow check keeps the known state');
  assert.equal(chooseStartRoute({ usable: null, preferences: {} }), '/connect', 'first run');
});

test('preferences survive damage and write atomically', () => {
  const store = new Map();
  const fakeFs = {
    readFileSync: file => { if (!store.has(file)) throw new Error('missing'); return store.get(file); },
    writeFileSync: (file, value) => store.set(file, value), renameSync: (from, to) => { store.set(to, store.get(from)); store.delete(from); },
    mkdirSync() {}, unlinkSync: file => store.delete(file),
  };
  const preferences = createPreferences({ fs: fakeFs, folder: '/state/profile' });
  assert.deepEqual(preferences.read(), { close_action: null, last_route: null, last_route_at: null, model_ready: false });
  assert.equal(preferences.write({ close_action: 'tray', last_route: 'deepsteam://app/chat/a', last_route_at: 1766390400000, model_ready: true }), true);
  assert.deepEqual(JSON.parse(store.get(preferences.file)), { version: 1, close_action: 'tray', last_route: '/chat/a', last_route_at: 1766390400000, model_ready: true });
  assert.equal([...store.keys()].some(key => key.endsWith('.tmp')), false);
  store.set(preferences.file, '{"close_action":"explode","last_route":"https://evil.test","last_route_at":"soon","model_ready":"yes"}');
  const fresh = createPreferences({ fs: fakeFs, folder: '/state/profile' });
  assert.deepEqual(fresh.read(), { close_action: null, last_route: null, last_route_at: null, model_ready: false });
  store.set(preferences.file, 'not json');
  assert.deepEqual(createPreferences({ fs: fakeFs, folder: '/state/profile' }).read().close_action, null);
  const failing = createPreferences({ fs: { ...fakeFs, renameSync() { throw new Error('locked'); } }, folder: '/state/profile' });
  assert.equal(failing.write({ close_action: 'quit' }), false);
  assert.equal(failing.read().close_action, 'quit', 'the choice still holds for this launch');
});

// A minimal document built from starting.html: enough for the preload.
function fakeStartupPage({ appPage = false, early } = {}) {
  const elements = new Map();
  const all = [];
  const listeners = new Map();
  function element(id, attributes = {}) {
    const attrs = new Map(Object.entries(attributes));
    const item = { id, textContent: '', hidden: 'hidden' in attributes, disabled: 'disabled' in attributes, dataset: {}, children: [],
      listeners: new Map(),
      setAttribute(name, value) { attrs.set(name, String(value)); }, removeAttribute(name) { attrs.delete(name); },
      getAttribute(name) { return attrs.get(name) ?? null; }, hasAttribute(name) { return attrs.has(name); },
      addEventListener(type, handler) { item.listeners.set(type, handler); },
      querySelector(selector) { return selector === '.svc-detail' ? item.children.find(child => child.className === 'svc-detail') || null : null; } };
    for (const [name, value] of attrs) if (name.startsWith('data-')) item.dataset[name.slice(5).replace(/-(\w)/g, (_m, c) => c.toUpperCase())] = value;
    all.push(item);
    if (id) elements.set(id, item);
    return item;
  }
  const attributesOf = text => Object.fromEntries([...text.matchAll(/([\w-]+)(?:="([^"]*)")?/g)].map(match => [match[1], match[2] ?? '']));
  for (const match of html.matchAll(/<(p|span|section|div|ol|li|button|main)\b([^>]*)>([^<]*)/g)) {
    const attributes = attributesOf(match[2]);
    if (!attributes.id && !attributes['data-i18n'] && !attributes['data-i18n-aria'] && attributes.class !== 'svc-detail') continue;
    const item = element(attributes.id, attributes);
    item.className = attributes.class;
    item.textContent = match[3];
    if (attributes.class === 'svc-detail') { const row = [...all].reverse().find(entry => entry.className?.startsWith('svc') && entry.id); row?.children.push(item); }
  }
  const handlers = new Map();
  const invoked = [];
  const intervals = new Map();
  let sequence = 0;
  const document = {
    hidden: false, documentElement: { dataset: appPage ? {} : { deepsteamStartup: 'true' }, lang: 'zh-CN', classList: { add() {} } },
    getElementById: id => elements.get(id) || null,
    querySelectorAll: selector => selector === '[data-i18n]' ? all.filter(item => item.dataset.i18n) : selector === '[data-i18n-aria]' ? all.filter(item => item.dataset.i18nAria) : [],
    addEventListener() {},
  };
  const window = {
    location: { protocol: appPage ? 'deepsteam:' : 'file:' },
    addEventListener: (type, handler) => listeners.set(type, handler),
    setInterval: (callback, delay) => { intervals.set(++sequence, { callback, delay }); return sequence; },
    clearInterval: id => intervals.delete(id), setTimeout: () => 0, matchMedia: () => ({ matches: false, addEventListener() {} }),
  };
  vm.runInNewContext(preload, { window, document, require: () => ({
    contextBridge: { exposeInMainWorld() {} },
    ipcRenderer: { ...(early === undefined ? {} : { sendSync: channel => (channel === 'deepsteam:startup-copy-now' ? early : null) }), on: (channel, handler) => handlers.set(channel, handler), invoke: async (channel) => { invoked.push(channel); return channel === 'deepsteam:copy-startup-details'; } },
  }) });
  listeners.get('DOMContentLoaded')();
  return { element: id => elements.get(id), all, document, invoked, send: (channel, value) => handlers.get(channel)({}, value) };
}

test('the startup page shows a specific, calm explanation with retry and copy details', async () => {
  const page = fakeStartupPage();
  page.send('deepsteam:startup-copy', { language: 'zh', ...copy.splashCopy('zh') });
  assert.equal(page.document.documentElement.lang, 'zh');
  assert.equal(page.element('startup-copy').hidden, true);
  page.send('deepsteam:startup-status', 'error-services');
  page.send('deepsteam:startup-failure', copy.describeFailure({ reason: 'port_in_use', services: [{ service: 'portal', port: 3791, holder: 'node.exe', holder_kind: 'other' }] }, 'zh'));
  assert.equal(page.element('startup-status').textContent, '有端口被其他程序占用');
  assert.match(page.element('startup-note').textContent, /3791.*“node\.exe”.*已保留/);
  assert.match(page.element('startup-fix').textContent, /关闭“node\.exe”/);
  assert.equal(page.element('startup-fix').hidden, false);
  assert.equal(page.element('startup-actions').hidden, false);
  assert.equal(page.element('startup-retry').disabled, false);
  assert.equal(page.element('startup-copy').hidden, false);
  await page.element('startup-copy').listeners.get('click')();
  assert.deepEqual(page.invoked, ['deepsteam:copy-startup-details']);
  assert.equal(page.element('startup-copy').textContent, '已复制');
  // A new attempt clears the old explanation.
  page.send('deepsteam:startup-status', 'starting');
  assert.equal(page.element('startup-fix').hidden, true);
  assert.equal(page.element('startup-actions').hidden, true);
  assert.equal(page.element('startup-status').textContent, '正在准备学习服务……');
  // Unexpected values are ignored, not rendered.
  page.send('deepsteam:startup-failure', { title: 42 });
  page.send('deepsteam:startup-status', 'error-page');
  assert.equal(page.element('startup-status').textContent, '本机服务已启动，学习页面未能打开。');
});

test('the startup page switches its wording to Japanese or English, including the slow-start note', () => {
  const page = fakeStartupPage();
  page.send('deepsteam:startup-copy', { language: 'ja', ...copy.splashCopy('ja') });
  assert.equal(page.document.documentElement.lang, 'ja');
  assert.equal(page.element('startup-status').textContent, copy.SPLASH.ja.starting);
  assert.equal(page.element('startup-retry').textContent, 'もう一度試す');
  assert.equal(page.element('startup-tip').textContent, copy.SPLASH.ja.tips[0]);
  assert.equal(page.all.find(item => item.dataset.i18n === 'svc_portal').textContent, 'サービス窓口');
  assert.equal(page.element('startup-progress').getAttribute('aria-label'), copy.SPLASH.ja.progressLabel);
  page.send('deepsteam:startup-slow');
  assert.equal(page.element('startup-note').textContent, copy.SPLASH.ja.slow);
  page.send('deepsteam:startup-status', 'opening');
  assert.equal(page.element('startup-note').textContent, copy.SPLASH.ja.noteStarting);
  const english = fakeStartupPage();
  english.send('deepsteam:startup-copy', { language: 'en', ...copy.splashCopy('en'), script: () => {} });
  english.send('deepsteam:startup-status', 'error-services');
  english.send('deepsteam:startup-failure', copy.describeFailure({ reason: 'timeout', services: [{ service: 'openmaic', port: 3793 }] }, 'en'));
  assert.equal(english.element('startup-status').textContent, 'Starting took longer than expected');
  assert.equal(english.element('startup-phase-label').textContent, 'Needs a retry');
});

test('application pages never receive startup wording or failure text', () => {
  const page = fakeStartupPage({ appPage: true });
  page.send('deepsteam:startup-copy', { language: 'en', ...copy.splashCopy('en') });
  page.send('deepsteam:startup-failure', { title: 'x', cause: 'y', fix: 'z' });
  assert.equal(page.document.documentElement.lang, 'zh-CN');
  assert.equal(page.element('startup-fix').hidden, true);
});

test('the startup page takes the learner\'s wording before its first paint and falls back to English', () => {
  assert.match(html, /<html lang="en" dir="ltr"/);
  assert.doesNotMatch(html.replace(/<svg[\s\S]*?<\/svg>/g, ''), /[\u4e00-\u9fff]/);
  const early = fakeStartupPage({ early: { language: 'ar', dir: 'rtl', ...copy.splashCopy('ar') } });
  assert.equal(early.document.documentElement.lang, 'ar');
  assert.equal(early.document.documentElement.dir, 'rtl');
  assert.equal(early.element('startup-status').textContent, copy.SPLASH.ar.starting);
  assert.equal(early.element('startup-retry').textContent, copy.SPLASH.ar.retry);
  const none = fakeStartupPage({ early: null });
  assert.equal(none.element('startup-status').textContent, copy.SPLASH.en.starting);
  const app = fakeStartupPage({ appPage: true, early: { language: 'ar', dir: 'rtl', ...copy.splashCopy('ar') } });
  assert.equal(app.document.documentElement.lang, 'zh-CN');
});

test('every local module the main process loads is packaged, so a fresh install cannot fail to boot', () => {
  const root = path.resolve(__dirname, '..');
  const packaged = name => [path.join(root, 'desktop', 'stage.py'), path.join(root, 'installer', 'build_desktop_runtime.py')]
    .every(file => new RegExp(`["']${name.replace('.', '\\.')}["']`).test(fs.readFileSync(file, 'utf8')));
  const seen = new Set();
  const visit = file => {
    for (const match of fs.readFileSync(path.join(__dirname, file), 'utf8').matchAll(/require\('\.\/([\w.-]+)'\)/g)) {
      if (seen.has(match[1])) continue;
      seen.add(match[1]);
      visit(match[1]);
    }
  };
  visit('main.cjs');
  assert.ok(seen.has('startup-copy.cjs') && seen.has('desktop-preferences.cjs'));
  // video-quality-acceptance.cjs is a developer check behind --verify-video-quality only.
  seen.delete('video-quality-acceptance.cjs');
  for (const name of [...seen, 'preload.cjs', 'starting.html']) assert.ok(packaged(name), `${name} is missing from the packaged app file lists`);
});
