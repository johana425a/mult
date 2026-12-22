/** Offline regression against the shipped in-process job registry. Producers
 * are deferred promises. No shell, model, network, service or desktop runs. */
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { registerHooks } from 'node:module';
import { test } from 'node:test';
import { setTimeout as delay } from 'node:timers/promises';
import { runInNewContext } from 'node:vm';
import { Context, Service } from '../runtime/harness/node_modules/@deepseek-ai/cordis/lib/index.js';
import { LocalJobRegistry } from '../runtime/harness/node_modules/@deepseek-ai/dsh-jobs-local/lib/index.js';
import * as JobsTools from '../runtime/harness/node_modules/@deepseek-ai/dsh-tool-jobs/lib/index.js';

const session = 'workspace-main';
const other = 'workspace-other';
const child = 'child-agent';
const files = new URL('../runtime/harness/', import.meta.url);
const source = await readFile(new URL('workspaces.mjs', files), 'utf8');
const { createWorkspaceJobs } = await import(new URL('workspace_jobs.mjs', files));
const { workspaceRequest } = await import(new URL('workspace_http.mjs', files));
const taskURL = new URL('execution_tasks.mjs', files);
const hooks = registerHooks({
  resolve(name, context, next) {
    if (context.parentURL === taskURL.href && ['node:fs/promises', './state_files.mjs'].includes(name)) {
      // Exercise the admission and polling controller with a clean store.
      const fake = 'export async function mkdir(){}; export async function readStateFile(){return null}; ' +
        'export async function writeStateFile(){};';
      return { shortCircuit: true, url: 'data:text/javascript,' + encodeURIComponent(fake) };
    }
    return next(name, context);
  },
});
const { createExecutionTasks } = await import(taskURL);
hooks.deregister();

// Exercise the actual adapter methods without mounting its terminal plugins.
function method(start, end) {
  const a = source.indexOf(start);
  const b = source.indexOf(end, a);
  assert(a !== -1 && b > a, 'Review workspace fixture after a method change: ' + start);
  return source.slice(a, b);
}
const methods = [
  method('function textContent(', '\n'),
  method('function visibleAssistantText(', 'export function settlementProjection('),
  method('function settlementProjection(', 'function jsonArgs('),
  method('function descendantAgents(', 'function member('),
  method('function ledgerId(', 'async function checkedRoot('),
  method('const workspaceJobs = createWorkspaceJobs(', '\n'),
  method('const wakeStops = ', 'async function configureRoute('),
  '({ workspaceJobs,',
  method('jobs(filters)', 'questionBinding('),
  method('async cancel(sessionId', 'async approve(input)'),
  '})',
].join('\n');

async function fixture(t) {
  const ctx = new Context();
  const states = {
    [session]: { runs: [] }, [other]: { runs: [] }, [child]: { parent_session: session },
  };
  const log = [], kills = [], notices = [], operations = new Map(), tools = new Map();
  function admit(id, run_id, task_id = null) {
    const current = Object.assign(new AbortController(), { run_id, task_id });
    operations.set(id, current);
    states[id].runs.push({ run_id, start_seq: log.length });
    return current;
  }
  const append = (type, data) => log.push({ seq: log.length, run_id: states[session].runs.at(-1)?.run_id, type, ...data });
  const agents = [session, child, other].map(id => ({
    id, ctx, status: 'idle',
    inject(message) { notices.push({ id, message }); },
    session: { header: {}, get seq() { return log.length; }, snapshotEvents: () => log.slice() },
    cancel() {
      if (id === session && this.status !== 'idle') append('turn/end', { outcome: 'user' });
      this.status = 'idle';
    },
  }));
  class FakeAgents extends Service {
    constructor(scope) { super(scope, 'agents'); }
    get(id) { return agents.find(a => a.id === id); }
    list() { return agents; }
  }
  await ctx.plugin(FakeAgents);
  await ctx.plugin(LocalJobRegistry);
  class FakeTools extends Service {
    constructor(scope) { super(scope, 'tools'); }
    register(tool) { tools.set(tool.name, tool); }
  }
  class FakePrompt extends Service {
    constructor(scope) { super(scope, 'systemPrompt'); }
    section() {}
    getSectionOrder() { return 1; }
  }
  await ctx.plugin(FakeTools);
  await ctx.plugin(FakePrompt);
  t.after(() => ctx.fiber.dispose());
  const adapter = runInNewContext(methods, {
    ctx, randomUUID, modelStates: states, createWorkspaceJobs, operations, pending: new Map(), options: {},
    busy: new Set(), liveResponses: new Map(), accessLevel: () => 'workspace',
    accessSettings: { default_access:'workspace' },
    obtain: async id => ctx.agents.get(id), publicWorkspace: () => true,
    member: id => ({ id: id === other ? 'second' : 'first', path: 'memory' }),
    normalizeEvent: event => event,
  });
  await ctx.plugin(adapter.workspaceJobs.modelTools(JobsTools), { completionDelivery: 'quiet' });
  async function tool(name, args = {}, id = session) {
    return tools.get(name).execute(args, { agent: ctx.agents.get(id), arguments: args, name });
  }
  function start(label, owner = session) {
    const done = Promise.withResolvers();
    let producer;
    const id = ctx.jobs.start({
      kind: 'pwsh', label, owner: owner === null ? undefined : owner,
      run(handle) {
        producer = handle;
        return { done: done.promise, cancel() { kills.push(label); done.resolve({ status: 'killed' }); } };
      },
    });
    return {
      id, producer,
      output: () => ctx.jobs.read(id, owner),
      finish: async outcome => { done.resolve(outcome); await ctx.jobs.wait(id, 1000, owner); },
      finishDetached: async outcome => { done.resolve(outcome); await delay(0); },
      remove: () => ctx.jobs.remove(id, owner),
    };
  }
  async function api(path, body) {
    const [url, query] = path.split('?');
    const reply = await workspaceRequest(adapter, body ? 'POST' : 'GET', url, new URLSearchParams(query), body);
    return reply.value;
  }
  return { api, ctx, adapter, start, states, append, kills, notices, operations, admit, tool };
}

