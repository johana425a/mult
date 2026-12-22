/** A teaching page shows the turns that the application starts. The Host's own
 * scheduler must not promise or run anything there (ADR 0041). */
import test from 'node:test';
import assert from 'node:assert/strict';
import { conversation, python } from './support/conversation.mjs';

test('a chat is sent to the cron tool, and no wake runs a model behind its back', { skip: !python, timeout: 60000 }, async () => {
  const f = await conversation({ window: 200000, answer: 'Done.',
    calls: (turn, step) => turn === 1 && step === 1 ? [['load_harness_tools', { capability: 'schedule' }]] : [] });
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
    await new Promise(resolve => setTimeout(resolve, 3000));
    assert.equal(f.requests.length, before);
    // The conversation itself goes on.
    assert.equal((await f.ask('Next question.')).state.status, 'completed');
  } finally { await f.close(); }
});
