/** The Host's state files: a locked, damaged or ever-growing file must not end
 * a conversation (ADR 0025). Synthetic data; no model or shell runs. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, readdir, rename, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { readStateFile, writeStateFile } from '../state_files.mjs';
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

test('a damaged task or coverage file does not keep conversations from starting', async () => {
  const profile = await folder(), host = fakeHost();
  let tasks = await createExecutionTasks({ profile, workspaces: host, pollMs: 2 }); await tasks.close();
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
    const saved = JSON.parse(await until(async () => {
      const text = await readFile(join(profile, 'execution-tasks', 'tasks.json'), 'utf8'); return text.includes('"completed"') && text; }));
    const kept = saved.tasks[task.id].interaction;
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
