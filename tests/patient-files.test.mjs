/** A virus scanner, a search index or a backup has a new file open for a moment (ADR 0034).
 *
 * Windows refuses to move, replace or delete it during that time. Our Node programs try again
 * and do not wait where that cannot help. The first part runs everywhere, with calls that refuse
 * as often as a test says; the second part runs on Windows, with files that are really open. */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { closeSync, constants, existsSync, mkdtempSync, openSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const root = resolve(fileURLToPath(import.meta.url), '../..');
const patient = join(root, 'scripts', 'patient_files.cjs');
const { waitForOtherPrograms, waitInWindowsCalls } = require(patient);

const refusal = (code, path) => Object.assign(new Error(`${code}: resource busy or locked, '${path}'`), { code, path });

/** Node's file calls, each of which refuses with the codes of `refusals` before it does its work. */
function files(refusals) {
  const asked = [];
  const answer = (name, path) => {
    asked.push(name);
    if (refusals.length) throw refusal(refusals.shift(), path);
    return name + ' done';
  };
  const fs = { promises: {} };
  for (const name of ['rename', 'unlink', 'rm', 'rmdir']) {
    fs.promises[name] = async path => answer(name, path);
    fs[name + 'Sync'] = path => answer(name, path);
    fs[name] = (path, ...rest) => {
      const done = rest.pop();
      let result, error = null;
      try { result = answer(name, path); } catch (cause) { error = cause; }
      queueMicrotask(() => done(error, result));
    };
  }
  waitForOtherPrograms(fs);
  return { fs, asked };
}

const ways = {
  promised: (fs, name, ...where) => fs.promises[name](...where),
  'called back': (fs, name, ...where) => new Promise((done, fail) => fs[name](...where, (error, value) => error ? fail(error) : done(value))),
  blocking: async (fs, name, ...where) => fs[name + 'Sync'](...where),
};
let folders = 0;
/** Files of a folder that no other test has given up. */
const place = () => join('/lessons', String(++folders), 'new.tmp');

for (const [way, call] of Object.entries(ways)) {
  test(`a file that is open for a moment is moved and deleted (${way})`, async () => {
    for (const name of ['rename', 'unlink', 'rm', 'rmdir']) {
      const { fs, asked } = files(['EBUSY', 'EBUSY']);
      assert.equal(await call(fs, name, place(), '/lessons/new'), name + ' done');
      assert.equal(asked.length, 3);
    }
  });

  test(`a folder with an open file is moved when the file is free (${way})`, async () => {
    const { fs, asked } = files(['EPERM', 'EACCES']);
    assert.equal(await call(fs, 'rename', place(), '/lessons/new'), 'rename done');
    assert.equal(asked.length, 3);
  });

  test(`nothing is waited for where that cannot help (${way})`, async () => {
    for (const [name, code] of [['rename', 'ENOENT'], ['rename', 'EXDEV'], ['unlink', 'EPERM'], ['unlink', 'ENOENT'], ['rmdir', 'ENOTEMPTY']]) {
      const { fs, asked } = files([code]);
      await assert.rejects(call(fs, name, place(), '/lessons/new'), { code });
      assert.equal(asked.length, 1, name + ' ' + code);
    }
  });

  test(`a file that stays open is refused once, and its folder is not waited for soon after (${way})`, async () => {
    const { fs, asked } = files(Array(20).fill('EBUSY'));
    const held = place();
    await assert.rejects(call(fs, 'unlink', held), { code: 'EBUSY', path: held });
    assert.equal(asked.length, 6);
    await assert.rejects(call(fs, 'unlink', held + '2'), { code: 'EBUSY' });
    assert.equal(asked.length, 7);
    await assert.rejects(call(fs, 'unlink', place()), { code: 'EBUSY' });
    assert.equal(asked.length, 13);
  });
}

test('a wrong use of a call is told as before', () => {
  const fs = { ...require('node:fs'), promises: { ...require('node:fs').promises } };
  waitForOtherPrograms(fs);
  assert.throws(() => fs.rename('/a', '/b'), { code: 'ERR_INVALID_ARG_TYPE' });
  assert.throws(() => fs.unlink(), { code: 'ERR_INVALID_ARG_TYPE' });
});

/** The library through which the packages call Windows: a refused call answers 0 and keeps the reason. */
function windows(reasons) {
  let last = 0;
  const asked = [], given = {};
  const library = Object.freeze({
    func: (...definition) => {
      const name = /(\w+)\s*\(/.exec(definition[0])?.[1] ?? definition[1];
      const call = name === 'GetLastError' ? () => last : (...where) => {
        asked.push([name, ...where]);
        last = reasons.shift() ?? 0;
        return last === 0 ? 1 : 0;
      };
      return given[name] = Object.assign(call, { info: { name } });
    },
    symbol: name => 'symbol ' + name, unload: () => 'unloaded',
  });
  const koffi = { load: name => name === null || /^kernel/i.test(name) ? library : Object.freeze({ of: name }) };
  waitInWindowsCalls(koffi);
  return { koffi, asked, given, library };
}

test("Windows' own calls are tried again, and the reason of the last refusal is kept", () => {
  const { koffi, asked } = windows([32, 5]);
  const kernel = koffi.load('kernel32.dll');
  const move = kernel.func('__stdcall', 'MoveFileExW', 'int', ['str16', 'str16', 'uint']);
  assert.equal(move(place(), 'C:\\sessions\\one', 8), 1);
  assert.equal(asked.length, 3);
  assert.deepEqual(asked[0].slice(2), ['C:\\sessions\\one', 8]);
  assert.equal(move.info.name, 'MoveFileExW');

  const refused = windows([183]);
  const other = refused.koffi.load('KERNEL32.DLL');
  const again = other.func('__stdcall', 'MoveFileExW', 'int', ['str16', 'str16', 'uint']);
  const reason = other.func('uint32_t __stdcall GetLastError()');
  assert.equal(again(place(), 'C:\\sessions\\one', 8), 0);
  assert.equal(reason(), 183);
  assert.equal(refused.asked.length, 1);
});

test('a replaced file is only waited for while both files are still there', () => {
  for (const [reason, waited] of [[32, true], [1175, true], [1176, false], [1177, false], [5, false]]) {
    const { koffi, asked } = windows([reason]);
    const replace = koffi.load('kernel32.dll').func('int __stdcall ReplaceFileW(const char16_t *replaced, const char16_t *replacement)');
    assert.equal(replace(place(), 'new'), waited ? 1 : 0, String(reason));
    assert.equal(asked.length, waited ? 2 : 1, String(reason));
  }
});

test('everything else of the library is as it was', () => {
  const { koffi, given, library } = windows([]);
  const kernel = koffi.load('kernel32.dll');
  assert.equal(kernel.func('__stdcall', 'CloseHandle', 'int', ['intptr']), given.CloseHandle);
  assert.equal(kernel.symbol('x'), 'symbol x');
  assert.equal(kernel.unload(), 'unloaded');
  assert.equal(koffi.load(null), library);
  assert.deepEqual(koffi.load('advapi32.dll'), { of: 'advapi32.dll' });
  // koffi itself adds its older names to a library that it has loaded.
  kernel.stdcall = () => 'older name';
  assert.equal(kernel.stdcall(), 'older name');
});

test('the library that calls Windows has what the waits rest on', async context => {
  const host = ['runtime/harness', 'integration/harness'].map(folder => join(root, folder)).find(folder => existsSync(join(folder, 'node_modules', 'koffi')));
  if (!host) return context.skip('the packages of the Host are not installed');
  const koffi = createRequire(join(host, 'sidecar.mjs'))('koffi');
  const library = koffi.load(process.platform === 'win32' ? 'kernel32.dll' : null);
  const call = process.platform === 'win32' ? library.func('__stdcall', 'MoveFileExW', 'int', ['str16', 'str16', 'uint']) : library.func('int rename(const char *from, const char *to)');
  assert.equal(call.info.name, process.platform === 'win32' ? 'MoveFileExW' : 'rename');
});

test('files that are really open on Windows', { skip: process.platform !== 'win32' }, async context => {
  const folder = mkdtempSync(join(tmpdir(), 'deepsteam-held-'));
  context.after(() => rmSync(folder, { recursive: true, force: true }));
  // libuv opens a file with this flag for itself alone; other programs open it without "share delete".
  const ALONE = 0x10000000;
  const program = `
    const { rename, unlink, rm } = await import('node:fs/promises');
    const fs = await import('node:fs');
    const [way, from, to] = process.argv.slice(1);
    const ways = { rename: () => rename(from, to), renameSync: () => fs.renameSync(from, to), over: () => rename(to, from),
      unlink: () => unlink(from), rm: () => rm(from, { force: true }), rmSync: () => fs.rmSync(from, { force: true }),
      unlinkSync: () => fs.unlinkSync(from),
      move: async () => {
        const koffi = (await import(${JSON.stringify('file:///')} + process.env.KOFFI.replaceAll('\\\\', '/'))).default;
        const kernel = koffi.load('kernel32.dll');
        const call = kernel.func('__stdcall', 'MoveFileExW', 'int', ['str16', 'str16', 'uint']);
        const reason = kernel.func('__stdcall', 'GetLastError', 'uint', []);
        if (call(from, to, 8) === 0) throw Object.assign(new Error('MoveFileExW'), { code: reason() });
      } };
    console.log('ready');
    await new Promise(done => process.stdin.once('data', done));
    try { await ways[way](); console.log('done'); } catch (error) { console.log('refused ' + error.code); }
    process.exit();`;
  const koffi = ['runtime/harness', 'integration/harness'].map(host => join(root, host, 'node_modules', 'koffi', 'index.js')).find(existsSync);

  async function attempt(way, options) {
    const base = mkdtempSync(join(folder, 'one-'));
    const from = join(base, 'new.tmp'), to = join(base, 'stored.json');
    writeFileSync(from, 'new'); if (way === 'over') writeFileSync(to, 'newer');
    const child = spawn(process.execPath, [...options, '--input-type=module', '--eval', program, way, from, to],
      { stdio: ['pipe', 'pipe', 'inherit'], env: { ...process.env, KOFFI: koffi ?? '' } });
    let told = '';
    child.stdout.setEncoding('utf8').on('data', text => { told += text; });
    while (!told.includes('ready')) await once(child.stdout, 'data');
    const held = openSync(from, constants.O_RDONLY | ALONE);
    child.stdin.write('go\n');
    const release = setTimeout(() => closeSync(held), 300);
    await once(child, 'close');
    clearTimeout(release);
    try { closeSync(held); } catch { /* released in time */ }
    return { told: told.replace('ready', '').trim(), left: existsSync(from), stored: existsSync(to) ? readFileSync(to, 'utf8') : null };
  }

  const names = ['rename', 'renameSync', 'over', 'unlink', 'unlinkSync', 'rm', 'rmSync', ...(koffi ? ['move'] : [])];
  await Promise.all(names.map(way => context.test(way, async () => {
    const before = await attempt(way, []);
    assert.match(before.told, /^refused /, 'without the file that waits');
    const now = await attempt(way, ['--require', patient]);
    assert.equal(now.told, 'done');
    assert.equal(now.left, way === 'over');
    if (['rename', 'renameSync', 'move'].includes(way)) assert.equal(now.stored, 'new');
  })));
});
