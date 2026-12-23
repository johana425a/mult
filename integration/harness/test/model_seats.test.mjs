/** Every request to a provider takes a seat (ADR 0104): the relay, the chat and the DeepSeek library. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { ModelConnections } from '../model_connections.mjs';
import { relayModelRequest } from '../model_relay.mjs';
import { connectionName, modelSeats, seatedStream, workOf } from '../model_seats.mjs';

const KEY = 'sk-provider-secret-key', HERE = 'https://api.example.com#1', BEHIND = { priority: 'background', what: 'book' };
async function serve(t, handler, port = 0) {
  const server = createServer(handler);
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(port, '127.0.0.1', resolve); });
  t.after(() => { server.closeAllConnections(); server.close(); });
  return `http://127.0.0.1:${server.address().port}`;
}
/** The Host's relay, and `ask(work)` that sends one request through it. */
async function relayed(t, provider, seats) {
  const host = await serve(t, (req, res) => {
    const controller = new AbortController(); res.once('close', () => { if (!res.writableFinished) controller.abort(); });
    void relayModelRequest(req, res, controller.signal, seats);
  });
  return (work, { signal, model = 'some-model' } = {}) => fetch(host, { method: 'POST', body: JSON.stringify({ model }), signal,
    headers: { 'x-deepsteam-envelope': Buffer.from(JSON.stringify({ url: provider + '/v1/chat/completions', method: 'POST', headers: [['Authorization', `Bearer ${KEY}`]],
      network: { proxy: null, verify: true }, ...(work ? { work } : {}) })).toString('base64') } });
}
const PLAIN = { body: {}, extras: [], output: { field: 'max_tokens', room: 0 }, temperature: true };
const plan = (provider, model = 'some-model') => ({ version: 1, base_url: provider + '/v1', keys: [KEY], headers: {}, longest_answer: null, fallback: null,
  shape: { protocol: 'chat', model, steps: { plain: PLAIN, tools: PLAIN, question: PLAIN } } });
const until = async (what, limit = Date.now() + 5000) => { while (!what()) { assert.ok(Date.now() < limit, 'waited too long'); await new Promise(resolve => setTimeout(resolve, 5)); } };
const body = async req => { let raw = ''; for await (const part of req) raw += part; return raw; };

test('a connection is named by its place and account, never by the key', () => {
  const name = connectionName('https://api.example.com/v1', KEY);
  assert.equal(name, connectionName('https://api.example.com/v1/chat/completions', `Bearer ${KEY}`));
  assert.notEqual(name, connectionName('https://api.example.com/v1', 'another'));
  assert.ok(!name.includes(KEY) && name.startsWith('https://api.example.com#'));
  assert.equal(connectionName('http://localhost:11434/v1', 'ollama'), 'http://localhost:11434');
  for (const value of [undefined, '{', { priority: 'first', what: 'x' }, { priority: 'background' }]) assert.deepEqual(workOf(value), { priority: 'now' });
});

test('work behind the screens leaves a place free, and the learner never waits', async t => {
  const open = [];
  const provider = await serve(t, (req, res) => { req.resume(); open.push(res); });
  const seats = modelSeats(), ask = await relayed(t, provider, seats);
  const behind = Array.from({ length: 6 }, () => ask(BEHIND));
  await until(() => open.length === 3);
  await new Promise(resolve => setTimeout(resolve, 50));
  assert.equal(open.length, 3);
  const mine = [ask(), ask()];
  await until(() => open.length === 5);
  assert.equal(seats.list().filter(entry => entry.waiting).length, 3);
  for (let answered = 0; answered < 8; answered += 1) { await until(() => open.length > answered); open[answered].end('{}'); }
  for (const answer of [...behind, ...mine]) assert.equal((await answer).status, 200);
  await until(() => seats.list().length === 0);
});

test('a refusal of the chat holds back the work behind it, and the reason is passed on', async t => {
  let asked = 0, reply = [429, { 'Retry-After': '40' }, '{"error":{"message":"Rate limit reached"}}'];
  const provider = await serve(t, (req, res) => { req.resume(); asked += 1; const [status, headers, text] = reply; res.writeHead(status, headers); res.end(text); });
  const seats = modelSeats(), ask = await relayed(t, provider, seats);
  const connections = new ModelConnections({ seats, retry: { delays: [] } });
  await assert.rejects(connections.ask(plan(provider), { messages: [{ role: 'user', content: 'Hello' }] }), { code: 'model_rate_or_quota_limit' });
  const before = asked, refused = await ask(BEHIND);
  assert.deepEqual([refused.status, refused.headers.get('x-deepsteam-relay'), asked], [429, 'answered', before]);
  assert.ok(Number(refused.headers.get('retry-after')) > 30);
  // The backend reads the words, and "quota" is the word for an empty account.
  assert.ok(!/quota|billing|balance/i.test(await refused.text()));
  reply = [200, {}, '{}'];
  assert.equal((await ask()).status, 200);
});

