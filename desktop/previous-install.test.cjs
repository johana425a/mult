'use strict';

// The desktop's part of the first-launch move from an older installation:
// when each phase runs, what the startup screen says, and that it never throws.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { EventEmitter } = require('node:events');
const move = require('./previous-install.cjs');
const startupCopy = require('./startup-copy.cjs');

function stateWith(journal) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'previous-install-'));
  if (journal !== undefined) {
    fs.mkdirSync(path.join(root, 'data', '.previous-install'), { recursive: true });
    fs.writeFileSync(path.join(root, 'data', '.previous-install', 'journal.json'), typeof journal === 'string' ? journal : JSON.stringify(journal));
  }
  return root;
}

test('every startup language has the same wording keys and no technical words', () => {
  assert.ok(startupCopy.LANGUAGES.length >= 12);
  for (const language of startupCopy.LANGUAGES) {
    assert.ok(move.WORDS[language], language);
    assert.deepEqual(Object.keys(move.WORDS[language]).sort(), Object.keys(move.WORDS.zh).sort(), language);
    for (const [key, text] of Object.entries(move.WORDS[language])) {
      for (const slot of (move.WORDS.en[key].match(/\{\w+\}/g) || [])) assert.ok(text.includes(slot), `${language}:${key} keeps ${slot}`);
    }
    assert.doesNotMatch(JSON.stringify(move.WORDS[language]), /Traceback|Exception|sqlite|journal|undefined|null|\\\\/i);
  }
});

test('the profile phase runs before the window only while the move is unfinished', () => {
  assert.equal(move.journalState({ fs, path, stateRoot: stateWith() }), null);
  assert.equal(move.journalState({ fs, path, stateRoot: stateWith({ state: 'done' }) }), 'done');
  assert.equal(move.journalState({ fs, path, stateRoot: stateWith('{broken') }), 'unreadable');
  for (const state of [null, 'pending', 'copying']) assert.equal(move.profilePhaseNeeded(state), true, state);
  for (const state of ['profile_done', 'done', 'partial', 'none', 'skipped', 'unreadable', 'unavailable']) assert.equal(move.profilePhaseNeeded(state), false, state);
  for (const state of ['pending', 'copying', 'profile_done']) assert.equal(move.dataPhaseNeeded(state), true, state);
  for (const state of [null, 'done', 'partial', 'none', 'skipped', 'unreadable']) assert.equal(move.dataPhaseNeeded(state), false, state);
});

test('the profile phase is a synchronous child without model keys, and never throws', () => {
  const stateRoot = stateWith();
  const calls = [];
  const spawnSync = (file, args, options) => {
    calls.push({ file, args, options });
    return { stdout: '{"event":"progress","done":1,"total":2}\n{"event":"result","state":"profile_done"}\n' };
  };
  const result = move.runProfilePhase({ fs, path, spawnSync, python: 'python.exe', root: '/app', stateRoot,
    env: { PATH: 'x', DEEPSEEK_API_KEY: 'secret', OPENAI_BASE_URL: 'u' } });
  assert.equal(result.state, 'profile_done');
  assert.deepEqual(calls[0].args.slice(0, 2), ['-I', '-B']);
  assert.equal(calls[0].args.at(-1), 'profile');
  assert.equal(calls[0].options.env.DEEPSEEK_API_KEY, undefined);
  assert.equal(calls[0].options.env.OPENAI_BASE_URL, undefined);
  assert.equal(calls[0].options.env.PATH, 'x');
  // Finished: no child at all.
  assert.equal(move.runProfilePhase({ fs, path, spawnSync: () => assert.fail('must not run'), python: 'p', root: '/app', stateRoot: stateWith({ state: 'none' }) }), null);
  assert.equal(move.runProfilePhase({ fs, path, spawnSync: () => { throw new Error('boom'); }, python: 'p', root: '/app', stateRoot }), null);
});

test('the data phase reports progress and its last result', async () => {
  const child = new EventEmitter();
  child.stdout = new EventEmitter();
  child.stdout.setEncoding = () => {};
  let args;
  const seen = [];
  const running = move.runDataPhase({ spawn: (_file, list) => { args = list; return child; }, path, python: 'p', root: '/app',
    withoutProfile: true, onProgress: value => seen.push(value) });
  child.stdout.emit('data', '{"event":"progress","done":5,"to');
  child.stdout.emit('data', 'tal":10}\nnoise\n{"event":"result","state":"done","source_version":"2026.10.19-r11.6-settings","reenter":["learning-settings"]}\n');
  child.emit('exit', 0);
  const result = await running;
  assert.deepEqual(seen, [{ done: 5, total: 10 }]);
  assert.equal(result.state, 'done');
  assert.ok(args.includes('--without-profile'));
  const failed = move.runDataPhase({ spawn: () => { throw new Error('no python'); }, path, python: 'p', root: '/app' });
  assert.equal(await failed, null);
});

