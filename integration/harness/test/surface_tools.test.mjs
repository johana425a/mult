/** What the teaching tools return to the model. Offline: no model or network. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { register } from 'node:module';
import { setTimeout as pause } from 'node:timers/promises';
import timers from 'undici/lib/util/timers.js';
import { askApp } from '../model_network.mjs';

register('./support/deepseek_stub_hooks.mjs', import.meta.url);
const { installSurfaceTools } = await import('../surface_tools.mjs');

test('A page of the conversation never ends inside a character', async () => {
  const tools = new Map();
  await installSurfaceTools({ on() {}, effect: fn => fn(), tools: { register: spec => tools.set(spec.name, spec) } },
    { context: () => ({ interaction: { history } }) });
  const history = '设' + '𝑥😀'.repeat(1500);
  for (const limit of [1000, 1001]) {
    const pages = [];
    for (let offset = 0; offset !== null;) {
      const page = tools.get('read_surface_context').execute({ section: 'history', offset, limit }, { agent: { id: 'a' } });
      assert.equal(page.text, page.text.toWellFormed());
      assert.equal(page.complete, page.next_offset === null);
      pages.push(page.text);
      offset = page.next_offset;
    }
    assert.equal(pages.join(''), history);
  }
});

const quiz = { name: 'mastery_quiz', description: 'Pose a question.', parameters: { type: 'object', required: ['question'] } };
const status = { name: 'mastery_status', description: 'Read the state.', parameters: { type: 'object' } };
const lookedUp = async (tools, disabled_tools = []) => {
  const registered = new Map();
  await installSurfaceTools({ on() {}, effect: fn => fn(), tools: { register: spec => registered.set(spec.name, spec) } },
    { context: () => ({ interaction: { tools, disabled_tools, surface: 'learning' } }), operationId: () => 'call', invoke: async () => ({ content: 'done' }) });
  return (name, args) => registered.get(name).execute(args, { agent: { id: 'a' }, name, arguments: args });
};

test('Several definitions take one call', async () => {
  const call = await lookedUp([quiz, status]);
  assert.deepEqual(await call('surface_tools', { name: 'mastery_status, mastery_quiz,mastery_build' }),
    { tools: [status, quiz, { name: 'mastery_build', available: false }] });
  assert.deepEqual(await call('surface_tools', { name: 'mastery_quiz' }), { tool: quiz });
  assert.deepEqual((await call('surface_tools', {})).tools.map(tool => tool.name), ['mastery_quiz', 'mastery_status']);
});

test('An operation of another step is refused with the names of those there are', async () => {
  const call = await lookedUp([quiz, status, { name: 'rag', parameters: {} }], ['rag']);
  await assert.rejects(call('invoke_surface_tool', { name: 'mastery_assess', arguments: {} }), error =>
    error.code === 'SURFACE_TOOL_UNAVAILABLE' && /Available now: mastery_quiz, mastery_status\./.test(error.message));
  assert.deepEqual(await call('surface_tools', { name: 'mastery_assess' }), { tool: null, available_now: ['mastery_quiz', 'mastery_status'] });
  assert.equal((await call('invoke_surface_tool', { name: 'mastery_status', arguments: {} })).content, 'done');
});

test('A tool may take longer than Node waits for an answer', async t => {
  let answer;
  const app = createServer((req, res) => { req.resume(); answer = res; }).listen(0, '127.0.0.1');
  t.after(() => { app.closeAllConnections(); app.close(); });
  await once(app, 'listening');
  const video = askApp(`http://127.0.0.1:${app.address().port}/`, { method: 'POST', body: '{}' }).then(response => response.text());
  await once(app, 'request');
  // undici's own clock, twice six minutes on.
  for (const _ of [1, 2]) { timers.tick(6 * 60_000); await pause(20); }
  answer.end('the video');
  assert.equal(await video, 'the video');
});
