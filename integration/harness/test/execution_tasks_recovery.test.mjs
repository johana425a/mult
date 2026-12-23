/** Journeys where a chat must keep going: Stop on a stuck Host, a turn that
 * failed on the learning side, and the next message after either. The Host
 * session is a small in-memory fake; no model, shell or network runs. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { createExecutionTasks, executionTaskRequest, TURN_FAILED_STOP } from '../execution_tasks.mjs';

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(fn, label = 'condition') {
  for (let n = 0; n < 400; n++) { const value = await fn(); if (value) return value; await delay(10); }
  throw new Error('test_timeout: ' + label);
}

/** A Host whose sessions can be made to ignore Stop (never go idle). */
async function fixture({ stuck = false, hangCancel = false, cancelGraceMs = 120 } = {}) {
  const profile = await mkdtemp(join(process.env.DEEPSTEAM_HARNESS_TEST_ROOT || tmpdir(), 'task-recovery-'));
  const sessions = new Map(), turns = [], cancels = [];
  const workspaces = {
    async createSession() { const id = 'session-' + (sessions.size + 1); sessions.set(id, { events: [], status: 'idle' }); return { session: { id } }; },
    gate: null, // when set, the next events() call waits on it (a slow Host read)
    async events(id, { after_seq = -1 } = {}) {
      if (workspaces.gate) { const wait = workspaces.gate; workspaces.gate = null; await wait; }
      const s = sessions.get(id);
      return { session: { status: s.status }, events: s.events.filter(e => e.seq > after_seq), next_seq: s.events.length - 1 };
    },
    async turn(id, payload) {
      const s = sessions.get(id);
      if (s.status === 'running') throw Object.assign(new Error('session_busy'), { code: 'session_busy' });
      s.status = 'running'; s.run_id = 'run-' + (turns.length + 1);
      turns.push({ id, payload, run_id: s.run_id });
      return { run_id: s.run_id, resolved_model: payload.llm_selection };
    },
    async cancel(id, options) {
      cancels.push({ id, options });
      if (hangCancel) return new Promise(() => {});
      if (!stuck) workspaces.finish(id, 'aborted');
    },
    finish(id, outcome = 'completed', text = 'done') {
      const s = sessions.get(id);
      s.events.push({ seq: s.events.length, run_id: s.run_id, type: 'assistant/message', text });
      s.events.push({ seq: s.events.length, run_id: s.run_id, type: 'turn/end', outcome });
      s.status = 'idle';
    },
  };
  const tasks = await createExecutionTasks({ profile, workspaces, pollMs: 5, cancelGraceMs });
  const request = { owner: 'learner', source: 'chat', workspace_id: 'ws-one', surface: 'chat',
    conversation_id: 'conversation-1', text: 'Build the notes', llm_selection: { model_id: 'm', profile_id: 'p' } };
  const running = async key => {
    const { task } = await tasks.create({ ...request, task_key: key });
    return until(async () => { const t = (await tasks.get(task.id, 'learner')).task; return t.status === 'running' && t; }, 'running ' + key);
  };
  return { tasks, workspaces, sessions, turns, cancels, request, running, profile };
}

test('Stop on a Host that never goes idle frees the conversation within the grace', async () => {
  const f = await fixture({ stuck: true, hangCancel: true });
  try {
    const first = await f.running('one');
    const started = Date.now();
    const stopped = await f.tasks.cancel(first.id, 'learner');
    assert.equal(stopped.task.status, 'cancelled');
    assert.ok(Date.now() - started < 2000, 'Stop must not wait for a stuck Host');
    // The next message in the same conversation is admitted, not busy.
    f.sessions.get(first.session_id).status = 'idle'; // the stuck run finally ends later
    const { task: next } = await f.tasks.create({ ...f.request, task_key: 'two' });
    assert.notEqual(next.status, 'cancelled');
    // A late driver failure never rewrites the outcome the learner saw.
    await delay(200);
    assert.equal((await f.tasks.get(first.id, 'learner')).task.status, 'cancelled');
  } finally { await f.tasks.close(); }
});

