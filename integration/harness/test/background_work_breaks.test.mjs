/** Cases 22 to 28 of ADR 0104, by their number: breaks at any moment and crowding.
 * The Host that is killed runs in a process of its own. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { fork } from 'node:child_process';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { FINISHED, workId } from '../background_work.mjs';
import { ModelFailure, ProviderError, failureDetails } from '../model_failures.mjs';
import { book, defineBook, defineReading, delay, failure, folder, host, movableClock, network, noBalance, rateLimit, reading, until } from './support/background_work.mjs';

const program = fileURLToPath(new URL('./support/background_work_process.mjs', import.meta.url));
const lines = async path => (await readFile(path, 'utf8').catch(() => '')).split('\n').filter(Boolean);

test('case 22: a kill before sending, while receiving, before and after the save loses, doubles and repays nothing', async t => {
  const provider = createServer(async (request, response) => {
    const chapter = request.url.slice(1);
    counts.set(chapter, (counts.get(chapter) ?? 0) + 1);
    response.write('first half of ' + chapter); await delay(30); response.end(', second half');
  });
  let counts = new Map();
  await new Promise(resolve => provider.listen(0, '127.0.0.1', resolve));
  const address = 'http://127.0.0.1:' + provider.address().port;
  const start = (directory, ...where) => new Promise(resolve => {
    const child = fork(program, [directory, address, ...where], { stdio: ['ignore', 'ignore', 'inherit', 'ipc'] });
    child.on('message', message => { if (FINISHED.has(message.state)) child.kill('SIGKILL'); });
    child.on('exit', () => resolve());
  });
  // How often chapter 2 may be sent. Only an answer that never reached the disk is asked for again.
  for (const [where, sent] of [['before-send', 1], ['receiving', 2], ['before-save', 2], ['after-save', 1], ['after-product', 1]]) await t.test(where, async () => {
    counts = new Map();
    const directory = await folder();
    await start(directory, where, '2');
    await start(directory);
    const made = JSON.parse(await readFile(join(directory, 'book.json'), 'utf8'));
    assert.deepEqual(made.chapters.map(one => one.chapter), [1, 2, 3]);
    assert.ok(made.chapters.every(one => one.text === `first half of ${one.chapter}, second half`));
    assert.deepEqual(Object.fromEntries(counts), { 1: 1, 2: sent, 3: 1 });
    assert.deepEqual((await lines(join(directory, 'ends.txt'))).slice(0, 1), ['done']);
  });
  await new Promise(resolve => { provider.close(resolve); provider.closeAllConnections(); });
});

test('case 22: ten kills at any moment lose nothing, and each costs at most one request more', async () => {
  let sent = 0;
  const provider = createServer(async (request, response) => { sent++; response.write('text '); await delay(15); response.end('of ' + request.url.slice(1)); });
  await new Promise(resolve => provider.listen(0, '127.0.0.1', resolve));
  const directory = await folder(), chapters = 25;
  let kills = 0, done = false;
  while (!done) {
    const child = fork(program, [directory, 'http://127.0.0.1:' + provider.address().port], { env: { ...process.env, CHAPTERS: String(chapters), CRASHES: '99' }, stdio: ['ignore', 'ignore', 'inherit', 'ipc'] });
    let timer;
    child.on('message', message => {
      if (message.id && kills < 10) timer = setTimeout(() => { kills++; child.kill('SIGKILL'); }, 20 + Math.random() * 120);
      if (FINISHED.has(message.state)) { done = true; clearTimeout(timer); child.kill('SIGKILL'); }
    });
    await new Promise(resolve => child.on('exit', resolve));
  }
  const made = JSON.parse(await readFile(join(directory, 'book.json'), 'utf8'));
  assert.deepEqual(made.chapters.map(one => one.chapter), Array.from({ length: chapters }, (_, n) => n + 1));
  assert.ok(sent <= chapters + kills, `${sent} requests, ${kills} kills`);
  await new Promise(resolve => { provider.close(resolve); provider.closeAllConnections(); });
});

test('case 23: two screens that continue the same book get one writer', async () => {
  const h = await host();
  let writers = 0, most = 0;
  const store = defineBook(h.ledger, { each: async () => { most = Math.max(most, ++writers); await delay(10); writers--; } });
  const [one, two] = await Promise.all([h.ledger.request(book('a', { wanted_by: 'screen:1' })), h.ledger.request(book('a', { wanted_by: 'screen:2' }))]);
  assert.equal(one.id, two.id);
  const work = await h.reaches(one.id, 'done');
  assert.deepEqual([most, h.model.sent.length, Object.keys(store.get('a')).length, work.wanted_by.length], [1, 3, 4, 2]);
  await h.ledger.close();
});

test('case 24: with two books, a scan of 300 pages and a sync running, the chat starts as fast as alone', async () => {
  const h = await host({ model: { ms: 25 } });
  // A provider that takes four requests and lets a fifth wait, as real ones do.
  let busy = 0; const line = [];
  h.model.reply = async () => { if (busy >= 4) await new Promise(resolve => line.push(resolve)); busy++; setTimeout(() => { busy--; line.shift()?.(); }, h.model.ms); };
  const first = async () => { const from = performance.now(); await h.model.send({ chat: 1 }, { priority: 'now', connection: 'cloud' }); return performance.now() - from; };
  const median = async () => { const all = []; for (let n = 0; n < 9; n++) { all.push(await first()); await delay(7); } return all.sort((a, b) => a - b)[4]; };
  const alone = await median();
  defineBook(h.ledger, { count: 60 });
  defineReading(h.ledger, { parallel: 3, page: (one, { ask }) => ask('page', { page: one.key }) });
  for (const name of ['a', 'b']) await h.ledger.request(book(name, { priority: 'next' }));
  await h.ledger.request(reading('scan', 300)); await h.ledger.request(reading('sync', 100));
  await until(() => h.model.open >= 3);
  const loaded = await median();
  assert.ok(h.model.most <= 4, `${h.model.most} at once`);
  assert.ok(loaded - alone < 300, `${Math.round(alone)} ms alone, ${Math.round(loaded)} ms with the rest`);
  await h.ledger.close();
});

test('case 25: while the provider says 429, the rest waits for the time it gave and the chat goes through', async () => {
  const h = await host();
  let limited = true;
  const store = defineBook(h.ledger);
  h.model.reply = request => limited && request.chapter ? rateLimit(1000) : undefined;
  const a = await h.ledger.request(book('a')), b = await h.ledger.request(book('b'));
  const waiting = await h.reaches(a.id, 'waiting'); await h.reaches(b.id, 'waiting');
  assert.deepEqual([waiting.reason.code, waiting.reason.name], ['connection', 'RATE_LIMIT']);
  assert.ok(waiting.reason.until > Date.now());
  const tried = h.model.sent.length;
  for (let n = 0; n < 3; n++) assert.equal((await h.model.send({ chat: n }, { priority: 'now', connection: 'cloud' })).complete, true);
  await delay(150);
  // Neither the time nor the chat that got through lets them ask earlier.
  assert.equal(h.model.sent.length, tried + 3);
  await until(() => h.model.sent.length > tried + 3);
  limited = false;
  await h.reaches(a.id, 'done'); await h.reaches(b.id, 'done');
  assert.equal(store.size, 2);
  await h.ledger.close();
});

test('case 25: a limit is still kept after a restart', async () => {
  const directory = await folder(), first = await host({ directory });
  defineBook(first.ledger);
  first.model.reply = () => rateLimit(700);
  const { id } = await first.ledger.request(book('a'));
  const { reason } = await first.reaches(id, 'waiting');
  await first.ledger.close();
  const second = await host({ directory });
  defineBook(second.ledger);
  await second.reaches(id, 'done');
  assert.ok(second.model.sent[0].at >= reason.until - 5);
  await second.ledger.close();
});

test('case 26: without a network the work waits and says so, and goes on by itself from where it was', async () => {
  const clock = movableClock(), h = await host({ clock });
  let online = true;
  const runs = [];
  defineBook(h.ledger, { count: 4, each: one => { runs.push(one.key.at(-1)); } });
  h.model.reply = request => { if (request.chapter?.endsWith('3') && runs.filter(n => n === '3').length === 1) online = false; return online ? undefined : network(); };
  const { id } = await h.ledger.request(book('a'));
  const waiting = await h.reaches(id, 'waiting');
  assert.deepEqual([waiting.reason.name, waiting.progress.done], ['NETWORK', 2]);
  // Hours without a network are no failure.
  for (let n = 0; n < 12; n++) { clock.move(600_000); await delay(30); }
  assert.equal((await h.reaches(id, 'waiting')).reason.name, 'NETWORK');
  online = true;
  // The next chat that gets through is the sign; nobody has to press anything.
  await h.model.send({ chat: 1 }, { priority: 'now', connection: 'cloud' });
  await h.reaches(id, 'done');
  assert.deepEqual([runs.filter(n => n === '1').length, runs.filter(n => n === '2').length], [1, 1]);
  await h.ledger.close();
});

test('case 27: without a balance the other steps are not sent, and the reason is shown until it is paid', async () => {
  const h = await host({ model: { ms: 1 } });
  let paid = false;
  defineBook(h.ledger, { count: 12 });
  h.model.reply = request => paid || !request.chapter ? undefined : noBalance();
  const a = await h.ledger.request(book('a')), b = await h.ledger.request(book('b'));
  for (const { id } of [a, b]) { const work = await h.reaches(id, 'waiting'); assert.deepEqual([work.reason.code, work.reason.name, work.reason.until], ['connection', 'BALANCE', undefined]); }
  await delay(120);
  const sent = h.model.sent.length;
  assert.ok(sent <= 2);
  paid = true;
  h.seats.open('cloud');
  await h.reaches(a.id, 'done'); await h.reaches(b.id, 'done');
  // A model that is not there fails at once, and the other chapters are not sent either.
  h.model.reply = () => failure('MODEL_NOT_FOUND', 'never', { scope: 'model', status: 404 });
  const before = h.model.sent.length, c = await h.ledger.request(book('c'));
  const failed = await h.reaches(c.id, 'failed');
  assert.deepEqual([failed.reason.name, failed.missing.length, h.model.sent.length - before], ['MODEL_NOT_FOUND', 12, 1]);
  await h.ledger.close();
});

test('case 28: after a stop no request leaves, whenever it is pressed', async () => {
  const h = await host({ model: { ms: 3 }, slots: { next: 4, background: 40 } });
  defineBook(h.ledger, { count: 20, parallel: 2 });
  for (let round = 0; round < 20; round++) {
    const { id } = await h.ledger.request(book('b' + round));
    await delay(round * 2);
    await h.ledger.stop(id);
    const sent = h.model.sent.length;
    await h.reaches(id, 'stopped');
    await delay(15);
    assert.equal(h.model.sent.length, sent, 'round ' + round);
    // The app itself does not start it again, neither now nor after a restart.
    assert.equal((await h.ledger.request(book('b' + round))).state, 'stopped');
  }
  await h.ledger.close();
  const again = await host({ directory: h.directory });
  defineBook(again.ledger, { count: 20 });
  await delay(60);
  assert.equal(again.model.sent.length, 0);
  await again.ledger.request(book('b0', { by: 'learner' }));
  await again.reaches(workId('home', 'book:b0'), 'done');
  await again.ledger.close();
});

test('the failures of the Host\'s own model functions are understood as they are thrown', async () => {
  const answered = (status, text, wait) => new ProviderError(text, { status, headers: wait ? new Headers({ 'retry-after': wait }) : null });
  const cases = [
    [answered(401, 'invalid api key'), 'waiting', 'model_authentication_required', undefined],
    [answered(429, 'rate limit reached', '40'), 'waiting', 'model_rate_or_quota_limit', 40_000],
    // No model was named with this request, so its failure holds nobody else up.
    [answered(503, 'overloaded'), 'waiting', 'model_overloaded', 1, 'later'],
    [new ProviderError('socket hang up', { network: true }), 'waiting', 'model_connection_interrupted', 1],
    [answered(404, 'The model `x` does not exist'), 'failed', 'model_not_found'],
    [answered(400, 'maximum context length is 80000 tokens'), 'failed', 'model_context_exceeded'],
    [answered(400, 'maximum context length is 8000 tokens'), 'failed', 'model_window_too_small'],
  ];
  for (const [error, state, name, wait, code = 'connection'] of cases) for (const thrown of ['error', 'details']) {
    // Inside the Host the function throws; a runner outside sends the same words over HTTP.
    const h = await host(), told = new ModelFailure(failureDetails(error), error);
    defineBook(h.ledger, { count: 1 });
    h.model.reply = () => thrown === 'error' ? told : Object.assign(new Error(told.message), told.details);
    const from = Date.now(), { id } = await h.ledger.request(book('a')), work = await h.reaches(id, state);
    const label = `${name} as ${thrown}: ${JSON.stringify(work.reason ?? work.failure)}`;
    assert.equal((work.reason ?? work.failure ?? work.missing[0]?.failure)?.name, name, label);
    if (state === 'waiting') {
      assert.equal(work.reason.code, code, label);
      if (wait === undefined) assert.equal(work.reason.until, undefined, label);
      else assert.ok(work.reason.until >= from + wait, label);
    }
    await h.ledger.close();
  }
});
