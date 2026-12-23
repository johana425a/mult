/** A lid that is closed in the middle of something (ADR 0036): no limit counts that time, and no question waits on a dead connection. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import dns from 'node:dns';
import { once } from 'node:events';
import { createServer, request } from 'node:http';
import { setTimeout as pause } from 'node:timers/promises';
import { awake, createAwakeClock } from '../awake.mjs';
import { runReaderProcess } from '../documents.mjs';
import { ModelConnections } from '../model_connections.mjs';
import { postJson } from '../model_network.mjs';
import { relayModelRequest } from '../model_relay.mjs';
import { modelSeats } from '../model_seats.mjs';

const MINUTE = 60_000;
const piece = (delta, finish_reason = null) => `data: ${JSON.stringify({ choices: [{ index: 0, delta, finish_reason }] })}\n\n`;
const WHOLE = piece({ content: 'the answer' }) + piece({}, 'stop') + 'data: [DONE]\n\n';
const rules = { body: {}, extras: [], output: { field: 'max_tokens', room: 0 }, temperature: true };
const plan = (base_url, network) => ({ version: 1, base_url, keys: ['sk-key'], headers: {}, longest_answer: null, fallback: null, network,
  shape: { protocol: 'chat', model: 'some-model', usage_option: true, short_tool_ids: false, cache_marks: false, steps: { plain: rules, tools: rules, question: rules } } });
const QUESTION = { messages: [{ role: 'user', content: 'Hello' }] };

/** Close the lid of this computer for a while: every clock goes on, and nobody looks at it. */
let ahead = 0;
const clock = performance.now.bind(performance);
performance.now = () => clock() + ahead;
const closeLid = ms => { ahead += ms; awake.now(); };

/** A proxy on this computer. It answers for models elsewhere, and never says that the network behind it is gone. */
async function proxy(t, answer, port = 0) {
  const server = createServer(async (req, res) => { let body = ''; for await (const part of req) body += part; answer(res, req, body); });
  server.listen(port, '127.0.0.1');
  await once(server, 'listening');
  const close = () => { server.closeAllConnections(); server.close(); };
  t.after(close);
  return { close, port: server.address().port, network: { proxy: `http://127.0.0.1:${server.address().port}`, verify: true, ca_file: null } };
}
/** Where nobody listens, until the test says so. */
async function freePort() {
  const server = createServer().listen(0, '127.0.0.1');
  await once(server, 'listening');
  const { port } = server.address();
  server.close();
  await once(server, 'close');
  return port;
}
const begin = res => res.writeHead(200, { 'Content-Type': 'text/event-stream' }).flushHeaders();
/** Ask as the Host's libraries do, with Node's own `fetch`. The name of the service leads to this computer, and nobody knows. */
function libraryAsks(t, port, body) {
  t.mock.method(dns, 'lookup', (_name, { all }, found) => all ? found(null, [{ address: '127.0.0.1', family: 4 }]) : found(null, '127.0.0.1', 4));
  return fetch(`http://library.example:${port}/`, { method: 'POST', body }).then(response => response.text());
}

test('a limit counts the time in which the computer was awake', async () => {
  let time = 0, ran = 0, woke = 0;
  const lid = createAwakeClock({ read: () => time, lookMs: 5, stoodStillMs: 20_000 });
  lid.onWake(() => { woke += 1; });
  assert.equal(lid.justWoke(), false);
  lid.after(20, () => { ran += 1; });
  const { signal, done } = lid.limit(20), finished = lid.limit(20);
  finished.done();
  time += 60 * MINUTE;  // Every timer has run out by now.
  await pause(60);
  assert.deepEqual([ran, signal.aborted, woke, lid.justWoke()], [0, false, 1, true]);
  time += 15_000;  // A program that is busy stands still for a moment. That time counts.
  await pause(60);
  assert.deepEqual([ran, signal.reason?.name, finished.signal.aborted, woke], [1, 'TimeoutError', false, 1]);
  done(); lid.stop();
});