test('a repeated Stop while the first is still settling shares one teardown', async () => {
  const f = await fixture({ stuck: true });
  try {
    const first = await f.running('one');
    const [a, b] = await Promise.all([f.tasks.cancel(first.id, 'learner'), f.tasks.cancel(first.id, 'learner')]);
    assert.equal(a.task.status, 'cancelled'); assert.equal(b.task.status, 'cancelled');
    assert.equal(f.cancels.length, 1);
  } finally { await f.tasks.close(); }
});

test('a turn that failed on the learning side ends resumable, keeps its session and never blocks the next message', async () => {
  const f = await fixture();
  try {
    const first = await f.running('one');
    const outcome = await f.tasks.cancel(first.id, 'learner', { stop_reason: TURN_FAILED_STOP, run_id: first.run_id });
    assert.equal(outcome.task.status, 'failed');
    assert.equal(outcome.task.error.retryable, true);
    assert.equal(outcome.task.error_code, 'execution_turn_failed');
    assert.equal(outcome.task.cancel_requested_at, undefined, 'a bridge failure is not the learner cancelling');
    // Continue resumes the same task in the same Host session (tool results kept).
    const resumed = await f.tasks.resume(first.id, 'learner');
    assert.equal(resumed.reused, false);
    await until(() => f.turns.length === 2, 'resume admitted');
    assert.equal(f.turns[1].id, first.session_id);
    assert.match(f.turns[1].payload.text, /Resume the previous task/);
    f.workspaces.finish(first.session_id);
    const done = await until(async () => { const t = (await f.tasks.get(first.id, 'learner')).task; return t.status === 'completed' && t; });
    assert.equal(done.stop_failure, undefined);
  } finally { await f.tasks.close(); }
});

test('Continue below an answer that broke off tells the model what the page already shows', async () => {
  const f = await fixture();
  try {
    const request = (turn, parent, rows = []) => ({ surface: 'chat', context_ref: 'ref-' + turn, tools: [],
      binding_identity: { owner: 'learner', workspace: 'native-one', conversation: 'conversation-1' }, history: JSON.stringify(rows),
      native_branch: { turn, path: 'p-' + turn, ...(parent ? { parent_turn: parent, parent_path: 'p-' + parent } : {}) } });
    const before = [{ role: 'user', content: 'Hello' }, { role: 'assistant', content: 'EARLIER ANSWER' }];
    const { task: first } = await f.tasks.create({ ...f.request, native_workspace_id: 'native-one', task_key: 'one', interaction: request('t1', null, before) });
    const fail = async count => {
      await until(() => f.turns.length === count, 'turn ' + count);
      f.workspaces.finish(f.turns[count - 1].id, 'error');
      await until(async () => (await f.tasks.get(first.id, 'learner')).task.status === 'failed', 'failed ' + count);
    };
    await fail(1);
    // The same turn tries again: the page takes the broken text back, so the
    // whole answer is wanted, and an earlier answer is not an unfinished one.
    await f.tasks.resume(first.id, 'learner', request('t1', null, before));
    await fail(2);
    assert.doesNotMatch(f.turns[1].payload.text, /unfinished_answer|EARLIER/);
    // The learner presses Continue, and the first try of that turn fails too.
    const shown = [...before, { role: 'user', content: 'Build the notes' }, { role: 'assistant', content: 'First, the membrane is' }];
    const next = request('t2', 't1', shown);
    const { task } = await f.tasks.resume(first.id, 'learner', next);
    assert.equal(task.unfinished_answer, undefined, 'the text is not part of the public task');
    await fail(3);
    await f.tasks.resume(first.id, 'learner', next);
    await until(() => f.turns.length === 4);
    for (const turn of f.turns.slice(2)) {
      assert.match(turn.payload.text, /<unfinished_answer>\nFirst, the membrane is\n<\/unfinished_answer>/);
      assert.match(turn.payload.text, /Original task:\nBuild the notes$/);
    }
  } finally { await f.tasks.close(); }
});