test('an empty account is asked again by the next work, because it may have been filled', async t => {
  let asked = 0, status = 402;
  const provider = await serve(t, (req, res) => { req.resume(); asked += 1; res.writeHead(status); res.end('{"error":{"message":"Insufficient Balance"}}'); });
  const seats = modelSeats(), ask = await relayed(t, provider, seats), name = connectionName(provider, KEY);
  assert.equal((await ask(BEHIND)).status, 402);
  await until(() => seats.blocked(name)?.again === 'never');
  status = 200;
  assert.equal((await ask(BEHIND)).status, 200);
  await until(() => seats.blocked(name) === null);
  assert.equal(asked, 2);
});

test('an overloaded model holds back only the work that asks for it', async t => {
  const provider = await serve(t, async (req, res) => { const { model } = JSON.parse(await body(req)); res.writeHead(model === 'busy' ? 503 : 200); res.end('{}'); });
  const seats = modelSeats(), ask = await relayed(t, provider, seats), name = connectionName(provider, KEY);
  assert.equal((await ask(BEHIND, { model: 'busy' })).status, 503);
  await until(() => seats.blocked(name, 'busy'));
  assert.equal((await ask(BEHIND, { model: 'other' })).status, 200);
  assert.equal(seats.blocked(name, 'other'), null);
});

test('on a local model the learner goes first, and the work that gave way is asked again', async t => {
  const open = [];
  // Ollama's own port tells the Host that this program answers one after another.
  let provider;
  try { provider = await serve(t, async (req, res) => { const text = await body(req);
    // It does not say how much its model holds (ollama_window.mjs).
    if (req.url.startsWith('/api/')) { res.writeHead(404); res.end(); return; }
    res.on('close', () => { res.gone = !res.writableFinished; }); open.push({ res, text }); }, 11434); }
  catch { t.skip('port 11434 is in use'); return; }
  const seats = modelSeats({ quietMs: 50 }), ask = await relayed(t, provider, seats);
  const behind = ask(BEHIND);
  await until(() => open.length === 1);
  const mine = ask();
  await until(() => open.length === 2 && open[0].res.gone);
  open[1].res.end('{"mine":true}');
  assert.deepEqual(await (await mine).json(), { mine: true });
  await until(() => open.length === 3);
  assert.equal(open[2].text, open[0].text);
  // Once it is being answered it is not cut off.
  open[2].res.write('{"behind":'); const answer = await behind;
  const again = ask(); await until(() => open.length === 4); open[3].res.end('{}'); await again;
  open[2].res.end('true}');
  assert.deepEqual(await answer.json(), { behind: true });
});

test('a service that answers one request at once: the question goes through, and the work behind is asked again', async t => {
  const open = [], refused = [];
  const provider = await serve(t, async (req, res) => {
    const text = await body(req);
    if (open.length) { refused.push(text); res.writeHead(429); res.end('{"error":{"message":"organization max concurrency: 1, please try again after 1 seconds"}}'); return; }
    open.push({ res, text }); res.on('close', () => { open.length = 0; });
  });
  const seats = modelSeats({ quietMs: 50 }), ask = await relayed(t, provider, seats);
  // Its answer has begun, and may take minutes. The question would be refused all that time.
  const behind = ask(BEHIND, { model: 'book' }); await until(() => open.length === 1);
  open[0].res.write('{"behind":'); const answer = await behind;
  assert.equal((await ask()).status, 429);
  await assert.rejects(answer.text());
  await until(() => !open.length);
  const mine = ask(); await until(() => open.length === 1);
  // Known by now: this one waits for its turn and is not sent in vain.
  const again = ask(BEHIND, { model: 'book' }); await new Promise(resolve => setTimeout(resolve, 80));
  assert.equal(refused.length, 1);
  open[0].res.end('{"mine":true}'); assert.deepEqual(await (await mine).json(), { mine: true });
  await until(() => open.length === 1);
  // Before its answer has begun, nobody notices that it gave way: the relay asks once more.
  // The provider may still count the request that was cut, so the question asks again, as every caller does.
  const insist = async () => { for (;;) { const got = await ask(); if (got.status !== 429) return got; await new Promise(resolve => setTimeout(resolve, 20)); } };
  const next = insist(); await until(() => open.length === 1 && open[0].text.includes('some-model'));
  open[0].res.end('{"next":true}'); assert.deepEqual(await (await next).json(), { next: true });
  await until(() => open.length === 1); assert.match(open[0].text, /book/);
  open[0].res.end('{"behind":true}'); assert.deepEqual(await (await again).json(), { behind: true });
  await until(() => seats.list().length === 0);
});

