'use strict';

// A virus scanner, a search index or a backup opens a file that was just written, for some
// hundredths of a second up to about a second, and Windows refuses to move it meanwhile
// (ADR 0034). The shell waits for its own two small files as our other programs do: without
// the UI value the portal refuses the first page, and without the preferences the question
// what closing the window should do comes back at every close.
const IN_USE = new Set(['EPERM', 'EACCES', 'EBUSY']);
const PAUSES_MS = [50, 100, 200, 350, 500];

// A folder that stays closed is not waited for again: the window stands still during a wait.
const givenUp = new Set();

function pause(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function replaceFile(fs, from, to, wait = pause) {
  const pauses = givenUp.has(to) ? [] : PAUSES_MS;
  for (let attempt = 0; ; attempt++) {
    try {
      fs.renameSync(from, to);
      givenUp.delete(to);
      return;
    } catch (error) {
      if (!IN_USE.has(error?.code)) throw error;
      if (attempt >= pauses.length) { givenUp.add(to); throw error; }
      wait(pauses[attempt]);
    }
  }
}

module.exports = { replaceFile };