test('A task can finish while its jobs remain visible. Cancelling B only stops its run.', async t => {
  const f = await fixture(t);
  const { adapter, api, start, states, append } = f;
  adapter.createSession = async () => ({ session: { id: session } });
  adapter.turn = async (id, input) => {
    assert.equal(id, session);
    const run_id = 'run-' + input.text;
    states[id].task_context = input.task_context;
    f.admit(id, run_id, input.task_context.task_id);
    const agent = f.ctx.agents.get(id);
    agent.status = 'running';
    append('turn/start');
    start(input.text);
    start(input.text + '-child', child);
    if (input.text === 'A') {
      append('turn/end', { outcome: 'completed' });
      agent.status = 'idle';
    }
    return { run_id };
  };
  const tasks = await createExecutionTasks({ workspaces: adapter, pollMs: 2, profile: 'memory' });
  try {
    async function create(text, status) {
      const { task } = await tasks.create({
        task_key: text, text, owner: 'owner', workspace_id: 'first', conversation_id: 'chat',
        source: 'deeptutor-chat', surface: 'deeptutor-chat',
        interaction: { native_branch: { turn: text, path: 'path-' + text, parent_turn: 'A', parent_path: 'path-A' } },
      });
      for (let i = 0; i < 200; i++) {
        const view = await tasks.get(task.id, 'owner');
        if (view.task.status === status) return view;
        await delay(5);
      }
      assert.fail('Timed out waiting for ' + status);
    }
    const a = await create('A', 'completed');
    assert.equal(a.active_job_count, 2);
    const b = await create('B', 'running');
    assert.equal(b.active_job_count, 2);
    assert.equal(b.task.session_id, a.task.session_id);
    assert.equal((await api('/jobs?task_id=' + a.task.id)).active_count, 2);
    assert.equal((await api('/jobs?task_id=' + b.task.id + '&run_id=run-A')).active_count, 0);
    assert.equal((await adapter.cancel(session, {task_id: a.task.id})).stale, true);
    await tasks.cancel(b.task.id, 'owner');
    assert.deepEqual(f.kills.sort(), ['B', 'B-child']);
    const history = await tasks.get(a.task.id, 'owner', a.next_seq);
    assert.equal(history.active_job_count, 2);
    assert(history.jobs.every(job => job.task_id === a.task.id && job.run_id === 'run-A'));
    assert.equal(history.jobs.filter(job => job.is_child).length, 1);
    const job = history.jobs.find(job => job.is_child);
    const reply = await api('/jobs/' + job.id + '/cancel', { session_id: session });
    assert(['stopping', 'killed'].includes(reply.job.status));
    await api('/jobs/' + job.id + '/cancel', { session_id: session });
    assert.deepEqual(f.kills.sort(), ['A-child', 'B', 'B-child']);
    assert.equal((await tasks.get(a.task.id, 'owner')).active_job_count, 1);
  } finally { await tasks.close(); }
});

