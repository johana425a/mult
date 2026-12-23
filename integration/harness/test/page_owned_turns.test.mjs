/** A teaching page shows the turns that the application starts. The Host must
 * not promise or run anything else in such a conversation (ADR 0041). */
import test from 'node:test';
import assert from 'node:assert/strict';
import { conversation, python } from './support/conversation.mjs';

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const loads = capability => (turn, step) => turn === 1 && step === 1 ? [['load_harness_tools', { capability }]] : [];

test('a chat is sent to the cron tool, and no wake runs a model behind its back', { skip: !python, timeout: 60000 }, async () => {
  const f = await conversation({ window: 200000, answer: 'Done.', calls: loads('schedule') });
  try {
    const { state, sent } = await f.ask('Remind me in a second.');
    assert.equal(state.status, 'completed', JSON.stringify(state.error));
    assert.match(sent.at(-1).text, /"status":"unavailable"/);
    assert.match(sent.at(-1).text, /teaching tool cron/);
    assert.ok(!sent.at(-1).tools.some(tool => tool.function.name.startsWith('schedule_')));

    // A reminder that an earlier version stored for this conversation.
    const [session] = f.host.ctx.agents.list();
    await f.host.ctx.schedule.create(session.id, { title: 'Old', prompt: 'Say it.', after_seconds: 1 });
    const before = f.requests.length;
    await wait(3000);
    assert.equal(f.requests.length, before);
    // The conversation itself goes on.
    assert.equal((await f.ask('Next question.')).state.status, 'completed');
  } finally { await f.close(); }
});

test('a chat gets no goal rounds after its answer, and the next question is not refused', { skip: !python, timeout: 60000 }, async () => {
  const f = await conversation({ window: 200000, answer: 'Working on it.',
    calls: (turn, step) => loads('goals')(turn, step).concat(turn === 1 && step === 2 ? [['create_goal', { objective: 'Sort all notes' }]] : []) });
  try {
    const { state, sent } = await f.ask('Keep going until all notes are sorted.');
    assert.equal(state.status, 'completed', JSON.stringify(state.error));
    assert.match(sent[1].text, /"status":"unavailable"/);
    assert.match(sent[1].text, /Keep working on the whole request now/);
    assert.ok(!sent.at(-1).tools.some(tool => tool.function.name.endsWith('_goal')));
    const before = f.requests.length;
    await wait(1500);
    assert.equal(f.requests.length, before);
    const next = await f.ask('Next question.');
    assert.equal(next.state.status, 'completed', JSON.stringify(next.state.error));
  } finally { await f.close(); }
});
