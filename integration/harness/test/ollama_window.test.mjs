/** Ollama leaves out what does not fit and answers as if nothing was missing (ADR 0036).
 *
 * The stand-in is reached over a proxy, so that no test needs Ollama's real port. On another port it is reached directly.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { connect } from 'node:net';
import { ModelConnections } from '../model_connections.mjs';
import { relayModelRequest, ENVELOPE_HEADER, RELAY_HEADER } from '../model_relay.mjs';
import { modelSeats } from '../model_seats.mjs';
import { windowNow } from '../ollama_window.mjs';
import { requestTokens } from '../token_estimate.mjs';

const ADDRESS = 'http://ollama.test:11434/v1';
const rules = { body: {}, extras: [], output: null, temperature: true };
const plan = (network, base_url = ADDRESS) => ({ version: 1, base_url, keys: ['ollama'], headers: {}, longest_answer: null, fallback: null, network,
  shape: { protocol: 'chat', model: 'qwen3', usage_option: true, short_tool_ids: false, cache_marks: false, steps: { plain: rules, tools: rules, question: rules } } });
const question = tokens => ({ messages: [{ role: 'user', content: 'word '.repeat(Math.ceil(tokens * 4 / 5)) }] });

async function listen(t, server) {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => { server.closeAllConnections(); server.close(); });
  return server.address().port;
}
/** Ollama as its own documentation describes `/api/ps` and `/api/generate`. */
async function ollama(t, { window, loaded = true, says = true, signature = 'fp_ollama' }) {
  const asked = [], state = { window, loaded };
  const server = createServer(async (req, res) => {
    let raw = ''; for await (const part of req) raw += part;
    const path = new URL(req.url, ADDRESS).pathname; asked.push(path);
    const json = (value, status = 200) => { res.writeHead(status, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(value)); };
    if (path === '/api/ps') return says ? json({ models: state.loaded ? [{ name: 'other:latest', context_length: 99 },
      { name: 'qwen3:latest', model: 'qwen3:latest', context_length: state.window }] : [] }) : json({ error: 'not found' }, 404);
    if (path === '/api/generate') { state.loaded = true; assert.deepEqual(JSON.parse(raw), { model: 'qwen3' }); return json({ done: true, done_reason: 'load' }); }
    if (path === '/v1/embeddings') return json({ data: [] });
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    res.end(`data: ${JSON.stringify({ system_fingerprint: signature, choices: [{ index: 0, delta: { content: 'Yes.' }, finish_reason: 'stop' }] })}\n\ndata: [DONE]\n\n`);
  });
  const port = await listen(t, server);
  server.on('connect', (_req, socket) => { const inner = connect(port, '127.0.0.1', () => { socket.write('HTTP/1.1 200 OK\r\n\r\n'); inner.pipe(socket); socket.pipe(inner); });
    for (const end of [inner, socket]) end.on('error', () => { inner.destroy(); socket.destroy(); }); });
  return { asked, state, port, network: { proxy: `http://127.0.0.1:${port}` } };
}
async function ask(program, body, base_url) {
  let text = '';
  await new ModelConnections({ retry: { delays: [] } }).ask(plan(program.network, base_url), body, { onContent: part => { text += part; } });
  return text;
}

test('what a model in Ollama cannot hold is refused by its size, and the model is not asked', async t => {
  const small = await ollama(t, { window: 4096, loaded: false });
  await assert.rejects(ask(small, question(10_000)), error => error.code === 'model_window_too_small' && /maximum context length is 4096 tokens/.test(error.message));
  assert.deepEqual(small.asked, ['/api/ps', '/api/generate', '/api/ps'], 'the size is known once the model is loaded');
  const larger = await ollama(t, { window: 32_768 });
  await assert.rejects(ask(larger, question(32_000)), { code: 'model_context_exceeded' });
  assert.deepEqual(larger.asked, ['/api/ps']);
});