test('Direct workspace run stops, stale replies, unowned jobs and session stops are distinct', async t => {
  const { api, start, admit, kills } = await fixture(t);
  admit(session, 'old');
  start('old');
  start('old-child', child);
  start('other', other);
  start('unowned', null);
  admit(session, 'new');
  start('new');
  start('new-child', child);
  const list = await api('/jobs');
  assert.equal(list.active_count, 5);
  assert.equal((await api('/jobs?session_id=' + other)).active_count, 1);
  const events = await api('/sessions/' + session + '/events?after_seq=999');
  assert.equal(events.session.run_id, 'new');
  assert.equal(events.active_job_count, 4);
  assert.equal(events.events.length, 0);
  assert(events.jobs.every(j => j.task_id === null && j.session_id === session));
  const path = '/sessions/' + session + '/cancel';
  assert((await api(path, {run_id: 'old'})).stale);
  assert.deepEqual(kills, []);
  await api(path, {run_id: 'new'});
  assert.deepEqual(kills.sort(), ['new', 'new-child']);
  await api(path, {});
  assert.deepEqual(kills.sort(), ['new', 'new-child', 'old', 'old-child']);
});

test('Job filters and cancel reject stale or mismatched identities', async t => {
  const { api, start, kills } = await fixture(t);
  start('one');
  const job = (await api('/jobs')).jobs[0];
  const path = '/jobs/' + job.id + '/cancel';
  await assert.rejects(api(path, {session_id: other}), { code: 'workspace_job_missing' });
  await assert.rejects(api('/jobs/' + job.job_id + '/cancel', {session_id: session}), { code: 'workspace_job_missing' });
  await assert.rejects(api(path, {session_id: session, command: 'unknown'}), { code: 'INVALID_FIELDS' });
  await assert.rejects(api(path, {}), { code: 'INVALID_IDENTITY' });
  await assert.rejects(api('/jobs?session_id=x&session_id=y'), { code: 'INVALID_FIELDS' });
  await assert.rejects(api('/jobs?session_id='), { code: 'INVALID_IDENTITY' });
  await assert.rejects(api('/jobs?task=a'), { code: 'INVALID_FIELDS' });
  await assert.rejects(api('/sessions/' + session + '/cancel', {run_id: null}), { code: 'INVALID_IDENTITY' });
  assert.deepEqual(kills, []);
});

// Jobs belong to their conversation (session): a later turn may list, read and
// stop a job an earlier turn of the same agent started, and that job's quiet
// completion notice reaches the current turn. Other sessions, other owners
// (subagents, the ownerless bucket) and a stopped turn see nothing.
test('Official job tools only allow the exact owner in its own session, including quiet notices', async t => {
  const { api, admit, start, tool, notices, kills } = await fixture(t);
  admit(session, 'old', 'task-A');
  const old = start('old-private');
  old.producer.append('old unread output');
  admit(other, 'current', 'task-B');
  const foreign = start('other', other);
  const unowned = start('shared', null);
  const operation = admit(session, 'current', 'task-B');
  const mine = start('my own job');
  const delegated = start('child work', child);
  const visible = async id => (await tool('job_list', {}, id)).map(job => job.id);
  assert.deepEqual((await visible(session)).sort(), [old.id, mine.id].sort());
  assert.deepEqual(await visible(child), [delegated.id]);
  assert.deepEqual(await visible(other), [foreign.id]);
  assert.deepEqual(await visible('missing'), []);
  for (const [job, id] of [[foreign, session], [unowned, session],
      [delegated, session], [mine, child], [mine, 'missing']]) {
    const args = { job_id: job.id };
    await assert.rejects(tool('job_output', args, id), /unavailable to this agent/);
    await assert.rejects(tool('job_kill', args, id), /unavailable to this agent/);
  }
  assert.deepEqual(kills, []);
  assert.equal(old.output().chunks[0].text, 'old unread output');
  await old.finishDetached({ status: 'completed' });
  assert.deepEqual(notices.map(item => item.id), [session], 'an earlier turn\'s job is reported to this one');
  assert.equal((await api('/jobs?run_id=old')).jobs[0].status, 'completed');
  mine.producer.append('current output');
  assert.equal((await tool('job_output', { job_id: mine.id })).text, 'current output');
  await mine.finishDetached({ status: 'completed' });
  assert.deepEqual(notices.map(item => item.id), [session, session]);
  const outcome = await tool('job_kill', { job_id: delegated.id }, child);
  assert.equal(outcome.outcome, 'cancellation-requested');
  assert.deepEqual(kills, ['child work']);
  operation.abort();
  assert.deepEqual(await visible(session), []);
  await assert.rejects(tool('job_output', { job_id: mine.id }), /unavailable to this agent/);
});

