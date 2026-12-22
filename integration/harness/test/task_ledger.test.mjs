import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readdir, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createTaskLedger } from '../task_ledger.mjs';

const folder = '/lectures';
const owner = 'learner', scope = 'workspace';
/** The answers of the workspace: files by their path in the folder, materials only with their own binding. */
async function resolveSource(_id, path, result) {
  if (result?._source_binding) return result._source_binding;
  if (String(path).startsWith('reading:')) return null;
  const relative = String(path).replace(folder + '/', '');
  if (relative.startsWith('..')) throw new Error('workspace_path_outside');
  return { owner, scope, source_id: `${folder}/${relative}`, sha256: result?.document?.sha256,
    aliases: [path, `${folder}/${relative}`, relative] };
}
const material = (id, revision, digest, files = []) => ({ type: 'reading', material_id: id, material_revision: revision, page: 1, title: '第一讲',
  _source_binding: { owner, scope, source_id: files[0] ?? `reading:${id}@${revision}`, version: revision, sha256: digest,
    aliases: [...files, `reading:${id}@${revision}`] } });
const listed = (path, changes = {}) => ({ path, kind: 'file', supported: true, bytes: 10, mtime_ns: 1, ...changes });
const delivered = (digest, unit = 1, units = 1) => ({ ok: true, document: { sha256: digest, unit_count: units },
  coverage: { returned_locators: [{ page: unit }], document_fully_read: false },
  units: [{ unit_index: unit, char_start: 0, char_end: 4, total_chars: 4, unit_text_sha256: digest + unit, locator: { page: unit } }] });
async function fixture() {
  const profile = await mkdtemp(join(process.env.DEEPSTEAM_HARNESS_TEST_ROOT || tmpdir(), 'ledger-'));
  return { profile, ledger: await createTaskLedger(profile, { resolveSource }) };
}
const paths = state => state.sources.map(source => source.path);
const names = count => Array.from({ length: count }, (_, i) => `第${i + 1}讲.pdf`);

test('every list names a file by the path that read_document takes', async () => {
  const { ledger } = await fixture(), files = names(12);
  await ledger.manifest('s', files.map(path => listed(path)), true);
  await ledger.recordDocument('s', files[0], delivered('a'));
  await ledger.recordDocument('s', `${folder}/${files[1]}`, delivered('b', 1, 2));
  const state = await ledger.read('s');
  assert.deepEqual(paths(state), files);
  assert.equal(state.sources[0].complete, true); assert.equal(state.sources[1].pending_unit_count, 1);
  for (const text of [JSON.stringify(state), await ledger.context('s')]) assert.doesNotMatch(text, /source:[0-9a-f]{8}|source_identity|sha256|returned_locators/);
  await assert.rejects(ledger.update('s', { source_path: 'source:' + '0'.repeat(64), source_summary: 'x' }),
    error => error.code === 'task_progress_source_unknown' && error.message.includes(files[0]) && !error.message.includes('source:0'));
});

test('reading files page by page reaches every one of them', async () => {
  const { ledger } = await fixture(), files = names(90), reached = [];
  await ledger.manifest('s', files.map(path => listed(path)), true);
  for (let offset = 0; offset != null;) {
    const page = await ledger.read('s', offset, 30);
    for (const path of paths(page)) { reached.push(path); await ledger.recordDocument('s', path, delivered(path)); }
    offset = page.next_offset;
  }
  assert.deepEqual(reached, files);
  assert.equal((await ledger.read('s')).coverage.reading_complete, true);
});

test('the text for every request stays small and shows what is left', async () => {
  const { ledger } = await fixture(), files = names(400);
  assert.equal(await ledger.context('s'), '', 'nothing recorded, nothing to say');
  await ledger.manifest('s', [...files.map(path => listed(path)), listed('旧版.doc', { supported: false })], true);
  for (const path of files.slice(0, 300)) await ledger.recordDocument('s', path, delivered(path));
  const text = await ledger.context('s'), state = JSON.parse(text.slice(text.indexOf('{')));
  assert.deepEqual(paths(state), files.slice(300, 308)); assert.equal(state.coverage.pending_count, 100);
  assert.ok(text.length < 4000, String(text.length));
});

