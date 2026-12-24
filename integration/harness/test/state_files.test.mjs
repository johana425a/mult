/** The Host's state files: a locked, damaged or ever-growing file must not end
 * a conversation (ADR 0025). Synthetic data; no model or shell runs. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { appendFile, mkdir, mkdtemp, readFile, readdir, rename, stat, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { openStateJournal, readStateFile, writeStateFile } from '../state_files.mjs';
import { createExecutionTasks } from '../execution_tasks.mjs';
import { createTaskLedger } from '../task_ledger.mjs';

const folder = () => mkdtemp(join(process.env.DEEPSTEAM_HARNESS_TEST_ROOT || tmpdir(), 'state-files-'));
const locked = code => Object.assign(new Error('locked'), { code });
async function until(fn) {
  for (let n = 0; n < 400; n++) { const value = await fn(); if (value) return value; await new Promise(r => setTimeout(r, 5)); }
  throw new Error('test_timeout');
}
function fakeHost() {
  const sessions = new Map(), turns = [];
  return { sessions, turns,
    async createSession() { const id = 'session-' + (sessions.size + 1); sessions.set(id, { events: [], status: 'idle' }); return { session: { id } }; },
    async events(id, { after_seq = -1 } = {}) {
      const s = sessions.get(id);
      return { session: { status: s.status }, events: s.events.filter(e => e.seq > after_seq), next_seq: s.events.length - 1 };
    },
    async turn(id, payload) {
      const s = sessions.get(id); s.status = 'running'; s.run_id = 'run-' + (turns.length + 1);
      turns.push(payload); return { run_id: s.run_id, resolved_model: null };
    },
    async cancel(id) { this.finish(id, 'aborted'); },
    finish(id, outcome) {
      const s = sessions.get(id);
      s.events.push({ seq: s.events.length, run_id: s.run_id, type: 'turn/end', outcome }); s.status = 'idle';
    } };
}
const tools = [{ name: 'quiz', description: 'Ask', parameters: { type: 'object', properties: {} } },
  { name: 'cards', description: 'Show', parameters: { type: 'object', properties: {} } }];
const interaction = { surface: 'chat', context_ref: 'context-1', tools, source_snapshot: [], disabled_tools: ['shell'],
  binding_identity: { owner: 'learner' }, images: ['data:image/png;base64,' + 'A'.repeat(50000)],
  history: 'h'.repeat(5000), context: '{}', runtime_context: 'now', system_prompt: 'teach', output_dir: '/out' };
const request = { owner: 'learner', source: 'chat', workspace_id: 'ws-one', surface: 'chat', task_key: 'one',
  conversation_id: 'conversation-1', text: 'Explain the figure', interaction };

test('a file that another program holds briefly is still replaced', async () => {
  const path = join(await folder(), 'state.json'); await writeFile(path, '{"old":true}');
  const codes = ['EPERM', 'EBUSY', 'EACCES'];
  await writeStateFile(path, '{"new":true}', { delays: [1, 1, 1], async move(from, to) {
    if (codes.length) throw locked(codes.shift());
    return rename(from, to);
  } });
  assert.deepEqual(await readStateFile(path), { new: true });
});

test('a file that another program holds briefly is still read', async () => {
  const path = join(await folder(), 'state.json'); await writeFile(path, '{"kept":true}');
  const codes = ['EBUSY', 'EPERM'];
  assert.deepEqual(await readStateFile(path, { async read(...args) {
    if (codes.length) throw locked(codes.shift());
    return readFile(...args);
  } }), { kept: true });
});

test('a write that cannot succeed keeps the old content and leaves no temporary file', async () => {
  const root = await folder(), path = join(root, 'state.json'); await writeFile(path, '{"old":true}');
  await assert.rejects(writeStateFile(path, '{}', { delays: [1], async move() { throw locked('EPERM'); } }), { code: 'EPERM' });
  let calls = 0;
  await assert.rejects(writeStateFile(path, '{}', { async move() { calls++; throw locked('ENOSPC'); } }), { code: 'ENOSPC' });
  assert.equal(calls, 1, 'only locks are retried');
  assert.deepEqual(await readdir(root), ['state.json']);
  assert.deepEqual(await readStateFile(path), { old: true });
});

test('missing files read as null and damaged ones are kept beside the original', async () => {
  const root = await folder(), path = join(root, 'state.json');
  assert.equal(await readStateFile(path), null);
  for (const damaged of ['', '{"tasks":', '\0\0\0\0', '[]', 'null']) {
    await writeFile(path, damaged);
    let kept; assert.equal(await readStateFile(path, { onDamaged(name) { kept = name; } }), null);
    assert.equal(await readFile(kept, 'utf8'), damaged);
    await assert.rejects(readFile(path), { code: 'ENOENT' });
    await new Promise(r => setTimeout(r, 2)); // the kept name carries the time
  }
});

const lines = async path => (await readFile(path, 'utf8')).split('\n').filter(Boolean).map(line => JSON.parse(line));

test('a save writes only the record that changed, and the last one counts', async () => {
  const path = join(await folder(), 'state.jsonl'), first = await openStateJournal(path);
  await first.save(Array.from({ length: 50 }, (_, n) => ['chat-' + n, { n, text: 'é\n'.repeat(100) }]));
  const { size } = await stat(path);
  await Promise.all([first.save([['chat-7', { n: 70 }]]), first.save([['chat-8', undefined]]), first.save([])]);
  assert.ok((await stat(path)).size - size < 60);
  const { entries } = await openStateJournal(path);
  assert.deepEqual([entries.size, entries.get('chat-7'), entries.has('chat-8'), entries.get('chat-9').text.length], [49, { n: 70 }, false, 200]);
  assert.deepEqual([...entries.keys()].slice(6, 8), ['chat-6', 'chat-7'], 'a changed record keeps its place');
});

test('a state file is written anew once replaced records fill it', async () => {
  const path = join(await folder(), 'state.jsonl'), journal = await openStateJournal(path, { room: 5000 });
  await journal.save([['kept', { from: 'the start' }]]);
  let most = 0;
  for (let n = 0; n < 200; n++) { await journal.save([['chat', { n, text: 'x'.repeat(200) }]]); most = Math.max(most, (await stat(path)).size); }
  assert.ok(most < 6500, String(most));
  assert.deepEqual([...(await openStateJournal(path)).entries].map(([key, value]) => [key, value.n ?? value.from]), [['kept', 'the start'], ['chat', 199]]);
});

test('a save that broke off is left out, and the next one does not touch it', async () => {
  const root = await folder(), path = join(root, 'state.jsonl');
  await (await openStateJournal(path)).save([['one', { n: 1 }], ['two', { n: 2 }]]);
  await appendFile(path, '["two",{"n":3');
  let told = 0; const journal = await openStateJournal(path, { onDamaged() { told++; } });
  await journal.save([]); // the file is whole again
  await journal.save([['three', { n: 3 }]]);
  assert.deepEqual([await lines(path), told, await readdir(root)], [[['one', { n: 1 }], ['two', { n: 2 }], ['three', { n: 3 }]], 0, ['state.jsonl']]);
  // A line in the middle was once saved: keep the file for inspection and say so.
  await writeFile(path, '["one",{"n":1}]\n\0\0\0\n["three",{"n":3}]\n');
  const after = await openStateJournal(path, { onDamaged() { told++; } });
  await after.save([]);
  assert.deepEqual([[...after.entries.keys()], told, (await readdir(root)).length, (await lines(path)).length], [['one', 'three'], 1, 2, 2]);
});

test('the whole-file form of an earlier version is taken over once', async () => {
  const profile = await folder(), root = join(profile, 'execution-tasks'); await mkdir(root);
  const old = { id: 'task-old', owner: 'learner', status: 'completed', prompt: 'Hello', session_id: 'session-1', interaction };
  await writeFile(join(root, 'tasks.json'), JSON.stringify({ schema: 2, tasks: { 'task-old': old, 'task-ran': { ...old, id: 'task-ran', status: 'running' } },
    cancellations: { 'task-stopped': { owner: 'learner', cancelled_at: 'then' } } }));
  for (let start = 0; start < 2; start++) {
    const tasks = await createExecutionTasks({ profile, workspaces: fakeHost(), pollMs: 2 });
    assert.deepEqual((await tasks.list('learner')).tasks.map(task => [task.id, task.status]), [['task-old', 'completed'], ['task-ran', 'interrupted']]);
    await tasks.close();
    assert.deepEqual(await readdir(root), ['tasks.jsonl']);
  }
  const { entries } = await openStateJournal(join(root, 'tasks.jsonl'));
  assert.deepEqual([entries.get('cancelled:task-stopped').owner, 'images' in entries.get('task-old').interaction, entries.get('task-ran').interaction.images.length], ['learner', false, 1]);
});

test('a damaged task or coverage file does not keep conversations from starting', async () => {
  const profile = await folder(), host = fakeHost();
  let tasks = await createExecutionTasks({ profile, workspaces: host, pollMs: 2 }); await tasks.close();
  await writeFile(join(profile, 'execution-tasks', 'tasks.jsonl'), '["task-1",{"own');
  await writeFile(join(profile, 'execution-tasks', 'tasks.json'), '{"schema":2,"tasks":{"task-1":{"own');
  tasks = await createExecutionTasks({ profile, workspaces: host, pollMs: 2 });
  try {
    assert.deepEqual((await tasks.list('learner')).tasks, []);
    const { task } = await tasks.create(request);
    await until(() => host.turns.length === 1); host.finish(task.session_id ?? 'session-1', 'completed');
    await until(async () => (await tasks.get(task.id, 'learner')).task.status === 'completed');
  } finally { await tasks.close(); }
  await createTaskLedger(profile).then(ledger => ledger.context('session-1'));
  const [name] = (await readdir(join(profile, 'source-ledgers')));
  if (name) {
    await writeFile(join(profile, 'source-ledgers', name), '{');
    await createTaskLedger(profile).then(ledger => ledger.context('session-1'));
  }
});

test('a completed task drops its images and context but still recognises its own tools', async () => {
  const profile = await folder(), host = fakeHost();
  const tasks = await createExecutionTasks({ profile, workspaces: host, pollMs: 2 });
  try {
    const { task } = await tasks.create(request);
    await until(() => host.turns.length === 1); host.finish('session-1', 'completed');
    await until(async () => (await tasks.get(task.id, 'learner')).task.status === 'completed');
    const saved = await until(async () => {
      const found = (await openStateJournal(join(profile, 'execution-tasks', 'tasks.jsonl'))).entries.get(task.id); return found?.status === 'completed' && found; });
    const kept = saved.interaction;
    for (const name of ['images', 'history', 'context', 'runtime_context', 'system_prompt']) assert.equal(name in kept, false, name);
    assert.ok(JSON.stringify(saved).length < 5000);
    assert.equal(host.turns[0].task_context.interaction.images.length, 1, 'the running turn kept its image');
    // A repeated admission and a late rebind still compare against the original.
    assert.equal((await tasks.create(request)).reused, true);
    await tasks.rebind(task.id, 'learner', { ...interaction, context_ref: 'context-2', tools: [...tools].reverse() });
    await assert.rejects(tasks.rebind(task.id, 'learner', { ...interaction, tools: tools.slice(1) }), { code: 'execution_tool_catalog_changed' });
    await assert.rejects(tasks.create({ ...request, interaction: { ...interaction, disabled_tools: [] } }), { code: 'execution_tool_catalog_changed' });
  } finally { await tasks.close(); }
});

test('after the Host restarts, a running task is resumable by itself and keeps its images', async () => {
  const profile = await folder(), host = fakeHost();
  const first = await createExecutionTasks({ profile, workspaces: host, pollMs: 2 });
  const { task } = await first.create(request);
  await until(async () => (await first.get(task.id, 'learner')).task.status === 'running');
  // The process ended without closing: a second one reads what was saved.
  const second = await createExecutionTasks({ profile, workspaces: host, pollMs: 2 });
  try {
    const { task: found } = await second.get(task.id, 'learner');
    assert.equal(found.status, 'interrupted');
    assert.deepEqual([found.error.code, found.error.retryable], ['execution_interrupted', true]);
    host.sessions.get('session-1').status = 'idle';
    await second.resume(task.id, 'learner', { ...interaction, context_ref: 'context-2' });
    await until(() => host.turns.length === 2);
    assert.equal(host.turns[1].task_context.interaction.images.length, 1);
    assert.equal('error' in (await second.get(task.id, 'learner')).task, false);
    host.finish('session-1', 'completed');
    await until(async () => (await second.get(task.id, 'learner')).task.status === 'completed');
  } finally { await second.close(); await first.close(); }
});
