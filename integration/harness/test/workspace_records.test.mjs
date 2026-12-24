/** The list of workspaces, as the library writes it and as a fault or a move of
 * the data can leave it: the Host starts, and names and conversations stay. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { cp, mkdir, mkdtemp, readFile, readdir, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHost } from '../host.mjs';
import { requestCredential } from '../credentials.mjs';
import { putWorkspaceRecordsInOrder } from '../workspace_records.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const python = process.env.DEEPSTEAM_HARNESS_TEST_PYTHON;
const testRoot = process.env.DEEPSTEAM_HARNESS_TEST_ROOT;
const skip = !python || !testRoot;
const quiet = { warn() {} };
const listOf = profile => join(profile, 'storage', 'workspace.json');

const start = profile => createHost({ profile, sessions: join(profile, 'sessions'), permissionMode: 'authorized-task', port: 0, python,
  credentialHelper: join(here, '../credential_store.py'), documentHelper: join(here, '../../../scripts/workspace_document_reader.py'),
  resolveWorkspaceRoute: async () => ({ route_id: 'scripted', provider: 'deepsteam-custom', model: 'scripted', base_url: 'http://127.0.0.1:9/v1', vision_verified: false,
    resolved_model: { provider: 'synthetic', model: 'scripted', configuration_revision: 'one' },
    runWithCredentials: callback => requestCredential.run({ apiKey: 'synthetic-no-key' }, callback) }) });

/** What the learner sees: number, name and conversations of every workspace. */
async function seen(host) {
  const { workspaces } = await host.workspaces.list(), result = {};
  for (const item of workspaces) result[item.id] = [item.name, (await host.workspaces.listSessions(item.id)).sessions.map(row => row.id)];
  return result;
}

test('the Host starts with every contradiction in the list of workspaces', { skip }, async t => {
  await mkdir(testRoot, { recursive: true });
  const base = await realpath(await mkdtemp(join(testRoot, 'records-')));
  t.after(() => rm(base, { recursive: true, force: true }));
  const sound = join(base, 'sound'); await mkdir(sound);
  let host = await start(sound); const ids = [];
  for (const name of ['Biology', '化学']) {
    await mkdir(join(base, name));
    const { workspace } = await host.workspaces.register({ path: join(base, name), name: 'Course ' + name });
    await host.workspaces.createSession({ workspace_id: workspace.id }); ids.push(workspace.id);
  }
  const before = await seen(host); await host.ctx.fiber.dispose();
  assert.deepEqual(Object.values(before).map(([, sessions]) => sessions.length), [1, 1]);
  const text = await readFile(listOf(sound), 'utf8'), [first, second] = ids;
  const changed = change => () => { const value = JSON.parse(text); change(value.global, value.tables.workspaces); return JSON.stringify(value); };
  const cases = {
    'as it was': () => text,
    'half a file': () => text.slice(0, text.length / 2),
    'zeros after a power cut': () => '\0'.repeat(text.length),
    'an empty file': () => '',
    'no file': () => null,
    'two records of one folder': changed((state, rows) => { rows.other = { ...rows[first], sessionIds: [] }; state.workspaceIds.unshift('other'); }),
    'a record outside the order': changed(state => state.workspaceIds.pop()),
    'the order names a lost record': changed((state, rows) => { delete rows[first]; }),
    'the order names a record twice': changed(state => state.workspaceIds.push(first)),
    'a record without its sessions': changed((state, rows) => { delete rows[first].sessionIds; }),
    'a session in two records': changed((state, rows) => rows[second].sessionIds.push(...rows[first].sessionIds)),
    'an unfinished change of a listed record': changed(state => { state.pendingMutation = { operation: 'create', workspaceId: first }; }),
  };
  // Records beside the conversations: what they are about may be lost or closed, not the app.
  for (const [name, content] of Object.entries({ 'workspace-management.json': '{"schema":1,"workspa', 'extension-transaction.json': '{"status":"prep',
    'storage/schedule.json': '' })) await t.test(`${name} cannot be read`, async () => {
    const profile = join(base, 'case'); await cp(sound, profile, { recursive: true });
    await writeFile(join(profile, name), content);
    try {
      host = await start(profile);
      try { assert.deepEqual(await seen(host), before); } finally { await host.ctx.fiber.dispose(); }
    } finally { await rm(profile, { recursive: true, force: true }); }
  });
  for (const [name, content] of Object.entries(cases)) await t.test(name, async () => {
    const profile = join(base, 'case'); await cp(sound, profile, { recursive: true });
    const damaged = content();
    if (damaged === null) await rm(listOf(profile)); else await writeFile(listOf(profile), damaged);
    try {
      host = await start(profile);
      try { assert.deepEqual(await seen(host), before); } finally { await host.ctx.fiber.dispose(); }
      const kept = (await readdir(join(profile, 'storage'))).filter(item => item.includes('.damaged-'));
      assert.equal(kept.length, damaged === text || damaged === null ? 0 : 1);
      if (kept.length) assert.equal(await readFile(join(profile, 'storage', kept[0]), 'utf8'), damaged);
    } finally { await rm(profile, { recursive: true, force: true }); }
  });
});

test('a new profile, an interrupted change and a list of a newer version are left to the library', async t => {
  const profile = await mkdtemp(join(tmpdir(), 'records-'));
  t.after(() => rm(profile, { recursive: true, force: true }));
  assert.equal(await putWorkspaceRecordsInOrder(profile, quiet), false);
  assert.deepEqual(await readdir(profile), []);
  await mkdir(join(profile, 'storage'));
  const row = path => ({ path, title: path, sessionIds: [], createdAt: '2026-01-01T00:00:00.000Z', updatedAt: '2026-01-01T00:00:00.000Z' });
  const global = { initialized: true, workspaceIds: ['a'], archivedSessionIds: [], pinnedSessionIds: [] };
  for (const document of [
    { unit: { name: 'workspace', version: 2 }, global: { ...global, pendingMutation: { operation: 'create', workspaceId: 'b' } }, tables: { workspaces: { a: row('/a'), b: row('/b') } } },
    { unit: { name: 'workspace', version: 3 }, tables: 'something else' },
  ]) {
    await writeFile(listOf(profile), JSON.stringify(document));
    assert.equal(await putWorkspaceRecordsInOrder(profile, quiet), false);
    assert.deepEqual(JSON.parse(await readFile(listOf(profile), 'utf8')), document);
  }
});