test('a service that answers one request at once: two questions of the learner take turns', async t => {
  const open = [], refused = [];
  const provider = await serve(t, async (req, res) => {
    const text = await body(req);
    if (open.length) { refused.push(text); res.writeHead(429); res.end('{"error":{"code":"1302","message":"您当前使用该API的并发数过高，请降低并发，或联系客服增加限额。"}}'); return; }
    open.push({ res, text }); res.on('close', () => { open.length = 0; });
  });
  const seats = modelSeats({ quietMs: 50 }), ask = await relayed(t, provider, seats), waiting = () => seats.list().filter(entry => entry.waiting).length;
  const connections = new ModelConnections({ seats, retry: { delays: [] } }), chat = (model, signal) => connections.ask(plan(provider, model), { messages: [{ role: 'user', content: 'Hi' }] }, { signal });
  const answer = `data: ${JSON.stringify({ choices: [{ index: 0, delta: { content: 'Yes' }, finish_reason: 'stop' }] })}\n\ndata: [DONE]\n\n`;
  const first = ask(); await until(() => open.length === 1);
  // Refused once, which shows the limit. The rest of the time it waits and does not use up its attempts.
  const second = chat('second'); await until(() => waiting() === 1);
  // A question that is stopped meanwhile leaves the line, and one behind it keeps its place.
  const stopped = new AbortController(), third = chat('third', stopped.signal), fourth = ask(undefined, { model: 'fourth' }); await until(() => waiting() === 3);
  const behind = ask(BEHIND, { model: 'book' }); await until(() => waiting() === 4);
  stopped.abort(); await assert.rejects(third, { name: 'AbortError' }); assert.equal(waiting(), 3);
  open[0].res.end('{}'); await first;
  await until(() => open.length === 1); assert.match(open[0].text, /second/); open[0].res.end(answer); assert.equal((await second).finish, 'stop');
  await until(() => open.length === 1); assert.match(open[0].text, /fourth/);
  assert.equal(refused.length, 1);
  open[0].res.end('{}'); await fourth;
  await until(() => open.length === 1); assert.match(open[0].text, /book/); open[0].res.end('{}'); await behind;
  await until(() => seats.list().length === 0);
});

test('a limit per minute does not send away a question that waits for its turn', async () => {
  const seats = modelSeats(), full = Object.assign(new Error('max concurrency: 1'), { again: 'soon', scope: 'connection', full: true });
  const first = await seats.acquire(HERE), refused = await seats.acquire(HERE); refused.release(full);
  const waits = seats.acquire(HERE), behind = seats.acquire(HERE, { priority: 'background', what: 'book' }).catch(error => error.name);
  first.release(Object.assign(new Error('Rate limit reached'), { again: 'later', scope: 'connection' }));
  (await waits).release('answered');
  assert.equal(await behind, 'Error');
});

test('nobody waits for ever, nor for a limit from before the account was put right', async () => {
  const seats = modelSeats({ turnMs: 60 }), full = Object.assign(new Error('max concurrency: 1'), { again: 'soon', scope: 'connection', full: true });
  // As long as no limit was seen, any number of questions goes out at once.
  const free = Array.from({ length: 6 }, () => seats.acquire(HERE));
  assert.equal(seats.list().filter(entry => entry.waiting).length, 0);
  for (const seat of await Promise.all(free)) seat.release('answered');
  const first = await seats.acquire(HERE); (await seats.acquire(HERE)).release(full);
  let late = false; const second = seats.acquire(HERE).then(seat => { late = true; return seat; });
  await new Promise(resolve => setImmediate(resolve)); assert.equal(late, false);
  // After the longest time that a model thinks, the provider decides.
  (await second).release(full);
  const third = seats.acquire(HERE); seats.open(HERE);
  assert.equal(seats.list().filter(entry => entry.waiting).length, 0);
  (await third).release('answered'); first.release('answered');
  assert.deepEqual(seats.list(), []);
});

test('leaving gives the seat back, also while waiting for it', async t => {
  const open = [];
  const provider = await serve(t, (req, res) => { req.resume(); open.push(res); });
  const seats = modelSeats(), ask = await relayed(t, provider, seats), controller = new AbortController();
  const all = Array.from({ length: 5 }, () => ask(BEHIND, { signal: controller.signal }).catch(error => error.name));
  await until(() => seats.list().length === 5);
  controller.abort();
  assert.deepEqual(new Set(await Promise.all(all)), new Set(['AbortError']));
  await until(() => seats.list().length === 0);
  assert.equal(seats.blocked(connectionName(provider, KEY)), null);
});

test('the DeepSeek library takes seats too, and a refusal ends its stream with the reason', async () => {
  const seats = modelSeats(), read = async (work, chunks) => { const seen = []; let begun = false;
    for await (const chunk of seatedStream(seats, 'https://api.deepseek.com', work, async function* () { begun = true; yield* chunks; })) seen.push(chunk);
    return { begun, last: seen.at(-1) }; };
  const limited = { type: 'finish', reason: { kind: 'error', failure: { code: 'RATE_LIMIT', message: 'HTTP 429' } } };
  assert.equal((await read({ priority: 'now' }, [limited])).last, limited);
  const refused = await read(BEHIND, [{ type: 'finish', reason: { kind: 'stop' } }]);
  assert.deepEqual([refused.begun, refused.last.reason.kind, refused.last.reason.failure.code], [false, 'error', 'RATE_LIMIT']);
  assert.equal((await read({ priority: 'now' }, [{ type: 'finish', reason: { kind: 'stop' } }])).last.reason.kind, 'stop');
  assert.deepEqual(seats.list(), []);
});