test('a very long unfinished answer reaches the model with its beginning, its end and the size of the gap', async () => {
  const f = await fixture();
  try {
    const request = (turn, parent, history) => ({ surface: 'chat', context_ref: turn, tools: [], history,
      binding_identity: { owner: 'learner', workspace: 'native-one', conversation: 'conversation-1' },
      native_branch: { turn, path: turn, ...(parent ? { parent_turn: parent, parent_path: parent } : {}) } });
    const { task } = await f.tasks.create({ ...f.request, native_workspace_id: 'native-one', task_key: 'one', interaction: request('t1', null, '[]') });
    await until(() => f.turns.length === 1); f.workspaces.finish(f.turns[0].id, 'error');
    await until(async () => (await f.tasks.get(task.id, 'learner')).task.status === 'failed');
    const content = 'START' + 'x'.repeat(20000) + 'END';
    await f.tasks.resume(task.id, 'learner', request('t2', 't1', JSON.stringify([{ role: 'assistant', content }])));
    await until(() => f.turns.length === 2);
    const { text } = f.turns[1].payload;
    assert.match(text, /START/); assert.match(text, /END\n<\/unfinished_answer>/);
    assert.match(text, /\[\.\.\. 8008 characters left out here \.\.\.\]/);
  } finally { await f.tasks.close(); }
});

test('after a failed turn the learner can simply send a new message', async () => {
  const f = await fixture();
  try {
    const first = await f.running('one');
    await f.tasks.cancel(first.id, 'learner', { stop_reason: TURN_FAILED_STOP, run_id: first.run_id });
    const next = await f.running('two');
    assert.notEqual(next.id, first.id);
  } finally { await f.tasks.close(); }
});

test('a failure stop for an older run is ignored, and the learner Stop wins over a failure stop', async () => {
  const f = await fixture({ stuck: true });
  try {
    const first = await f.running('one');
    const stale = await f.tasks.cancel(first.id, 'learner', { stop_reason: TURN_FAILED_STOP, run_id: 'run-old' });
    assert.equal(stale.stale, true);
    assert.equal(stale.task.status, 'running');
    const failing = f.tasks.cancel(first.id, 'learner', { stop_reason: TURN_FAILED_STOP, run_id: first.run_id });
    await delay(10);
    const user = await f.tasks.cancel(first.id, 'learner');
    await failing;
    assert.equal(user.task.status, 'cancelled');
    assert.equal((await f.tasks.get(first.id, 'learner')).task.status, 'cancelled');
    await assert.rejects(f.tasks.resume(first.id, 'learner'), { code: 'execution_task_cancelled' });
  } finally { await f.tasks.close(); }
});

test('a failure stop that was interrupted by a restart comes back resumable, not cancelled', async () => {
  const f = await fixture({ stuck: true, hangCancel: true, cancelGraceMs: 5000 });
  const first = await f.running('one');
  void f.tasks.cancel(first.id, 'learner', { stop_reason: TURN_FAILED_STOP, run_id: first.run_id });
  await delay(30);
  await Promise.race([f.tasks.close(), delay(300)]);
  const again = await createExecutionTasks({ profile: f.profile, workspaces: f.workspaces, pollMs: 5 });
  try {
    const task = (await again.get(first.id, 'learner')).task;
    assert.equal(task.status, 'failed');
    assert.equal(task.error.retryable, true);
  } finally { await again.close(); }
});

test('HTTP cancel carries the failure stop; any other body is a plain Stop', async () => {
  const f = await fixture();
  try {
    const first = await f.running('one');
    const path = '/execution-tasks/' + first.id + '/cancel';
    const reply = await executionTaskRequest(f.tasks, 'POST', path, new URLSearchParams(),
      { owner: 'learner', interaction: { stop_reason: TURN_FAILED_STOP, run_id: first.run_id } });
    assert.equal(reply.task.status, 'failed');
    const second = await f.running('two');
    const plain = await executionTaskRequest(f.tasks, 'POST', '/execution-tasks/' + second.id + '/cancel',
      new URLSearchParams(), { owner: 'learner', interaction: { stop_reason: 'something_else' } });
    assert.equal(plain.task.status, 'cancelled');
  } finally { await f.tasks.close(); }
});

