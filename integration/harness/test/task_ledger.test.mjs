/** What the model is told about the files of a task (ADR 0089). Synthetic names only. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createTaskLedger } from '../task_ledger.mjs';

const temporary = () => mkdtemp(join(process.env.DEEPSTEAM_HARNESS_TEST_ROOT || tmpdir(), 'ledger-view-'));
/** Stands for the Host: /course is the opened folder, and only the named files exist. */
const folderOf = files => async (_id, path, result) => {
  const place = String(path).replace(/^\/course\//, '').replace(/^\.$/, '');
  if (place.startsWith('..')) throw new Error('workspace_path_outside');
  return { owner: 'learner', scope: 'course', source_id: '/course/' + place, sha256: result?.document?.sha256, location: place,
    exists: files.some(file => file === place || file.startsWith(place + '/')), aliases: [path, '/course/' + place] };
};
const listing = (path, more = {}) => ({ path, kind: 'file', supported: true, bytes: 180, mtime_ns: 1, ...more });
const reading = (digest, count = 1) => ({ ok: true, status: 'ready', document: { sha256: digest, unit_count: count },
  units: [{ unit_index: 1, char_start: 0, char_end: 4, total_chars: 4, unit_text_sha256: 'text', locator: { page: 1 }, coverage: { unresolved: [] } }] });
const paths = value => value.sources.map(source => source.path);

test('a list of files names them as read_document takes them, unread ones first and in the order of their names', async () => {
  const names = ['notes/section 10.md', 'notes/section 2.md', 'notes/section 1.md', 'notes/lecture.mp4', 'slides/week 1.pdf'];
  const ledger = await createTaskLedger(await temporary(), { resolveSource: folderOf(names) });
  await ledger.manifest('s', names.map(name => listing(name, { supported: !name.endsWith('.mp4') })), true);
  await ledger.recordDocument('s', 'notes/section 1.md', reading('one'));
  assert.deepEqual(paths(await ledger.read('s')), ['notes/section 2.md', 'notes/section 10.md', 'slides/week 1.pdf', 'notes/section 1.md', 'notes/lecture.mp4']);
  const notes = await ledger.read('s', 0, 100, 'notes/');
  assert.deepEqual(paths(notes), ['notes/section 2.md', 'notes/section 10.md', 'notes/section 1.md', 'notes/lecture.mp4']);
  assert.equal(notes.folder_source_count, 4); assert.equal(notes.coverage.source_count, 5);
  assert.deepEqual(paths(await ledger.read('s', 0, 100, '/course/slides')), ['slides/week 1.pdf'], 'a whole path names the same folder');
  assert.equal(paths(await ledger.read('s', 0, 100, '.')).length, 5);
  assert.equal((await ledger.source('s', 'notes/section 1.md')).complete, true);
});

test('a long document says which pages are left, and a source from the reading library which pages it gave', async () => {
  const ledger = await createTaskLedger(await temporary(), { resolveSource: async (id, path, result) => result?._source_binding ?? folderOf(['book.pdf'])(id, path, result) });
  await ledger.recordDocument('s', 'book.pdf', { ...reading('book', 40), units: [1, 2, 3, 7].map(page => ({ ...reading('x').units[0], unit_index: page, locator: { page } })) });
  const binding = { owner: 'learner', scope: 'course', source_id: '/library/raw.pdf', version: 2, sha256: 'library', aliases: ['reading:abc@2'] };
  for (const page of [4, 5, 9]) await ledger.recordTeaching('s', [{ type: 'reading', material_id: 'abc', material_revision: 2, page, title: 'Enzymes', _source_binding: binding }]);
  const [book, library] = (await ledger.read('s')).sources;
  assert.equal(book.pending_units, '4-6, 8-40'); assert.equal(book.delivered_unit_count, 4); assert.equal(book.unit_count, 40);
  assert.deepEqual([library.path, library.title, library.pages_returned], ['reading:abc@2', 'Enzymes', '4-5, 9']);
  await ledger.update('s', { source_path: library.path, source_summary: 'Km is on page 4.' });
  assert.equal((await ledger.source('s', 'reading:abc@2')).source_summary, 'Km is on page 4.');
});

test('three hundred files read and noted one by one do not fill the conversation', async () => {
  const names = Array.from({ length: 300 }, (_, index) => `notes/section ${index + 1}.md`);
  const profile = await temporary();
  const ledger = await createTaskLedger(profile, { resolveSource: folderOf(names) });
  await ledger.manifest('s', names.map(name => listing(name)), true);
  const listed = JSON.stringify(await ledger.read('s', 0, 100, 'notes')).length;
  assert.ok(listed < 12000, `100 names took ${listed} characters`);
  let saved;
  for (const [index, name] of names.slice(0, 299).entries()) {
    await ledger.recordDocument('s', name, reading('digest-' + index));
    saved = await ledger.update('s', { source_path: name, source_summary: 'One finding.' });
  }
  assert.equal(saved.saved, true); assert.equal(saved.source_path, names[298]); assert.deepEqual(saved.next_unread, [names[299]]);
  assert.ok(JSON.stringify(saved).length < 700, JSON.stringify(saved));
  const context = await ledger.context('s');
  assert.ok(context.length < 2500, `${context.length} characters`);
  // The keys are checksums. No tool takes them, and one more for every file read made each answer longer.
  assert.doesNotMatch(context + JSON.stringify(saved) + JSON.stringify(await ledger.read('s')), /source:[0-9a-f]{8}/);
  const [file] = [createHash('sha256').update('s').digest('hex') + '.json'];
  const kept = JSON.parse(await readFile(join(profile, 'source-ledgers', file), 'utf8'));
  assert.equal(Object.keys(kept.sources).length, 300, 'a file that was only listed is not kept beside its reading');
});

test('looking a source up adds none, and notes need a file that exists', async () => {
  const ledger = await createTaskLedger(await temporary(), { resolveSource: folderOf(['a.md', 'b.md']) });
  await ledger.manifest('s', [listing('a.md')], true);
  const missing = await ledger.source('s', 'everything');
  assert.deepEqual([missing.found, missing.known_paths], [false, ['a.md']]);
  assert.equal((await ledger.source('s', '../elsewhere.md')).found, false);
  await assert.rejects(ledger.update('s', { source_path: 'c.md', source_summary: 'x' }), { code: 'task_progress_source_unknown', message: /Known paths: a\.md/ });
  assert.equal((await ledger.read('s')).coverage.source_count, 1);
  // Read with another tool, so the ledger has not seen it yet.
  assert.equal((await ledger.update('s', { source_path: 'b.md', source_summary: 'x' })).source_path, 'b.md');
});

test('a file that was changed after it was read is unread again and keeps its path', async () => {
  const ledger = await createTaskLedger(await temporary(), { resolveSource: folderOf(['a.md']) });
  await ledger.manifest('s', [listing('a.md')], true);
  await ledger.recordDocument('s', 'a.md', reading('first'));
  await ledger.manifest('s', [listing('a.md')], true);
  assert.equal((await ledger.read('s')).coverage.complete_count, 1);
  await ledger.manifest('s', [listing('a.md', { mtime_ns: 2, bytes: 200 })], true);
  const changed = await ledger.read('s');
  assert.deepEqual([paths(changed), changed.coverage.pending_count, changed.coverage.source_count], [['a.md'], 1, 1]);
  await ledger.recordDocument('s', 'a.md', reading('second'));
  assert.equal((await ledger.read('s')).coverage.complete_count, 1);
});

test('a ledger saved by an earlier version is read without its dead lists', async () => {
  const profile = await temporary(); await mkdir(join(profile, 'source-ledgers'));
  const identity = (path, sha256) => ({ owner: 'learner', scope: 'course', source_id: '/course/' + path, version: null, sha256 });
  const file = join(profile, 'source-ledgers', createHash('sha256').update('s').digest('hex') + '.json');
  await writeFile(file, JSON.stringify({ schema: 1, session_id: 's', manifest_complete: true, summary: '', next_steps: [], version_aliases: { x: 'source:1' },
    aliases: { '["learner","course"]:a.md': 'source:2' }, sources: {
      'source:1': { path: 'source:1', units: [], complete: false, status: 'pending', archived: true, superseded_by: 'source:2', source_identity: identity('a.md', null) },
      'source:2': { path: 'source:2', units: [{ page: 1 }], unit_count: 1, delivered_units: { 1: { delivered: true } }, complete: true, status: 'ready', source_summary: 'Kept.', sha256: 'one', source_identity: identity('a.md', 'one') } } }));
  const ledger = await createTaskLedger(profile, { resolveSource: folderOf(['a.md']) });
  assert.deepEqual(paths(await ledger.read('s')), ['/course/a.md'], 'the whole path until the file is seen again');
  assert.equal((await ledger.source('s', 'a.md')).source_summary, 'Kept.');
  assert.deepEqual(paths(await ledger.read('s')), ['a.md']);
  await ledger.update('s', { summary: 'Going on.' });
  const saved = JSON.parse(await readFile(file, 'utf8'));
  assert.deepEqual([Object.keys(saved.sources), saved.version_aliases], [['source:2'], undefined]);
});

test('a conversation without files says nothing about files', async () => {
  const ledger = await createTaskLedger(await temporary());
  assert.equal(await ledger.context('s'), '');
  await ledger.update('s', { next_steps: ['Read chapter 3'] });
  assert.match(await ledger.context('s'), /Read chapter 3/);
});