test('what fits, or cannot be measured, goes to the model as before', async t => {
  const program = await ollama(t, { window: 32_768 });
  assert.equal(await ask(program, question(20_000)), 'Yes.');
  const silent = await ollama(t, { window: 4096, says: false });
  assert.equal(await ask(silent, question(10_000)), 'Yes.');
  const other = await ollama(t, { window: 4096, signature: 'fp_other' });
  assert.equal(await ask(other, question(10_000), 'http://service.test:8000/v1'), 'Yes.');
  assert.deepEqual(other.asked, ['/v1/chat/completions'], 'no other service is asked for its size');
});

test('Ollama on another port is known by the signature of its first answer, and nobody else is asked for it', async t => {
  const program = await ollama(t, { window: 4096 }), address = `http://127.0.0.1:${program.port}/v1`, direct = { network: {} };
  let shown = '';
  await assert.rejects(new ModelConnections({ retry: { delays: [] } }).ask(plan({}, address), question(10_000), { onContent: part => { shown += part; } }), { code: 'model_window_too_small' });
  assert.equal(shown, '', 'what it says to half a question is not shown');
  assert.deepEqual(program.asked.splice(0), ['/v1/chat/completions', '/api/ps']);
  await assert.rejects(ask(direct, question(10_000), address), { code: 'model_window_too_small' });
  assert.deepEqual(program.asked, ['/api/ps']);
  assert.equal(await windowNow(plan({}, address), 65_536), 4096);
  const larger = await ollama(t, { window: 32_768 });
  assert.equal(await ask(direct, question(10_000), `http://127.0.0.1:${larger.port}/v1`), 'Yes.');
  assert.deepEqual(larger.asked, ['/v1/chat/completions', '/api/ps'], 'an answer to the whole question is kept');
});

test('a turn reckons with the size that is set in Ollama now', async t => {
  const program = await ollama(t, { window: 32_768 });
  const now = declared => windowNow(plan(program.network), declared);
  assert.equal(await now(65_536), 32_768);
  assert.equal(await now(undefined), 32_768);
  assert.equal(await now(8192), 8192);
  program.state.window = 131_072;
  assert.equal(await now(65_536), 65_536);
  program.state.loaded = false;
  assert.equal(await now(65_536), 65_536);
  assert.equal(await windowNow(plan(program.network, 'http://service.test:8000/v1'), 65_536), 65_536);
});

test('the requests of the other features are measured too, but not texts for an index', async t => {
  const program = await ollama(t, { window: 4096 });
  const port = await listen(t, createServer((req, res) => relayModelRequest(req, res, new AbortController().signal, modelSeats())));
  const send = async (path, body, work, { address = ADDRESS, network = program.network } = {}) => {
    const envelope = { method: 'POST', url: address + path, headers: [['content-type', 'application/json']], network, work };
    const response = await fetch(`http://127.0.0.1:${port}`, { method: 'POST', body: JSON.stringify({ model: 'qwen3', ...body }),
      headers: { [ENVELOPE_HEADER]: Buffer.from(JSON.stringify(envelope)).toString('base64') } });
    return { status: response.status, relay: response.headers.get(RELAY_HEADER), text: await response.text() };
  };
  for (const work of [undefined, { priority: 'next', what: 'a summary' }]) {
    const refused = await send('/chat/completions', question(10_000), work);
    assert.deepEqual([refused.status, refused.relay], [400, 'answered']);
    assert.match(JSON.parse(refused.text).error.message, /maximum context length is 4096 tokens/);
  }
  assert.match((await send('/chat/completions', question(100))).text, /Yes\./);
  assert.equal((await send('/embeddings', { input: question(10_000).messages[0].content })).status, 200);
  const other = await ollama(t, { window: 4096 }), direct = { address: `http://127.0.0.1:${other.port}/v1`, network: {} };
  assert.equal((await send('/chat/completions', question(10_000), undefined, direct)).status, 200);
  assert.equal((await send('/chat/completions', question(10_000), undefined, direct)).status, 400, 'known by its first answer');
});

test('the estimate counts Chinese text and leaves pictures out', () => {
  assert.ok(requestTokens({ messages: [{ role: 'user', content: '细胞膜'.repeat(1000) }] }) > 1700);
  assert.ok(requestTokens({ messages: [{ role: 'user', content: [{ type: 'image_url', image_url: { url: 'data:image/png;base64,' + 'A'.repeat(1e6) } }] }] }) < 100);
});