test('what the startup screen does after the data phase', () => {
  assert.equal(move.nextStep(null, { relaunched: false }), 'continue');
  assert.equal(move.nextStep({ state: 'pending', reason: 'profile_pending' }, { relaunched: false }), 'relaunch');
  assert.equal(move.nextStep({ state: 'pending', reason: 'profile_pending' }, { relaunched: true }), 'continue_without_profile');
  assert.equal(move.nextStep({ state: 'pending', reason: 'previous_running' }, { relaunched: false }), 'previous_running');
  assert.equal(move.nextStep({ state: 'pending', reason: 'not_enough_space' }, { relaunched: false }), 'no_space');
  assert.equal(move.nextStep({ state: 'profile_done', reason: 'file_in_use' }, { relaunched: false }), 'file_in_use');
  // A move that has begun can be postponed too: the services must not start then.
  for (const state of ['copying', 'profile_done']) {
    assert.equal(move.nextStep({ state, reason: 'profile_pending' }, { relaunched: false }), 'relaunch');
    assert.equal(move.nextStep({ state, reason: 'previous_running' }, { relaunched: true }), 'previous_running');
    assert.equal(move.nextStep({ state, reason: 'not_enough_space' }, { relaunched: false }), 'no_space');
  }
  for (const state of ['partial', 'skipped']) assert.equal(move.nextStep({ state, reason: 'destination_in_use' }, { relaunched: false }), 'continue');
  assert.equal(move.nextStep({ state: 'done' }, { relaunched: false }), 'continue');
  assert.equal(move.nextStep({ state: 'error' }, { relaunched: false }), 'continue');
});

test('the result note names the earlier version and what to enter again', () => {
  const note = move.resultNote({ state: 'done', source_version: '2026.10.19-r11.6-settings', reenter: ['learning-settings'] }, 'zh');
  assert.match(note, /r11\.6-settings/);
  assert.match(note, /旧版原样保留/);
  assert.match(note, /重新填写/);
  assert.match(move.resultNote({ state: 'done', reenter: ['model_connection'] }, 'en'), /connect your model again/);
  assert.match(move.resultNote({ state: 'partial', reenter: [] }, 'ja'), /一部は移せません/);
  assert.equal(move.resultNote({ state: 'none' }, 'zh'), null);
  assert.equal(move.resultNote({ state: 'skipped' }, 'zh'), null);
  assert.doesNotMatch(move.resultNote({ state: 'done', source_version: '<b>x</b>' }, 'en'), /[<>]/);
  assert.equal(move.resultNote({ state: 'done' }, 'xx'), move.resultNote({ state: 'done' }, 'en'));
  assert.match(move.resultNote({ state: 'done', source_version: '2026.10.19-r11.6-settings' }, 'ar'), /r11\.6-settings/);
});

test('records that stayed behind are never called moved', () => {
  for (const broken of [null, { state: 'error' }]) {
    assert.equal(move.brokeOff(broken), true);
    assert.equal(move.resultNote(broken, 'zh'), move.WORDS.zh.notMoved);
  }
  assert.equal(move.brokeOff({ state: 'partial' }), false);
  for (const item of ['learning-records', 'learning-content']) {
    assert.equal(move.resultNote({ state: 'partial', failed: ['uploads', item] }, 'zh'), move.WORDS.zh.notMoved);
  }
  assert.equal(move.resultNote({ state: 'partial', failed: ['uploads'] }, 'zh'), move.WORDS.zh.partial);
});

test('the services starting before the move has finished leave a note', () => {
  const note = root => path.join(root, 'data', '.previous-install', 'services-started');
  for (const state of ['pending', 'copying', 'profile_done']) {
    const stateRoot = stateWith({ state });
    assert.equal(move.noteServicesStart({ fs, path, stateRoot }), true, state);
    assert.ok(fs.existsSync(note(stateRoot)), state);
  }
  for (const state of ['done', 'partial', 'none', 'skipped']) {
    const stateRoot = stateWith({ state });
    assert.equal(move.noteServicesStart({ fs, path, stateRoot }), false, state);
    assert.ok(!fs.existsSync(note(stateRoot)), state);
  }
  // The helper that carries the data over reads the same file.
  const helper = fs.readFileSync(path.join(__dirname, '..', 'scripts', 'previous_install_migration.py'), 'utf8');
  assert.match(helper, /STARTED_NOTE = "services-started"/);
  const full = { ...fs, readFileSync: fs.readFileSync, writeFileSync: () => { throw new Error('ENOSPC'); } };
  assert.equal(move.noteServicesStart({ fs: full, path, stateRoot: stateWith({ state: 'copying' }) }), false);
});

test('progress wording uses readable sizes', () => {
  assert.equal(move.size(512), '1 KB');
  assert.equal(move.size(5 * 1024 ** 2), '5 MB');
  assert.equal(move.size(3.25 * 1024 ** 3), '3.3 GB');
  const copy = move.movingCopy('zh', { done: 1024 ** 3, total: 2 * 1024 ** 3 });
  assert.match(copy.noteStarting, /已搬 1\.0 GB，共 2\.0 GB/);
  assert.equal(move.movingCopy('en', null).starting, move.WORDS.en.moving);
});

test('the desktop calls the profile phase before Chromium opens its profile', () => {
  const main = fs.readFileSync(path.join(__dirname, 'main.cjs'), 'utf8');
  const profile = main.indexOf('previousInstall.runProfilePhase(');
  assert.ok(profile > main.indexOf("app.setPath('sessionData'"));
  assert.ok(profile < main.indexOf('app.whenReady()'));
  const start = main.indexOf('async function carryOverPreviousInstall');
  assert.ok(start > 0);
  const startup = main.slice(main.indexOf('function startStartup()'));
  assert.ok(startup.indexOf('carryOverPreviousInstall()') < startup.indexOf("runLifecycle(rechecking ? 'ensure-owned' : 'start-owned')"));
  for (const list of ['stage.py']) assert.match(fs.readFileSync(path.join(__dirname, list), 'utf8'), /previous-install\.cjs/);
  assert.match(fs.readFileSync(path.join(__dirname, '..', 'installer', 'build_desktop_runtime.py'), 'utf8'), /previous-install\.cjs/);
});
