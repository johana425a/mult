/** Offline recovery tests with a simulated shared Harness session. */
import assert from 'node:assert/strict';
import { mkdir, mkdtemp, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { test } from 'node:test';
import { createExecutionTasks } from '../integration/harness/execution_tasks.mjs';

const original = { id: 'old', owner: 'fixture', status: 'running', prompt: 'old request',
  session_id: 'shared', start_seq: 3, run_id: 'earlier' };
const events = [
  { seq: 4, run_id: 'previous', type: 'deliverables/presented' },
  { seq: 5, run_id: 'earlier', type: 'turn/start' },
  { seq: 6, run_id: 'earlier', type: 'deliverables/presented' },
  { seq: 7, run_id: 'earlier', type: 'assistant/message', text: 'first response' },
  { seq: 8, run_id: 'later', type: 'turn/start' },
  { seq: 9, run_id: 'later', type: 'deliverables/presented' },
  { seq: 10, type: 'assistant/message', text: 'not attributed to any run' },
  { seq: 11, run_id: 'later', type: 'assistant/message', text: 'second response' },
];

async function recover(t, patch) {
  const parent = await realpath(tmpdir());
  const profile = await mkdtemp(join(parent, 'deepsteam-task-poll-'));
  let tasks;
  t.after(async () => {
    await tasks?.close();
    const actual = await realpath(profile);
    assert.equal(dirname(actual), parent);
    assert.equal(actual, profile);
    await rm(actual, { recursive: true, force: true });
  });
  const folder = join(profile, 'execution-tasks');
  await mkdir(folder);
  await writeFile(join(folder, 'tasks.json'), JSON.stringify({
    schema: 2, tasks: { old: { ...original, ...patch } },
  }));
  const reads = [];
  const workspaces = {
    async events(id, { after_seq }) {
      assert.equal(id, 'shared');
      reads.push(after_seq);
      return {
        events: events.filter(e => e.seq > after_seq), next_seq: 11,
        live_response: { start_seq: 9, run_id: 'later', text: 'not ours' },
      };
    },
  };
  const interactions = {
    async state(id, { after_seq, before_seq, active }) {
      assert.equal(id, 'shared');
      assert.equal(active, false);
      return {
        deliverables: events.filter(e =>
          e.seq > after_seq && e.seq <= before_seq && e.type === 'deliverables/presented'
        ).map(e => e.seq),
      };
    },
  };
  tasks = await createExecutionTasks({ profile, workspaces, interactions });
  return { reads, poll: cursor => tasks.get('old', 'fixture', cursor) };
}

for (const status of ['queued', 'failed', 'cancelled']) {
  test(status + ' task with no accepted run never reads another turn', async t => {
    const { reads, poll } = await recover(t, { status, run_id: undefined });
    const page = await poll(-1);
    assert.equal(page.task.status, status === 'queued' ? 'interrupted' : status);
    assert.deepEqual(page.events, []);
    assert.equal(page.capabilities, null);
    assert.equal(page.live_response, null);
    assert.equal(page.next_seq, -1);
    assert.deepEqual(reads, []);
  });
}

test('interrupted run retains its own events and cards even after the cursor advances', async t => {
  const { poll } = await recover(t);
  for (const cursor of [-1, 6, 7, 11]) {
    const page = await poll(cursor);
    assert.equal(page.task.status, 'interrupted');
    assert.deepEqual(page.events.map(e => e.seq), [5, 6, 7].filter(seq => seq > cursor));
    assert.deepEqual(page.capabilities.deliverables, [6]);
    assert.equal(page.live_response, null);
    assert.equal(page.next_seq, 7);
  }
});

test('a task without any matching event cannot take the next run’s cards', async t => {
  const { poll } = await recover(t, { run_id: 'no-events' });
  const page = await poll(-1);
  assert.deepEqual(page.events, []);
  assert.equal(page.capabilities, null);
  assert.equal(page.next_seq, original.start_seq);
});

test('a saved end bound can shorten but never expand the original run', async t => {
  for (const end_seq of [6, 11]) {
    const { poll } = await recover(t, { status: 'failed', end_seq });
    const page = await poll(-1);
    assert.deepEqual(page.events.map(e => e.seq), [5, 6, 7].filter(seq => seq <= end_seq));
    assert.deepEqual(page.capabilities.deliverables, [6]);
    assert.equal(page.next_seq, Math.min(end_seq, 7));
  }
});