test('a connection that the sleep has broken is given up, but no other one', async t => {
  const asked = { far: 0, steady: 0, near: 0, library: 0 };
  // The network brings its last word after the programs have stopped.
  const far = await proxy(t, res => { asked.far += 1; begin(res); if (asked.far > 1) res.end(WHOLE); else setTimeout(() => res.write(': there\n\n'), 300); });
  // Its connection has outlived the sleep.
  const steady = await proxy(t, res => { asked.steady += 1; begin(res); setTimeout(() => res.write(': here\n\n'), 3000); setTimeout(() => res.end(WHOLE), 6000); });
  // It slept as well, and goes on where it was.
  const near = await proxy(t, res => { asked.near += 1; begin(res); setTimeout(() => res.end(WHOLE), 6000); });
  const library = await proxy(t, res => { asked.library += 1; begin(res); });
  const ask = async (...where) => {
    let text = '';
    const answer = await new ModelConnections().ask(plan(...where), QUESTION, { onContent: part => { text += part; } });
    return [text, answer.finish];
  };
  const answers = Promise.all([ask('http://model.example/v1', far.network), ask('http://model.example/v1', steady.network), ask(`http://127.0.0.1:${near.port}/v1`, null),
    assert.rejects(libraryAsks(t, library.port, 'Hello'), error => error.cause?.code === 'SILENT_AFTER_SLEEP')]);
  while (Object.values(asked).includes(0)) await pause(10);
  closeLid(12 * MINUTE);
  assert.deepEqual((await answers).slice(0, 3), Array(3).fill(['the answer', 'stop']));
  assert.deepEqual(asked, { far: 2, steady: 1, near: 1, library: 1 });
});

test('no question goes out on a connection from before the sleep', async t => {
  const dead = new Set();
  const { network } = await proxy(t, (res, req) => { if (!dead.has(req.socket)) res.end('{}'); seen.push(req.socket); });
  const seen = [], ask = async () => (await postJson('http://model.example/v1', { body: {}, network })).json();
  do { await ask(); await pause(20); } while (seen.at(-1) !== seen.at(-2));  // The connection is kept for the next question.
  dead.add(seen.at(-1));
  closeLid(MINUTE);
  await ask();
  assert.ok(!dead.has(seen.at(-1)));
});

test('a question waits until the network is back, and a minute later no more', async t => {
  const port = await freePort(), network = { proxy: `http://127.0.0.1:${port}`, verify: true, ca_file: null };
  const ask = async () => (await postJson('http://model.example/v1', { body: { question: 'Hello' }, network })).text();
  closeLid(MINUTE);
  const answers = Promise.all([ask(), libraryAsks(t, port, 'Hello')]);
  await pause(300);
  const back = await proxy(t, (res, req, body) => res.writeHead(200, { Connection: 'close' }).end(`${req.url} ${body}`), port);
  assert.deepEqual(await answers, ['http://model.example/v1 {"question":"Hello"}', '/ Hello']);
  back.close();
  let tries = 0;
  t.mock.method(globalThis, 'setTimeout', new Proxy(setTimeout, { apply(real, self, [run, ms, ...rest]) { tries += ms === 1_000; return Reflect.apply(real, self, [run, ms, ...rest]); } }));
  for (let part = 0; part < 5; part += 1) { ahead += 15_000; awake.now(); }  // Awake, so nothing of it is a sleep.
  await assert.rejects(ask(), error => error.network && /ECONNREFUSED/.test(error.message));
  assert.equal(tries, 0);
});

test('a finished request of the backend waits for the network too, and keeps its body', async t => {
  const relay = createServer((req, res) => { void relayModelRequest(req, res, new AbortController().signal, modelSeats()); }).listen(0, '127.0.0.1');
  await once(relay, 'listening');
  t.after(() => { relay.closeAllConnections(); relay.close(); });
  const gone = await freePort();
  closeLid(MINUTE);
  const envelope = { url: 'http://model.example/v1/embeddings', method: 'POST', headers: [['Content-Type', 'application/json']], network: { proxy: `http://127.0.0.1:${gone}`, verify: true, ca_file: null }, work: { priority: 'now' } };
  const sent = request({ port: relay.address().port, host: '127.0.0.1', method: 'POST', headers: { 'x-deepsteam-envelope': Buffer.from(JSON.stringify(envelope)).toString('base64') } });
  sent.end('{"input":["a page"]}');
  await pause(300);
  await proxy(t, (res, _, body) => res.end(body), gone);
  const [answer] = await once(sent, 'response');
  let text = ''; for await (const part of answer) text += part;
  assert.deepEqual([answer.statusCode, text], [200, '{"input":["a page"]}']);
});

test('a document that takes long is read on after the sleep', { skip: !process.env.DEEPSTEAM_HARNESS_TEST_PYTHON }, async () => {
  const reading = runReaderProcess(process.env.DEEPSTEAM_HARNESS_TEST_PYTHON, ['-c', 'import sys, time; sys.stdin.read(); time.sleep(1.5); print(\'{"ok": true}\')'], {}, undefined, 60_000);
  await pause(200);
  closeLid(60 * MINUTE);
  assert.equal((await reading).ok, true);
});
