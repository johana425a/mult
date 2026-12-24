import assert from 'node:assert/strict';
import test from 'node:test';
import { installToolTimeLimits, WINDOW_LIMIT } from '../tool_time_limits.mjs';

function host(timeoutMs) {
  let wrap;
  installToolTimeLimits({ on: (_event, listener) => { wrap = listener; }, tools: { get: () => ({ timeoutMs }) } });
  /** Like the registry: a tool that ends by its signal gives an error. */
  return (exec, body) => wrap(exec, async () => {
    try { return { content: [{ type: 'text', text: await body(exec.signal) }], isError: false }; }
    catch (error) { return { content: [{ type: 'text', text: `Error: ${error.message}` }], isError: true }; }
  });
}
const never = signal => new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(new Error('aborted'))));

test('a search that does not come back is stopped and the model reads what to do', async () => {
  const exec = { name: 'grep', agent: {}, signal: new AbortController().signal }, before = exec.signal;
  const result = await host(30)(exec, never);
  assert.equal(result.isError, true);
  assert.match(result.content[0].text, /grep was stopped after 0 seconds.*subfolder/);
  assert.equal(result.error.info.code, 'TOOL_TIMEOUT');
  assert.equal(exec.signal, before);
});

test('Stop stays a stop, and what came in time stays as it is', async () => {
  const stop = new AbortController(), exec = { name: 'glob', agent: {}, signal: stop.signal };
  setTimeout(() => stop.abort(), 10);
  assert.equal((await host(5000)(exec, never)).content[0].text, 'Error: aborted');
  assert.equal((await host(5000)({ name: 'glob', agent: {} }, async () => 'a.md')).content[0].text, 'a.md');
  // A tool without a limit, such as a question to the learner, may take a day.
  const free = { name: 'ask_user_question', agent: {}, signal: undefined };
  assert.equal((await host(undefined)(free, async signal => String(signal))).content[0].text, 'undefined');
});

test('a window that never answers ends too, although the driver names no limit', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const click = host(undefined)({ name: 'cua_driver_native__click', agent: {}, signal: new AbortController().signal }, never);
  t.mock.timers.tick(WINDOW_LIMIT);
  const result = await click;
  assert.equal(result.error.info.code, 'TOOL_TIMEOUT');
  assert.match(result.content[0].text, /stopped after 45 seconds.*window does not answer.*Do not repeat it/);
});
