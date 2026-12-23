'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { replaceFile } = require('./replace-file.cjs');
const { createPreferences } = require('./desktop-preferences.cjs');
const { publishUiToken, createUiToken } = require('./ui-token.cjs');

// Another program has the file open: Windows answers with one of these codes.
const refusal = code => Object.assign(new Error(`${code}: refused, rename`), { code });

function refusing(codes) {
  const asked = [];
  return { asked, renameSync(from, to) { asked.push([from, to]); if (codes.length) throw refusal(codes.shift()); } };
}

test('a file that a virus scanner lets go is replaced after a short wait', () => {
  const files = refusing(['EPERM', 'EBUSY', 'EACCES']), waited = [];
  replaceFile(files, 'new.tmp', 'kept.json', ms => waited.push(ms));
  assert.deepEqual(files.asked, Array(4).fill(['new.tmp', 'kept.json']));
  assert.deepEqual(waited, [50, 100, 200]);
});

test('a file that stays open is refused once after 1.2 seconds and then at once', () => {
  const files = refusing(Array(7).fill('EPERM')), waited = [];
  const attempt = () => replaceFile(files, 'a.tmp', 'closed.json', ms => waited.push(ms));
  assert.throws(attempt, { code: 'EPERM' });
  assert.equal(waited.reduce((sum, ms) => sum + ms, 0), 1200);
  waited.length = 0;
  assert.throws(attempt, { code: 'EPERM' });
  assert.deepEqual(waited, [], 'the window does not stand still at every page change');
  attempt();
  files.asked.length = 0;
  const again = refusing(['EBUSY']);
  replaceFile(again, 'a.tmp', 'closed.json', ms => waited.push(ms));
  assert.deepEqual(waited, [50], 'once it worked again, it waits again');
});

test('what waiting cannot change is reported at once', () => {
  const files = refusing(['ENOENT']);
  assert.throws(() => replaceFile(files, 'missing', 'kept.json', () => assert.fail('no wait')), { code: 'ENOENT' });
});

test('the UI value and the preferences of the shell are stored in spite of a scanner', t => {
  const state = fs.mkdtempSync(path.join(os.tmpdir(), 'held-files-'));
  t.after(() => fs.rmSync(state, { recursive: true, force: true }));
  const really = fs.renameSync;
  let refused = 0;
  t.mock.method(fs, 'renameSync', (from, to) => {
    if (refused < 2) { refused += 1; throw refusal('EPERM'); }
    return really(from, to);
  });
  const token = createUiToken();
  assert.equal(fs.readFileSync(publishUiToken(state, token), 'utf8'), token);
  assert.equal(refused, 2);
  refused = 1;
  const preferences = createPreferences({ fs, folder: path.join(state, 'profile') });
  assert.equal(preferences.write({ close_action: 'tray' }), true);
  assert.equal(JSON.parse(fs.readFileSync(preferences.file, 'utf8')).close_action, 'tray');
});
