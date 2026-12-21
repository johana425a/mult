/** Background jobs belong to their conversation: a later turn can see and read
 * a job an earlier turn started, its completion reaches the next turn, and
 * the list survives an app restart. A small in-memory registry stands in for
 * dsh-jobs-local; no shell, model or service runs. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { createWorkspaceJobs, fileJobStore } from '../workspace_jobs.mjs';

function fakeRegistry() {
  const listeners = [], jobs = new Map(), kills = [];
  const emit = event => { for (const listener of listeners) listener(event); };
  return {
    kills, jobs,
    events: { subscribe(_filter, listener) { listeners.push(listener); return () => {}; } },
    get(id) { return jobs.get(id); },
    readAt() { return { chunks: [] }; },
    kill(id, _owner, reason) { kills.push([id, reason]); },
    list(owner) { return [...jobs.values()].filter(job => job.owner === owner); },
    read(id) { return { text: 'output of ' + id }; },
    async wait(id) { return jobs.get(id); },
    start(id, owner, label = 'pytest -q') {
      const job = { id, owner, kind: 'pwsh', label, status: 'running', startedAt: Date.now(), output: { total: 0 } };
      jobs.set(id, job); emit({ type: 'registered', job }); return job;
    },
    settle(id, status = 'completed', detail = 'exit code: 0') {
      const job = { ...jobs.get(id), status, detail, finishedAt: Date.now() };
      jobs.set(id, job); emit({ type: 'settled', job }); return job;
    },
  };
}

/** origins[agent] is what workspaces.mjs jobOrigin() reports right now. */
function fixture(options) {
  const registry = fakeRegistry();
  const origins = { main: { workspace_id: 'ws', session_id: 'main', task_id: 'task-1', run_id: 'run-1' },
    other: { workspace_id: 'ws', session_id: 'other', task_id: 'task-9', run_id: 'run-9' } };
  const jobs = createWorkspaceJobs(registry, owner => origins[owner] ?? null, options);
  const handlers = {};
  let scoped;
  const settled = [];
  const plugin = jobs.modelTools({ apply(ctx) {
    scoped = ctx.jobs;
    ctx.jobs.events.subscribe({}, event => settled.push(event.job.id));
  } });
  plugin.apply({ jobs: registry, tools: {}, systemPrompt: {}, get: () => null,
    on: (name, handler) => { handlers[name] = handler; } }, {});
  return { registry, origins, jobs, scoped: () => scoped, handlers, settled };
}

test('a later turn of the same conversation sees and reads the job an earlier turn started', async () => {
  const f = fixture();
  f.registry.start('pwsh-1', 'main');
  f.registry.start('pwsh-2', 'other');
  f.origins.main = { ...f.origins.main, task_id: 'task-2', run_id: 'run-2' }; // the learner's next question
  const scoped = f.scoped();
  assert.deepEqual(scoped.list('main').map(job => job.id), ['pwsh-1']);
  assert.equal(scoped.read('pwsh-1', 'main').text, 'output of pwsh-1');
  assert.throws(() => scoped.read('pwsh-2', 'main'), /unavailable/, 'another conversation stays private');
  f.origins.main = { ...f.origins.main, run_id: 'wake-1', task_id: null, automatic: true };
  assert.deepEqual(scoped.list('main'), [], 'a scheduler wake is not granted job access');
  f.origins.main = { ...f.origins.main, automatic: false, aborted: true };
  assert.throws(() => scoped.read('pwsh-1', 'main'), /unavailable/, 'a stopped turn reads nothing');
});

test('a wait that outlived its run cannot consume output the newer run has not read', async () => {
  const f = fixture();
  f.registry.start('pwsh-1', 'main');
  const scoped = f.scoped();
  await scoped.wait('pwsh-1', 1000, 'main');
  f.origins.main = { ...f.origins.main, run_id: 'run-2' };
  assert.throws(() => scoped.read('pwsh-1', 'main'), /unavailable/);
  assert.equal(scoped.read('pwsh-1', 'main').text, 'output of pwsh-1', 'the current run still reads it');
  await scoped.wait('pwsh-1', 1000, 'main');
  assert.equal(scoped.read('pwsh-1', 'main').text, 'output of pwsh-1', 'a wait and read in one run');
});