test('the next message after a passing failure keeps the same Host session; a refused request starts fresh', async () => {
  const f = await fixture();
  try {
    const branch = (turn, parent) => ({ interaction: { native_branch: { turn, path: 'p-' + turn,
      ...(parent ? { parent_turn: parent, parent_path: 'p-' + parent } : {}) } } });
    const { task: first } = await f.tasks.create({ ...f.request, task_key: 'one', ...branch('t1') });
    const running = await until(async () => { const t = (await f.tasks.get(first.id, 'learner')).task; return t.status === 'running' && t; });
    await f.tasks.cancel(first.id, 'learner', { stop_reason: TURN_FAILED_STOP, run_id: running.run_id });
    const { task: second } = await f.tasks.create({ ...f.request, task_key: 'two', ...branch('t2', 't1') });
    assert.equal(second.session_id, running.session_id, 'tool results of the failed turn stay in context');
    await until(() => f.turns.length === 2);
    f.workspaces.finish(running.session_id, 'max-tokens');
    const refused = await until(async () => { const t = (await f.tasks.get(second.id, 'learner')).task; return t.status === 'failed' && t; });
    assert.equal(refused.error.retryable, false);
    const { task: third } = await f.tasks.create({ ...f.request, task_key: 'three', ...branch('t3', 't2') });
    assert.equal(third.session_id ?? null, null, 'a refused request gets a fresh session');
  } finally { await f.tasks.close(); }
});

test('Continue after a Stop that gave up waiting: the old driver cannot cancel the resumed run', async () => {
  const f = await fixture({ stuck: true });
  try {
    const first = await f.running('one');
    // The next Host read hangs, as on a slow or stuck Host.
    let fail; const slow = new Promise((_, reject) => { fail = reject; }); slow.catch(() => {});
    f.workspaces.gate = slow;
    await until(() => f.workspaces.gate === null, 'driver inside the slow read');
    const outcome = await f.tasks.cancel(first.id, 'learner', { stop_reason: TURN_FAILED_STOP, run_id: first.run_id });
    assert.equal(outcome.task.status, 'failed', 'Stop gave up waiting and closed the task locally');
    // The stuck run ends on the Host; the learner presses Continue.
    f.sessions.get(first.session_id).status = 'idle';
    const resumed = await f.tasks.resume(first.id, 'learner');
    assert.equal(resumed.reused, false);
    await until(() => f.turns.length === 2, 'resumed turn admitted');
    const running = await until(async () => { const t = (await f.tasks.get(first.id, 'learner')).task; return t.status === 'running' && t; });
    assert.equal(running.run_id, 'run-2');
    // The old driver's slow read finally fails.
    fail(Object.assign(new Error('host read timed out'), { code: 'host_timeout' }));
    await delay(60);
    const during = (await f.tasks.get(first.id, 'learner')).task;
    assert.equal(during.status, 'running', 'the resumed run is not cancelled by the old driver');
    assert.equal(during.run_id, 'run-2');
    assert.equal(during.end_seq, undefined, 'the old driver does not rewrite the new run bounds');
    f.workspaces.finish(first.session_id, 'completed', 'resumed answer');
    const done = await until(async () => { const t = (await f.tasks.get(first.id, 'learner')).task; return t.status === 'completed' && t; }, 'resumed run completes');
    assert.equal(done.result, 'resumed answer');
    assert.equal(done.error, undefined);
    await delay(60);
    assert.equal((await f.tasks.get(first.id, 'learner')).task.status, 'completed');
  } finally { await f.tasks.close(); }
});
