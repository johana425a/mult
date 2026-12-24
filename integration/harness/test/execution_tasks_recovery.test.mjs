/** Journeys where a chat must keep going: Stop on a stuck Host, a turn that
 * failed on the learning side, and the next message after either. The Host
 * session is a small in-memory fake; no model, shell or network runs. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { createExecutionTasks, executionTaskRequest, TURN_FAILED_STOP } from '../execution_tasks.mjs';
import { BEFORE_QUESTION, questionSource, shareSent, withoutRepeatedTasks, withoutSuperseded } from '../superseded_context.mjs';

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
      if (!s) throw new Error('workspace_session_unknown');
      if (s.unreadable) throw s.unreadable;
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
    const messages = f.turns.map(({ payload }) => {
      const context = payload.task_context.interaction.runtime_context;
      const content = [{ type: 'text', text: payload.text }];
      if (context) content.unshift({ type: 'text', text: context + BEFORE_QUESTION });
      return { role: 'user', source: questionSource(payload), content };
    });
    const sent = withoutRepeatedTasks(withoutSuperseded(messages));
    const lastText = row => row.content.at(-1).text;
    const size = row => row.content.reduce((total, block) => total + block.text.length, 0);
    assert.equal(sent[0], messages[0]);
    assert.equal(sent.filter(row => lastText(row).includes('Build the notes')).length, 1);
    assert.match(lastText(sent.at(-1)), /<unfinished_answer>\nFirst, the membrane is\n<\/unfinished_answer>/);
    assert.ok(sent.slice(1).every(row => lastText(row).includes('Avoid repeating writes')));
    assert.equal(shareSent(messages).at(-1), size(sent.at(-1)) / size(messages.at(-1)));
    assert.equal(withoutRepeatedTasks(messages.slice(2))[0], messages[2], 'the first surviving retry keeps its original task');
    for (const turn of f.turns.slice(2)) {
      assert.match(turn.payload.text, /<unfinished_answer>\nFirst, the membrane is\n<\/unfinished_answer>/);
      assert.match(turn.payload.text, /Original task:\nBuild the notes$/);
    }
  } finally { await f.tasks.close(); }
});

test('a message that reached the longest length of the model is gone on with, not written again', async () => {
  const f = await fixture();
  try {
    const { task } = await f.tasks.create({ ...f.request, task_key: 'long' });
    const ends = async (count, outcome, text) => {
      await until(() => f.turns.length === count, 'turn ' + count);
      f.workspaces.finish(f.turns[count - 1].id, outcome, text);
      return until(async () => { const now = (await f.tasks.get(task.id, 'learner')).task; return now.status !== 'running' && now; }, 'end ' + count);
    };
    const cut = await ends(1, 'max-tokens', 'First, the membrane');
    assert.deepEqual([cut.status, cut.error.code, cut.cut], ['failed', 'MODEL_OUTPUT_LIMIT', undefined]);
    await f.tasks.resume(task.id, 'learner');
    await ends(2, 'error', ''); // The connection breaks before the model writes anything.
    await f.tasks.resume(task.id, 'learner');
    await ends(3, 'error', 'is made of lipids.');
    await f.tasks.resume(task.id, 'learner');
    await until(() => f.turns.length === 4);
    const texts = f.turns.map(turn => turn.payload.text);
    for (const text of texts.slice(1, 3)) {
      assert.match(text, /attached directly to its last character.*A tool call that was not complete is lost/s);
      assert.match(text, /Original task:\nBuild the notes$/);
    }
    assert.doesNotMatch(texts[3], /attached directly/, 'a whole message came after the cut one');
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

// ADR 0108. DeepTutor keeps the conversation; the Host's record of it can be
// set aside by a move or damaged on the disk.
const childOf = (turn, parent) => ({ turn, path: 'p-' + turn, ...(parent ? { parent_turn: parent, parent_path: 'p-' + parent } : {}) });
async function converse(f, turn, parent, { finish = true, ...extra } = {}) {
  const before = f.turns.length;
  const { task } = await f.tasks.create({ ...f.request, task_key: turn, text: 'question ' + turn,
    interaction: { surface: 'chat', runtime_context: 'NOW', native_branch: childOf(turn, parent), ...extra } });
  const ended = await until(async () => {
    const t = (await f.tasks.get(task.id, 'learner').catch(() => ({ task: {} }))).task;
    return (f.turns.length > before || t.status === 'failed') && { ...t, id: task.id };
  }, 'turn ' + turn);
  if (f.turns.length === before) return { task: ended };
  const call = f.turns.at(-1);
  if (finish) {
    f.workspaces.finish(call.id);
    await until(async () => (await f.tasks.get(task.id, 'learner')).task.status === 'completed', 'end of ' + turn);
  }
  return { task: ended, session: call.id, text: call.payload.text, context: call.payload.task_context.interaction.runtime_context };
}
const said = JSON.stringify([{ role: 'user', content: 'Answer in 60 characters.' }, { role: 'assistant', content: 'Yes.' }]);

test('a conversation whose stored session is gone goes on from what the learner sees', async () => {
  for (const lose of [f => f.sessions.clear(),
    f => { f.sessions.get('session-1').unreadable = Object.assign(new Error('session "session-1": stored log is corrupt'), { name: 'SessionPersistenceCorruptionError' }); }]) {
    const f = await fixture();
    try {
      const first = await converse(f, 't1');
      lose(f);
      f.sessions.set('session-0', { events: [], status: 'idle' }); // another conversation, never touched
      const second = await converse(f, 't2', 't1', { history: said, history_summary: 'OLDER' });
      assert.notEqual(second.session, first.session);
      assert.match(second.context, /Visible conversation before[^]*Answer in 60 characters\.[^]*Summary of the conversation before those messages:\nOLDER\n\nNOW$/);
      assert.equal(second.text, 'question t2');
      // The new session is the conversation's own from now on.
      const third = await converse(f, 't3', 't2', { history: said, history_summary: 'OLDER' });
      assert.equal(third.session, second.session);
      assert.equal(third.context, 'NOW', 'nothing is told twice');
    } finally { await f.tasks.close(); }
  }
});

test('the summary meant for the lost session is not told twice', async () => {
  const f = await fixture();
  try {
    const rows = JSON.stringify(Array.from({ length: 60 }, (_, n) => ({ role: n % 2 ? 'assistant' : 'user', content: `row-${n} ` + 'x'.repeat(900) })));
    const position = { learner_messages: 40, summarised: 10 };
    await converse(f, 't1', null, { history: rows, history_summary: 'SUMMARY-A', history_position: position });
    f.sessions.clear();
    f.sessions.set('session-0', { events: [], status: 'idle' });
    const next = await converse(f, 't2', 't1', { history: rows, history_summary: 'SUMMARY-B', history_position: position });
    assert.equal(next.context.split('SUMMARY-B').length, 2, next.context.slice(0, 200));
    assert.match(next.context, /row-59[^]*SUMMARY-B\n\nNOW$/);
    assert.doesNotMatch(next.context, /has not seen in full/);
    // What this seed left out still reaches the new session later.
    const later = await converse(f, 't3', 't2', { history: rows, history_summary: 'SUMMARY-C', history_position: { learner_messages: 42, summarised: 30 } });
    assert.match(later.context, /has not seen in full:\nSUMMARY-C\n\nNOW$/);
  } finally { await f.tasks.close(); }
});

test('Continue finishes a task whose stored session is gone', async () => {
  const f = await fixture();
  try {
    await converse(f, 't1');
    const second = await converse(f, 't2', 't1', { history: said, finish: false });
    const running = await until(async () => { const t = (await f.tasks.get(second.task.id, 'learner')).task; return t.status === 'running' && t; });
    await f.tasks.cancel(running.id, 'learner', { stop_reason: TURN_FAILED_STOP, run_id: running.run_id });
    f.sessions.clear();
    f.sessions.set('session-0', { events: [], status: 'idle' });
    await f.tasks.resume(running.id, 'learner');
    await until(() => f.turns.length === 3, 'the resumed turn');
    const { id, payload } = f.turns.at(-1);
    assert.notEqual(id, running.session_id);
    assert.match(payload.text, /Resume the previous task[^]*question t2/);
    assert.match(payload.task_context.interaction.runtime_context, /Answer in 60 characters\.[^]*NOW$/);
    // It is lost once more: the visible conversation is still told only once.
    const again = await until(async () => { const t = (await f.tasks.get(running.id, 'learner')).task; return t.status === 'running' && t; });
    await f.tasks.cancel(again.id, 'learner', { stop_reason: TURN_FAILED_STOP, run_id: again.run_id });
    f.sessions.clear();
    f.sessions.set('session-0', { events: [], status: 'idle' }); f.sessions.set('session-00', { events: [], status: 'idle' });
    await f.tasks.resume(running.id, 'learner');
    await until(() => f.turns.length === 4, 'the turn resumed again');
    assert.equal(f.turns.at(-1).payload.task_context.interaction.runtime_context.split('Answer in 60 characters').length, 2);
  } finally { await f.tasks.close(); }
});

test('a session that is only in use, a workspace that is away and pages without a conversation keep their session', async () => {
  const f = await fixture();
  try {
    const first = await converse(f, 't1');
    const lost = f.sessions.get(first.session);
    lost.unreadable = Object.assign(new Error('session "session-1" is already owned by an active write handle'), { name: 'SessionAlreadyOwnedError' });
    const busy = await converse(f, 't2', 't1', { history: said });
    assert.equal(busy.task.status, 'failed');
    assert.equal(f.sessions.size, 1, 'no second session beside a whole one');
    // The folder of the workspace is on a drive that is not connected.
    f.sessions.delete(first.session);
    const create = f.workspaces.createSession;
    f.workspaces.createSession = async () => { throw Object.assign(new Error('ENOENT: no such file or directory'), { code: 'ENOENT' }); };
    const { task } = await f.tasks.create({ ...f.request, conversation_id: 'conversation-2', task_key: 'other', continuation_task_id: first.task.id,
      interaction: { surface: 'chat', history: said, native_branch: childOf('t9') } });
    const away = await until(async () => (await f.tasks.list('learner')).tasks.find(t => t.id === task.id && t.status === 'failed'));
    assert.equal(away.error_code, 'ENOENT');
    assert.equal(away.session_id, first.session, 'the session is found again when the drive is back');
    f.workspaces.createSession = create;
    // A page that sends no conversation has nothing to begin a new session from.
    const { task: plain } = await f.tasks.create({ ...f.request, conversation_id: 'conversation-3', task_key: 'plain', continuation_task_id: first.task.id });
    const failed = await until(async () => (await f.tasks.list('learner')).tasks.find(t => t.id === plain.id && t.status === 'failed'));
    assert.match(failed.error.message, /workspace_session_unknown/);
  } finally { await f.tasks.close(); }
});