test('a file that changed after it was read is read again, and the same contents bring its notes back', async () => {
  const { ledger } = await fixture();
  await ledger.manifest('s', [listed('a.md'), listed('b.md')], true);
  for (const path of ['a.md', 'b.md']) {
    await ledger.recordDocument('s', path, delivered(path));
    await ledger.update('s', { source_path: path, source_summary: 'Notes about ' + path });
  }
  await ledger.manifest('s', [listed('a.md', { mtime_ns: 2 }), listed('b.md', { bytes: 11 })], true);
  let state = await ledger.read('s');
  assert.deepEqual(state.sources.map(source => source.status), ['changed_since_read', 'changed_since_read']);
  assert.equal(state.coverage.pending_count, 2); assert.equal(state.coverage.reading_complete, false);
  await ledger.recordDocument('s', 'a.md', delivered('a.md'));
  await ledger.recordDocument('s', 'b.md', delivered('b.md, second edition'));
  state = await ledger.read('s');
  assert.deepEqual(paths(state), ['a.md', 'b.md']); assert.equal(state.coverage.reading_complete, true);
  assert.equal((await ledger.source('s', 'a.md')).source_summary, 'Notes about a.md');
  const second = await ledger.source('s', 'b.md');
  assert.equal(second.source_summary, ''); assert.equal(second.earlier_versions.length, 1);
  assert.equal((await ledger.source('s', second.earlier_versions[0].source_path)).source_summary, 'Notes about b.md');
  // The first edition comes back: it is one current source again, with its notes.
  await ledger.recordDocument('s', 'b.md', delivered('b.md'));
  state = await ledger.read('s');
  assert.deepEqual(paths(state), ['a.md', 'b.md']); assert.equal(state.sources[1].has_saved_summary, true);
});

test('notes written before the first read stay, and asking about an unknown name adds nothing', async () => {
  const { ledger } = await fixture();
  await ledger.manifest('s', [listed('a.md')], true);
  await ledger.update('s', { source_path: 'a.md', source_summary: 'Read as plain text', output_references: ['out.md'] });
  await ledger.recordDocument('s', 'a.md', delivered('a'));
  assert.equal((await ledger.source('s', 'a.md')).source_summary, 'Read as plain text');
  assert.deepEqual(await ledger.source('s', 'typo.md'), { found: false, path: 'typo.md' });
  assert.equal((await ledger.source('s', 'reading:unknown@1')).found, false);
  await assert.rejects(ledger.update('s', { source_path: 'reading:unknown@1', source_summary: 'x' }), { code: 'task_progress_source_unknown' });
  assert.equal((await ledger.read('s')).coverage.source_count, 1);
});

test('a reading material goes by its own name until its file in the folder is known', async () => {
  const { ledger } = await fixture();
  const own = id => `/app/reading/.document-sources/${id}.pdf`;
  assert.deepEqual(await ledger.recordTeaching('s', [material('m1', 3, 'one', [own('m1')])]), ['reading:m1@3']);
  await ledger.update('s', { source_path: 'reading:m1@3', source_summary: 'Page 1: enzymes' });
  assert.equal((await ledger.source('s', 'reading:m1@3')).source_summary, 'Page 1: enzymes');
  assert.equal((await ledger.read('s')).sources[0].title, '第一讲');
  // The same lecture lies in the folder: one source, under the path that both kinds of tools understand.
  await ledger.manifest('s', [listed('第一讲.pdf')], true);
  assert.deepEqual(await ledger.recordTeaching('s', [material('m2', 1, 'two', [`${folder}/第一讲.pdf`, own('m2')])]), ['第一讲.pdf']);
  assert.deepEqual(paths(await ledger.read('s')), ['reading:m1@3', '第一讲.pdf']);
  assert.equal((await ledger.source('s', 'reading:m2@1')).found, true);
});

test('a ledger that an earlier version saved opens with paths and without its empty second entries', async () => {
  const { profile, ledger } = await fixture();
  await ledger.manifest('s', [listed('a.md'), listed('b.md')], true);
  await ledger.recordDocument('s', 'a.md', delivered('a'));
  const [file] = await readdir(join(profile, 'source-ledgers')), saved = join(profile, 'source-ledgers', file);
  const old = JSON.parse(await readFile(saved, 'utf8'));
  // As written until now: the listed entry stayed behind, archived, and the read one knew no date.
  const read = Object.values(old.sources).find(source => source.sha256), empty = 'source:' + '1'.repeat(64);
  const { bytes, mtime_ns, supported } = read;
  for (const field of ['bytes', 'mtime_ns', 'supported']) delete read[field];
  old.sources = { [empty]: { path: empty, units: [], complete: false, status: 'pending', source_identity: { ...read.source_identity, sha256: null }, sha256: null,
    bytes, mtime_ns, supported, archived: true, superseded_by: read.path }, ...old.sources };
  old.version_aliases = { anything: read.path };
  await writeFile(saved, JSON.stringify(old));
  const reopened = await createTaskLedger(profile, { resolveSource });
  const state = await reopened.read('s');
  assert.deepEqual(paths(state).sort(), ['a.md', 'b.md']); assert.equal(state.coverage.complete_count, 1);
  assert.equal((await reopened.source('s', empty)).found, false);
  await reopened.manifest('s', [listed('a.md', { mtime_ns: 2 }), listed('b.md')], true);
  assert.equal((await reopened.read('s')).coverage.complete_count, 0, 'the date of the listing moved to the entry that was read');
  assert.doesNotMatch(await readFile(saved, 'utf8'), /version_aliases/);
});
