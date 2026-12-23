/** The Host's report of its model calls (ADR 0101). */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ModelCalls, tokenCounts } from '../model_calls.mjs';

const finish = (kind, failure) => ({ type: 'finish', reason: { kind, ...(failure ? { failure } : {}) } });
const messages = [{ role: 'user', content: [{ type: 'text', text: 'x'.repeat(350) }, { type: 'image', data: 'y'.repeat(9999) }] }];

test('counts are taken over as reported, and the cached part belongs to the input', () => {
  assert.deepEqual(tokenCounts({ inputTokens: 10, cacheReadTokens: 90, outputTokens: 5, reasoningTokens: 3 }),
    { prompt_tokens: 100, completion_tokens: 5, total_tokens: 105, cache_read_input_tokens: 90, reasoning_tokens: 3 });
  for (const nothing of [null, undefined, {}, { inputTokens: 0, outputTokens: 0 }, { inputTokens: 'many' }]) assert.equal(tokenCounts(nothing), null);
});

test('each call says how it ended, and estimates only what was billed', async () => {
  const sent = [];
  const calls = new ModelCalls(async batch => { sent.push(...batch); });
  const run = (call_id, ...chunks) => { const call = calls.begin({ call_id }, messages); for (const chunk of chunks) call.chunk(chunk); call.end(); call.end(); };
  run('done', { type: 'text-delta', text: 'answer' }, { type: 'usage', usage: { inputTokens: 100, outputTokens: 2 } }, finish('stop'));
  run('refused', finish('error', { code: 'QUOTA' }));
  run('stopped', { type: 'reasoning-delta', text: 'z'.repeat(35) });
  await calls.flush();
  assert.deepEqual(sent.map(({ call_id, status, estimated, prompt_tokens, completion_tokens }) => [call_id, status, estimated, prompt_tokens, completion_tokens]), [
    ['done', 'completed', false, 100, 2], ['refused', 'failed', true, 0, 0], ['stopped', 'interrupted', true, 100, 10]]);
  assert.equal(sent[1].ttft_seconds, null);
});

test('a call waits while the record is out of reach and is sent once it is back', async () => {
  let down = true; const sent = [];
  const calls = new ModelCalls(async batch => { if (down) throw Object.assign(new Error('off'), { code: 'ECONNREFUSED' }); sent.push(...batch); }, { delay: 20 });
  for (const call_id of ['a', 'b']) { const call = calls.begin({ call_id }, messages); call.chunk(finish('stop')); call.end(); }
  await calls.flush();
  assert.equal(sent.length, 0);
  down = false;
  for (const end = Date.now() + 5000; sent.length < 2; await new Promise(resolve => setTimeout(resolve, 10))) assert.ok(Date.now() < end);
  assert.deepEqual(sent.map(call => call.call_id), ['a', 'b']);
});