test('A previous run cannot consume output after a blocking wait resumes in another run', async t => {
  const { admit, tool, start } = await fixture(t);
  admit(session, 'run-A');
  const job = start('waiting');
  const output = tool('job_output', { job_id: job.id, wait: true, timeout_ms: 1000 });
  admit(session, 'run-B');
  job.producer.append('still unread');
  await job.finish({ status: 'completed' });
  await assert.rejects(output, /unavailable to this agent/);
  assert.equal(job.output().chunks[0].text, 'still unread');
});

test('An autonomous wake or pending preflight cannot inherit the last task', async t => {
  const { api, admit, tool, operations, start, states, kills } = await fixture(t);
  admit(session, 'last', 'old-task');
  states[session].task_context = { task_id: 'old-task' };
  const old = start('old');
  operations.delete(session);
  const wake = start('scheduled wake');
  operations.set(session, Object.assign(new AbortController(), { run_id: 'new', task_id: 'new-task' }));
  const pending = start('before admission', child);
  admit(session, 'new', 'new-task');
  const current = start('new');
  const jobs = (await api('/jobs')).jobs;
  assert.deepEqual(jobs.filter(j => !j.run_id && !j.task_id).map(j => j.job_id).sort(), [wake.id, pending.id].sort());
  assert.deepEqual((await api('/jobs?task_id=old-task')).jobs.map(j => j.job_id), [old.id]);
  // Attribution stays exact (above); the model sees its own conversation's jobs.
  assert.deepEqual((await tool('job_list')).map(job => job.id).sort(), [old.id, wake.id, current.id].sort());
  await api('/sessions/' + session + '/cancel', { run_id: 'new' });
  assert.deepEqual(kills, ['new']);
  const handle = jobs.find(j => j.job_id === wake.id).id;
  await api('/jobs/' + handle + '/cancel', { session_id: session });
  assert.deepEqual(kills, ['new', 'scheduled wake']);
});

test('Stop follows one autonomous wake and rejects the previous task and older wake IDs', async t => {
  const { ctx, api, admit, adapter, operations, start, states, kills } = await fixture(t);
  const agent = ctx.agents.get(session);
  const path = '/sessions/' + session;
  const runId = async () => (await api(path + '/events?after_seq=999')).session.run_id;
  const cancel = run_id => api(path + '/cancel', { run_id });
  const transition = status => {
    agent.status = status;
    ctx.emit('agent/status', { agent, status });
  };
  admit(session, 'last', 'old-task');
  states[session].task_context = { task_id: 'old-task' };
  start('old');
  operations.delete(session);
  transition('running');
  const first = await runId();
  assert.match(first, /^wake-/);
  assert.equal(await runId(), first);
  assert((await cancel('last')).stale);
  assert((await adapter.cancel(session, { task_id: 'old-task' })).stale);
  assert.equal(agent.status, 'running');
  transition('idle');
  transition('running');
  const second = await runId();
  assert.notEqual(first, second);
  assert((await cancel(first)).stale);
  assert.equal(agent.status, 'running');
  assert((await cancel(second)).cancelled);
  assert.equal(agent.status, 'idle');
  assert((await cancel(second)).stale);
  assert.deepEqual(kills, []);
  assert.equal((await api('/jobs?run_id=last')).active_count, 1);
});

test('Live previews only disclose safe counts and never advance the model cursor', async t => {
  const { api, start } = await fixture(t);
  const job = start('python C:\\private\\script.py --password=private-value');
  job.producer.append('Bearer secret-value\nC:\\private\\notes.txt\nProgress: 72%\n');
  const listed = (await api('/jobs')).jobs[0];
  assert.equal(listed.preview, '72%');
  assert.equal(listed.label, 'PowerShell · python');
  assert(listed.output_bytes > 0);
  assert.doesNotMatch(JSON.stringify(listed), /private|secret|Bearer/);
  assert.match(job.output().chunks[0].text, /secret-value/);
  await job.finish({ status: 'completed', detail: 'exit code: 3; private error' });
  const after = await api('/jobs');
  assert.equal(after.active_count, 0);
  assert.equal(after.jobs[0].status, 'failed');
  assert.equal(after.jobs[0].exit_code, 3);
  assert.equal(after.jobs[0].can_cancel, false);
  assert.doesNotMatch(JSON.stringify(after), /private|secret|Bearer/);
  assert.equal((await api('/jobs/' + listed.id + '/cancel', {session_id: session})).job.status, 'failed');
  job.remove();
  assert.equal((await api('/jobs')).jobs.length, 0);
});