test('a job finishing after its turn ended is reported to the next turn, not dropped', async () => {
  const f = fixture();
  f.registry.start('pwsh-1', 'main');
  f.origins.main = { ...f.origins.main, run_id: 'run-2', task_id: 'task-2' };
  f.registry.settle('pwsh-1');
  assert.deepEqual(f.settled, ['pwsh-1']);
  // The quiet notice queued for the agent survives into the next step.
  const agent = { id: 'main' };
  const notice = { id: 'n1', source: { kind: 'tool-jobs' } };
  const restored = { id: 'n2', source: { kind: 'tool-jobs' } }; // from before a restart: no live binding
  f.handlers['agent/inbox/inserted']({ agent, message: notice });
  f.origins.main = { ...f.origins.main, run_id: 'run-3', task_id: 'task-3' };
  const step = await f.handlers['agent/pre-step']({ agent, messages: [notice, restored] },
    async () => ({ kind: 'enter', messages: [notice, restored] }));
  assert.deepEqual(step.messages.map(message => message.id), ['n1']);
});

test('the job list survives an app restart; a job that was running reads as stopped', async () => {
  const dir = await mkdtemp(join(process.env.DEEPSTEAM_HARNESS_TEST_ROOT || tmpdir(), 'jobs-history-'));
  const path = join(dir, 'workspace-jobs.json');
  const first = fixture({ store: fileJobStore(path) });
  first.registry.start('pwsh-1', 'main', 'pytest -q');
  first.registry.start('pwsh-2', 'main', 'npm run build');
  first.registry.settle('pwsh-1', 'completed', 'exit code: 0');
  await new Promise(resolve => setTimeout(resolve, 50));
  const saved = JSON.parse(await readFile(path, 'utf8'));
  assert.equal(saved.jobs.length, 2);
  assert.ok(saved.jobs.every(row => !('command' in row) && !('output' in row)), 'no command or output is stored');

  const second = fixture({ store: fileJobStore(path) });
  const { jobs, active_count } = second.jobs.list({ session_id: 'main' });
  assert.equal(active_count, 0);
  const byLabel = Object.fromEntries(jobs.map(job => [job.label, job]));
  assert.equal(byLabel['PowerShell · pytest'].status, 'completed');
  assert.equal(byLabel['PowerShell · npm'].status, 'killed');
  assert.equal(byLabel['PowerShell · npm'].interrupted, true);
  assert.ok(jobs.every(job => job.can_cancel === false && job.restored === true));
  assert.equal(second.jobs.hasActive('main'), false, 'old history never blocks a session');
  assert.deepEqual(second.jobs.list({ session_id: 'other' }).jobs, []);
  const old = byLabel['PowerShell · npm'];
  assert.equal(second.jobs.cancel(old.id, 'main').job.status, 'killed');
  assert.deepEqual(second.registry.kills, []);
  assert.throws(() => second.jobs.cancel(old.id, 'other'), { code: 'workspace_job_missing' });
  assert.deepEqual(second.scoped().list('main'), [], 'the model sees only live jobs');
});

test('a damaged or hostile history file is ignored row by row', async () => {
  const rows = [{ id: 'job-ok', session_id: 'main', workspace_id: 'ws', status: 'completed', label: 'PowerShell' },
    { id: '../x', session_id: 'main', workspace_id: 'ws', status: 'completed' },
    { id: 'job-bad', session_id: 'main', workspace_id: 'ws', status: 'exploded' },
    { id: 'job-cmd', session_id: 'main', workspace_id: 'ws', status: 'failed', command: 'secret', exit_code: 2 },
    null, 'text'];
  const f = fixture({ store: { load: () => rows, save() {} } });
  const listed = f.jobs.list().jobs;
  assert.deepEqual(listed.map(job => job.id).sort(), ['job-cmd', 'job-ok']);
  assert.ok(listed.every(job => !('command' in job)));
  const broken = fixture({ store: { load: () => { throw new Error('unreadable'); }, save() {} } });
  assert.deepEqual(broken.jobs.list().jobs, [], 'an unreadable history never stops the Host');
});

test('fileJobStore reads a missing or corrupt file as empty history', async () => {
  const dir = await mkdtemp(join(process.env.DEEPSTEAM_HARNESS_TEST_ROOT || tmpdir(), 'jobs-history-'));
  assert.deepEqual(fileJobStore(join(dir, 'missing.json')).load(), []);
  const store = fileJobStore(join(dir, 'nested', 'jobs.json'));
  await store.save([{ id: 'job-a' }]);
  assert.deepEqual(store.load(), [{ id: 'job-a' }]);
});
