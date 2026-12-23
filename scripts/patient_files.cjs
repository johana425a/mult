/** Files that another program has open for a moment (ADR 0034).
 *
 * A virus scanner, a search index or a backup opens a file that was just written, for some
 * hundredths of a second up to about a second. Windows refuses to move, replace or delete it
 * during that time. The official Harness packages move their files without waiting, and one
 * refused move while the Host started ended it, so the whole app did not open. Saving a lesson
 * ended with "EBUSY: resource busy or locked". These calls now try again, as npm does it with
 * graceful-fs. For our Python programs `sitecustomize.py` does the same.
 *
 * Our Node programs load this file before anything else (`node_options` in runtime_paths.py).
 * It must stay small and must never keep a program from starting.
 */
'use strict';

const { dirname } = require('node:path');
const { setTimeout: pauseFor } = require('node:timers/promises');

/** How long to wait before each new try, 1.2 seconds in all. */
const PAUSES_MS = [50, 100, 200, 350, 500];
/** A file that stays open longer belongs to a program that shows it. The others in its folder
 * are not waited for soon after, or deleting a folder with many of them would take minutes. */
const NOT_AGAIN_MS = 10_000;

/** An open file; a folder with an open file, or an open file that would be replaced. */
const IN_USE = ['EBUSY'], IN_FOLDER = ['EBUSY', 'EPERM', 'EACCES'];
const FILE_CALLS = { rename: IN_FOLDER, rm: IN_FOLDER, unlink: IN_USE, rmdir: IN_USE };

/** The packages move new conversations and edited files with two calls of Windows itself. The
 * numbers are its errors: access denied, open elsewhere, the old file cannot be taken away.
 * After every other error of ReplaceFileW the old file may be gone, so it is not tried again. */
const WINDOWS_CALLS = { MoveFileExW: [5, 32], ReplaceFileW: [32, 1175] };

const givenUp = new Map();

/** Asked after each refusal: the pause before the next try, or nothing if there is none. */
function patience(passing) {
  let tries = 0;
  return (code, place) => {
    if (!passing.includes(code)) return undefined;
    const folder = dirname(String(place ?? ''));
    if (givenUp.get(folder) > performance.now()) return undefined;
    if (tries < PAUSES_MS.length) return PAUSES_MS[tries++];
    givenUp.set(folder, performance.now() + NOT_AGAIN_MS);
    return undefined;
  };
}

/** Stops this thread. The calls that need it answer at once and cannot be waited for. */
function sleep(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function promised(atOnce, passing) {
  return async (...where) => {
    const next = patience(passing);
    for (;;) {
      try { return await atOnce(...where); }
      catch (error) {
        const pause = next(error?.code, error?.path);
        if (pause === undefined) throw error;
        await pauseFor(pause);
      }
    }
  };
}

function calledBack(atOnce, passing) {
  return (...where) => {
    const done = where.pop();
    if (typeof done !== 'function') return atOnce(...where, done);
    const next = patience(passing);
    const attempt = () => atOnce(...where, (error, ...rest) => {
      const pause = error ? next(error.code, error.path) : undefined;
      if (pause === undefined) done(error, ...rest);
      else setTimeout(attempt, pause);
    });
    attempt();
  };
}

function blocking(atOnce, passing) {
  return (...where) => {
    const next = patience(passing);
    for (;;) {
      try { return atOnce(...where); }
      catch (error) {
        const pause = next(error?.code, error?.path);
        if (pause === undefined) throw error;
        sleep(pause);
      }
    }
  };
}

function waitForOtherPrograms(fs) {
  for (const [name, passing] of Object.entries(FILE_CALLS)) {
    fs.promises[name] = promised(fs.promises[name], passing);
    fs[name] = calledBack(fs[name], passing);
    fs[name + 'Sync'] = blocking(fs[name + 'Sync'], passing);
  }
}

/** Windows' own calls answer 0 when they are refused, and keep the reason until the next call. */
function patientLibrary(library) {
  let reason;
  return {
    func(...definition) {
      const call = library.func(...definition);
      const passing = WINDOWS_CALLS[call.info?.name];
      if (!passing) return call;
      reason ??= library.func('uint32_t __stdcall GetLastError()');
      // Still the call that koffi gave, with its description and its other ways to be called.
      return new Proxy(call, { apply: (_, self, where) => {
        const next = patience(passing);
        for (;;) {
          const answer = call(...where);
          const pause = answer === 0 ? next(reason(), where[0]) : undefined;
          if (pause === undefined) return answer;
          sleep(pause);
        }
      } });
    },
    symbol: (...definition) => library.symbol(...definition),
    unload: () => library.unload(),
  };
}

function waitInWindowsCalls(koffi) {
  const load = koffi.load;
  koffi.load = (name, ...options) => {
    const library = load(name, ...options);
    return /^kernel32(\.dll)?$/i.test(name) ? patientLibrary(library) : library;
  };
}

if (process.platform === 'win32') {
  try {
    waitForOtherPrograms(require('node:fs'));
    require('node:module').syncBuiltinESMExports();
    // koffi is the library through which the packages call Windows. It is loaded when needed.
    const load = process.dlopen;
    process.dlopen = (module, filename, ...flags) => {
      load.call(process, module, filename, ...flags);
      if (/[\\/]koffi\.node$/i.test(filename)) waitInWindowsCalls(module.exports);
    };
  } catch { /* Without it only what is described above fails, as before. */ }
}

module.exports = { waitForOtherPrograms, waitInWindowsCalls };
