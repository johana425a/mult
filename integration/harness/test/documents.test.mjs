/** Synthetic documents and local Python only. No model, account, or user files. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, writeFile, symlink } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { readDocument, workspaceFileCatalog, runReaderProcess, packagedDependencies, documentModelView, documentPending, joinedUnits, withoutPageBudget, installReadingHints } from '../documents.mjs';
import { checkedWorkspacePath } from '../workspaces.mjs';
import { workspaceRequest } from '../workspace_http.mjs';

const python = process.env.DEEPSTEAM_HARNESS_TEST_PYTHON;
const testRoot = process.env.DEEPSTEAM_HARNESS_TEST_ROOT;
const helper = join(dirname(fileURLToPath(import.meta.url)), '../../../scripts/workspace_document_reader.py');
test('document HTTP boundary rejects arbitrary roots and carries cancellation', async () => {
  const signal = new AbortController().signal; const calls = [];
  const adapter = { documents: async (...args) => { calls.push(args); return { ok: true }; } };
  await assert.rejects(workspaceRequest(adapter, 'POST', '/workspaces/w1/documents/read', new URLSearchParams(), { root: 'C:/', path: 'x.pdf' }, signal));
  const result = await workspaceRequest(adapter, 'POST', '/workspaces/w1/documents/read', new URLSearchParams(), { path: 'x.pdf', start_unit: 2, ocr: 'off' }, signal);
  assert.equal(result.value.ok, true); assert.deepEqual(calls[0].slice(0, 3), ['w1', 'read', { path: 'x.pdf', start_unit: 2, ocr: 'off' }]); assert.equal(calls[0][3], signal);
});

test('model view keeps the next position at both ends and drops duplicated text', () => {
  const units = [{ unit_index: 1, locator: { page: 1 }, text: 'A'.repeat(9000), unit_text_sha256: 'x' }];
  const view = documentModelView({ ok: true, text: 'A'.repeat(9000), units, truncated: true, next_cursor: 'abc', next_start_unit: 2,
    navigation: { next_cursor: 'abc', next_start_unit: 2, done: false } });
  const rendered = JSON.stringify(view);
  assert.equal(Object.keys(view)[0], 'navigation'); assert.equal(Object.keys(view).at(-1), 'navigation_end');
  assert.match(rendered.slice(0, 4096), /"next_cursor":"abc"/); assert.match(rendered.slice(-1024), /start_unit=2/);
  assert.equal(view.text, undefined); assert.equal(view.units[0].unit_text_sha256, undefined); assert.equal(view.units[0].text.length, 9000);
  assert.deepEqual(documentModelView({ ok: true, asset: {} }), { ok: true, asset: {} });
});

test('a note is one unit with one range, not one unit for each line', () => {
  const line = (number, text, more = {}) => ({ kind: 'line', text, unit_index: number, extraction: 'text', status: 'ready', locator: { line_start: number, line_end: number }, ...more });
  const figure = line(4, 'figure', { assets: [{ id: 'x' }] });
  const units = [line(1, 'a\n'), line(2, 'b'), line(3, 'c\n'), figure, line(5, 'd'), line(7, 'e'), { kind: 'page', text: 'p', locator: { page: 1 } }];
  const joined = joinedUnits(units);
  assert.deepEqual(joined.map(unit => unit.text), ['a\nb\nc\n', 'figure', 'd', 'e', 'p']);
  assert.deepEqual(joined[0].locator, { line_start: 1, line_end: 3 }); assert.equal(joined[0].unit_index_end, 3); assert.equal(joined[1], figure);
  assert.equal(units[0].text, 'a\n', 'the logged result is not changed');
  const lines = Array.from({ length: 300 }, (_, index) => line(index + 1, `Line ${index + 1} makes one point.\n`));
  const view = documentModelView({ ok: true, units: lines, truncated: false, coverage: { returned_locators: lines.map(unit => unit.locator) } });
  assert.equal(view.units.length, 1); assert.deepEqual(view.units[0].locator, { line_start: 1, line_end: 300 });
});

test('the view of a reading is its text, how to go on and what is unusual', async () => {
  // tests/test_local_documents_in_full.py holds the Python view to the same cases.
  const cases = JSON.parse(await readFile(join(dirname(fileURLToPath(import.meta.url)), 'fixtures/reading-view.json'), 'utf8'));
  for (const { name, result, view } of cases) assert.deepEqual(documentModelView(result), view, name);
  const text = cases[0].result.text.length, answer = JSON.stringify(documentModelView(cases[0].result)).length;
  assert.ok(answer < text + 450, `${answer} characters for a note of ${text}`);
});

test('a page budget from the model does not end the read of a format without pages', () => {
  for (const path of ['a.md', 'A.TXT', 'b.docx', 'c.xlsx']) assert.deepEqual(withoutPageBudget(path, { path, max_units: 3 }), { path });
  assert.deepEqual(withoutPageBudget('a.pdf', { max_units: 3 }), { max_units: 3 });
});

test('a text tool that cannot read a file names the one that can', async () => {
  const library = name => readFile(new URL(`../node_modules/@deepseek-ai/${name}/lib/index.js`, import.meta.url), 'utf8');
  for (const [name, words] of [['dsh-fs-local', ': invalid UTF-8 text`'], ['dsh-fs-local', ': binary file`'], ['dsh-tool-fs-search', 'return "No matches found";']])
    assert.ok((await library(name)).includes(words), `the wording of ${name} has changed`);
  let after; installReadingHints({ on: (_event, listener) => { after = listener; } });
  const told = async (name, file_path, text, isError = false) =>
    (await after({ name, arguments: { file_path } }, { content: [{ type: 'text', text }], isError }, async () => ({ kind: 'accept' }))).content?.[0].text;
  assert.match(await told('read', 'C:\\notes\\细胞.TXT', 'Error: cannot read "细胞.TXT": invalid UTF-8 text', true), /UTF-8 text\n.*read_document/);
  assert.equal(await told('read', 'tool.exe', 'Error: cannot read "tool.exe": binary file', true), undefined);
  assert.equal(await told('read', 'a.txt', 'a file about: binary file'), undefined);
  assert.match(await told('grep', undefined, 'No matches found'), /^No matches found\n.*GBK.*read_document/);
  assert.equal(await told('grep', undefined, 'Found 1 match'), undefined);
});

test('a read still waiting on local MinerU is shown as pending with how to come back', () => {
  const waiting = { ok: true, status: 'running', job_status: 'waiting', job_id: 'a'.repeat(32), retry_after_ms: 2000,
    parse: { state: 'parsing', pages: [5, 8], tier: 'advanced', eta_seconds: 240 }, message: 'Local MinerU (advanced tier) is parsing pages 5-8; about 4 min left.' };
  assert.equal(documentPending(waiting), true);
  const view = documentModelView(waiting);
  assert.equal(view.status, 'pending'); assert.equal(view.retry_after_ms, undefined);
  assert.deepEqual(view.parse.pages, [5, 8]);
  assert.match(view.how_to_continue, /parsing pages 5-8/); assert.match(view.how_to_continue, /read_document again with the same arguments/);
  assert.match(view.how_to_continue, new RegExp('a'.repeat(32)));
  assert.equal(documentPending({ ok: true, status: 'ready', units: [] }), false);
  assert.equal(documentPending({ ok: false, status: 'running', job_id: 'x' }), false);
});

test('placeholder cursors from a model start at the beginning instead of failing', { skip: !python || !testRoot }, async () => {
  const root = await mkdtemp(join(testRoot, 'document-cursor-'));
  await writeFile(join(root, 'notes.md'), 'Line\n'.repeat(4000));
  for (const cursor of ['', 'null', '0']) {
    const value = await readDocument(python, helper, root, 'read', { path: 'notes.md', cursor, start_unit: 0, max_chars: 300, engine: 'builtin' });
    assert.equal(value.ok, true, JSON.stringify(value.error)); assert.equal(value.units[0].unit_index, 1); assert.equal(value.navigation.next_start_unit, value.next_start_unit);
  }
  const first = await readDocument(python, helper, root, 'read', { path: 'notes.md', max_chars: 300, engine: 'builtin' });
  const repaired = await readDocument(python, helper, root, 'read', { path: 'notes.md', cursor: first.next_cursor.replace(/=+$/, ''), engine: 'builtin', max_chars: 300 });
  assert.equal(repaired.ok, true, JSON.stringify(repaired.error));
});

test('fixed isolated reader preserves Unicode, rejects outside paths and checks document versions', { skip: !python || !testRoot }, async () => {
  const root = await mkdtemp(join(testRoot, 'document-reader-'));
  await writeFile(join(root, 'notes.md'), '# Synthetic public fixture\n' + 'Boundary text\n'.repeat(1000));
  const first = await readDocument(python, helper, root, 'read', { path: 'notes.md', max_chars: 300, max_units: 4, engine: 'builtin' });
  assert.equal(first.ok, true); assert.match(first.text, /Synthetic public/); assert.equal(first.truncated, true); assert.ok(first.next_cursor); assert.doesNotMatch(JSON.stringify(first), /�/);
  const second = await readDocument(python, helper, root, 'read', { path: 'notes.md', cursor: first.next_cursor, engine: 'builtin' }); assert.equal(second.ok, true);
  await writeFile(join(root, 'notes.md'), 'changed');
  const changed = await readDocument(python, helper, root, 'read', { path: 'notes.md', cursor: first.next_cursor }); assert.equal(changed.ok, false);
  const outside = await readDocument(python, helper, root, 'read', { path: '../outside.md' }); assert.equal(outside.ok, false);
  const fake = await readDocument(python, helper, root, 'read', { path: 'notes.md', root: 'C:/' }); assert.equal(fake.ok, true); assert.equal(fake.text.includes('changed'), true);
});

test('catalog lists documents by name without reading bodies or following junctions', { skip: !testRoot }, async () => {
  const parent = await mkdtemp(join(testRoot, 'document-catalog-')); const root = join(parent, 'workspace'); const outside = join(parent, 'outside');
  await mkdir(root); await mkdir(outside); await writeFile(join(root, 'lesson.pdf'), 'synthetic not real PDF');
  await writeFile(join(root, 'notes.txt'), 'BODY_ONLY_MARKER'); await writeFile(join(outside, 'hidden.pdf'), 'not readable');
  await symlink(outside, join(root, 'linked'), 'junction');
  const check = path => checkedWorkspacePath(root, path);
  const all = await workspaceFileCatalog(root, {}, check); assert.ok(all.entries.some(row => row.path === 'lesson.pdf')); assert.ok(!all.entries.some(row => row.path.includes('hidden')));
  const query = await workspaceFileCatalog(root, { query: 'BODY_ONLY_MARKER' }, check); assert.equal(query.entries.length, 0); assert.match(query.search_scope, /filenames only/);
});

test('short waiters do not reject a third request and cancellation waits for local helper exit', { skip: !python }, async () => {
  const one = new AbortController(); const two = new AbortController();
  const a = runReaderProcess(python, ['-c', 'import time; time.sleep(30)'], undefined, one.signal);
  const b = runReaderProcess(python, ['-c', 'import time; time.sleep(30)'], undefined, two.signal);
  const third = await runReaderProcess(python, ['-c', 'import json; print(json.dumps(dict(ok=True)))']); assert.equal(third.ok, true);
  one.abort(); two.abort(); assert.equal((await a).error.code, 'document_cancelled'); assert.equal((await b).error.code, 'document_cancelled');
  await new Promise(resolve => setTimeout(resolve, 300));
  const failed = await runReaderProcess(python, ['-c', 'import sys; print("{}"); sys.exit(3)']); assert.equal(failed.ok, false);
});

test('directory browsing returns only direct children so earlier descendants cannot hide later siblings', { skip: !testRoot }, async () => {
  const root = await mkdtemp(join(testRoot, 'document-browse-'));
  const early = join(root, 'a-first'); await mkdir(early);
  for (let index = 0; index < 12; index++) await writeFile(join(early, `child-${index}.txt`), 'synthetic');
  await mkdir(join(early, 'nested')); await writeFile(join(early, 'nested', 'grandchild.txt'), 'synthetic');
  await writeFile(join(root, 'z-final.txt'), 'root sibling');
  const check = path => checkedWorkspacePath(root, path);
  const result = await workspaceFileCatalog(root, { limit: 5 }, check);
  assert.deepEqual(result.entries.map(row => row.path), ['a-first', 'z-final.txt']);
  assert.equal(result.truncated, false);
  const inside = await workspaceFileCatalog(root, { path: 'a-first', limit: 50 }, check);
  assert.ok(inside.entries.some(row => row.path === 'a-first/nested'));
  assert.ok(!inside.entries.some(row => row.path.endsWith('grandchild.txt')));
  const search = await workspaceFileCatalog(root, { query: 'grandchild', depth: 3 }, check);
  assert.deepEqual(search.entries.map(row => row.path), ['a-first/nested/grandchild.txt']);
  await mkdir(join(root, 'z-last-directory'));
  for (let index = 0; index < 10; index++) await writeFile(join(root, `a-file-${index}.txt`), 'synthetic');
  const bounded = await workspaceFileCatalog(root, { limit: 3 }, check);
  assert.deepEqual(bounded.entries.slice(0, 2).map(row => row.path), ['a-first', 'z-last-directory']);
  assert.equal(bounded.entries.length, 3); assert.equal(bounded.truncated, true);
});

test('dependency discovery reports the selected packaged executable and library metadata', { skip: !python }, async () => {
  const result = await packagedDependencies(python); assert.equal(result.ok, true); assert.equal(result.python.executable.toLowerCase(), python.toLowerCase());
  assert.ok(result.libraries.some(row => row.name === 'python-docx')); assert.ok(result.libraries.some(row => row.name === 'rapidocr'));
});
