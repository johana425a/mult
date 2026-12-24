/** Cases 1 to 21 of ADR 0104, by their number: reading, chats and schedules. Each
 * stands for a fault that DeepSteam has had. The work has no content here: what a
 * case asks of the real reading, the real book or the real chat is tested again
 * when that work moves to the ledger. Cases 22 to 28: background_work_breaks.test.mjs. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { monitorEventLoopDelay } from 'node:perf_hooks';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { defineWork } from '../background_runner.mjs';
import { backgroundWorkRequest } from '../background_work_http.mjs';
import { book, defineBook, defineReading, delay, folder, host, movableClock, reading, until } from './support/background_work.mjs';

/** The routes behind an address, for runners outside the Host. */
async function serve(ledgerOf, port = 0) {
  const server = createServer(async (request, response) => {
    let body = ''; for await (const part of request) body += part;
    const url = new URL(request.url, 'http://host'), away = new AbortController();
    response.on('close', () => away.abort());
    try {
      const { value } = await backgroundWorkRequest(ledgerOf(), request.method, url.pathname, url.searchParams, body ? JSON.parse(body) : undefined, away.signal);
      response.end(JSON.stringify(value));
    } catch (cause) { response.statusCode = cause.status ?? 500; response.end(JSON.stringify({ code: cause.code, message: cause.message })); }
  });
  await new Promise(resolve => server.listen(port, '127.0.0.1', resolve));
  return { address: 'http://127.0.0.1:' + server.address().port, port: server.address().port, close: () => new Promise(resolve => { server.close(resolve); server.closeAllConnections(); }) };
}

test('case 1: a chat does not wait for a full reading, and the screen learns at once how far it is', async () => {
  const h = await host({ slots: { next: 4, background: 1 } });
  defineReading(h.ledger, { page: (one, { ask }) => ask('page', { page: one.key }) });
  h.model.ms = 30;
  const scan = await h.ledger.request(reading('scan', 40)), more = await h.ledger.request(reading('other', 40));
  await until(() => h.model.sent.length > 1);
  const from = performance.now();
  await h.model.send({ chat: 1 }, { priority: 'now', connection: 'cloud' });
  assert.ok(performance.now() - from < 500);
  const look = performance.now(), shown = h.ledger.get(scan.id);
  assert.ok(performance.now() - look < 100);
  assert.equal(shown.progress.total, 40);
  assert.ok(shown.progress.done < 40);
  await h.ledger.stop(scan.id); await h.ledger.stop(more.id); await h.ledger.close();
});

test('case 2: looking at one file is not behind a scan of 300 pages', async () => {
  const h = await host({ slots: { next: 4, background: 1 } });
  defineReading(h.ledger, { page: () => delay(5) });
  const scan = await h.ledger.request(reading('scan', 300)), waiting = await h.ledger.request(reading('queued', 300));
  const one = await h.ledger.request(reading('one', 1, { priority: 'now' }));
  await h.reaches(one.id, 'done', 3000);
  assert.equal(h.state(scan.id), 'running');
  // Work already in the queue moves up when somebody opens the page.
  await h.ledger.request(reading('queued', 300, { priority: 'now', wanted_by: 'page' }));
  assert.equal(h.state(waiting.id), 'running');
  await h.ledger.stop(scan.id); await h.ledger.stop(waiting.id); await h.ledger.close();
});

test('case 3: the same content in five places is read once', async () => {
  const h = await host();
  const reads = defineReading(h.ledger, { page: () => delay(5) });
  const works = await Promise.all(['a', 'b', 'c', 'd', 'e'].map(place => h.ledger.request(reading('same', 4, { wanted_by: 'course:' + place }))));
  assert.equal(new Set(works.map(work => work.id)).size, 1);
  await h.reaches(works[0].id, 'done');
  const sixth = await h.ledger.request(reading('same', 4, { wanted_by: 'course:f' }));
  assert.equal(sixth.state, 'done');
  assert.equal(reads.length, 4);
  // Two at the same moment, while the first of them is still being written to the disk.
  for (let n = 0; n < 40; n++) {
    const [{ id }] = await Promise.all(['a', 'b'].map(place => h.ledger.request(reading('pair' + n, 1, { wanted_by: 'course:' + place }))));
    await h.reaches(id, 'done');
  }
  assert.equal(reads.length, 44);
  await h.ledger.close();
});

test('case 4: when the first reader gives up, those who wait go on and nothing is read twice', async () => {
  const h = await host();
  const reads = defineReading(h.ledger, { page: () => delay(10) });
  const { id } = await h.ledger.request(reading('same', 5, { wanted_by: 'first' }));
  await h.ledger.request(reading('same', 5, { wanted_by: 'second' }));
  await until(() => reads.length === 2);
  await h.ledger.leave(id, { wanted_by: 'first' });
  await h.reaches(id, 'done');
  assert.deepEqual(reads.length, 5);
  await h.ledger.close();

  // The first one was a runner whose process hangs: the next grant goes on from its pages.
  const other = await host({ leaseMs: 1500 });
  const claim = boot => other.ledger.claim({ runner: boot, boot, kinds: ['read'], wait_ms: 5000 });
  const first = claim('one'), work = await other.ledger.request(reading('same', 2)), grant = await first;
  await other.ledger.plan(work.id, grant.number, [{ key: 'p1' }, { key: 'p2' }]);
  await other.ledger.next(work.id, grant.number); await other.ledger.done(work.id, grant.number, 'p1', 'text');
  await other.ledger.next(work.id, grant.number);
  const second = await claim('two');
  assert.ok(second.number > grant.number);
  // It plans again and finds the finished page.
  assert.equal((await other.ledger.next(work.id, second.number)).do, 'plan');
  await other.ledger.plan(work.id, second.number, [{ key: 'p1' }, { key: 'p2' }]);
  assert.equal((await other.ledger.next(work.id, second.number)).step.key, 'p2');
  await assert.rejects(other.ledger.done(work.id, grant.number, 'p2', 'late'), cause => cause.code === 'WORK_NUMBER_OLD');
  await other.ledger.close();
});

test('case 5: who stops waiting gives the place back and does not take a turn later', async () => {
  const h = await host({ describe: () => ({ limit: 2 }), slots: { next: 4, background: 2 } });
  h.model.ms = 60;
  const reads = defineReading(h.ledger, { page: (one, { ask }) => ask('page', { page: one.key }) });
  const two = [await h.ledger.request(reading('a', 1)), await h.ledger.request(reading('b', 1))], c = await h.ledger.request(reading('c', 1));
  const { what } = await until(() => h.seats.list().find(entry => entry.waiting));
  const a = two.find(({ id }) => id !== what), b = two.find(({ id }) => id === what);
  assert.equal(h.ledger.get(b.id).reason.code, 'seat');
  await h.ledger.leave(b.id, { wanted_by: 'library' }); await h.ledger.leave(c.id, { wanted_by: 'library' });
  await h.reaches(a.id, 'done'); await h.reaches(b.id, 'stopped');
  await delay(100);
  assert.deepEqual([h.model.sent.length, reads.length, h.state(c.id), h.seats.list()], [1, 2, 'stopped', []]);
  // Given up by all is not forbidden: it is read when somebody asks again.
  await h.ledger.request(reading('c', 1));
  await h.reaches(c.id, 'done');
  await h.ledger.close();
});

test('case 6: a document that failed is not read again with each question, and who asks hears of the failure first', async () => {
  const h = await host();
  const reads = defineReading(h.ledger, { page: () => { throw Object.assign(new Error('The file is encrypted.'), { code: 'DOCUMENT_ENCRYPTED' }); } });
  const { id } = await h.ledger.request(reading('locked', 1));
  await h.reaches(id, 'failed');
  for (let n = 0; n < 5; n++) {
    const told = await h.ledger.request(reading('locked', 1, { wanted_by: 'question:' + n }));
    assert.deepEqual([told.state, told.reason.name, told.reason.message], ['failed', 'DOCUMENT_ENCRYPTED', 'The file is encrypted.']);
  }
  assert.equal(reads.length, 1);
  await h.ledger.request(reading('locked', 1, { by: 'learner' }));
  await until(() => reads.length === 2);
  await h.ledger.close();
});

test('case 7: work uses the workspace of who asked, and nobody else sees it', async () => {
  const h = await host(), seen = [];
  defineReading(h.ledger, { page: (one, { workspace }) => { seen.push(workspace); } });
  const mine = await h.ledger.request(reading('same', 1, { workspace: 'mei' })), yours = await h.ledger.request(reading('same', 1, { workspace: 'ken' }));
  assert.notEqual(mine.id, yours.id);
  await h.reaches(mine.id, 'done'); await h.reaches(yours.id, 'done');
  assert.deepEqual(seen.sort(), ['ken', 'mei']);
  assert.deepEqual(h.ledger.list({ workspace: 'ken' }).map(work => work.id), [yours.id]);
  for (const call of [() => h.ledger.get(mine.id, { workspace: 'ken' }), () => h.ledger.completed(mine.id, { workspace: 'ken' }), () => h.ledger.stop(mine.id, { workspace: 'ken' })])
    await assert.rejects(async () => call(), cause => cause.code === 'WORK_MISSING' && cause.status === 404);
  await h.ledger.close();
});

test('case 8: a paid answer is kept when nobody waits any more, and what was not sent is dropped', async () => {
  const h = await host({ describe: () => ({ limit: 1 }) });
  h.model.ms = 50;
  defineReading(h.ledger, { parallel: 3, page: (one, { ask }) => ask('page', { page: one.key }) });
  const { id } = await h.ledger.request(reading('scan', 3));
  await until(() => h.model.open === 1 && h.seats.list().filter(entry => entry.waiting).length === 2);
  await h.ledger.leave(id, { wanted_by: 'library' });
  const ended = await h.reaches(id, 'stopped');
  assert.deepEqual([ended.stopped_by, h.model.sent.length, h.model.answered.length, h.model.cut], ['nobody', 1, 1, 0]);
  await h.ledger.request(reading('scan', 3));
  await h.reaches(id, 'done');
  assert.equal(h.model.sent.length, 3);
  // The last one leaves while the request is being noted: it is not sent.
  const noted = await h.ledger.request(reading('noted', 1)), before = h.model.sent.length;
  while (!h.ledger.get(noted.id).model_calls.asked) await new Promise(setImmediate);
  await h.ledger.leave(noted.id, { wanted_by: 'library' });
  await h.reaches(noted.id, 'stopped');
  assert.equal(h.model.sent.length, before);
  // Nor is anything sent after it at any other moment.
  h.model.ms = 2;
  for (let n = 0; n < 25; n++) {
    const work = await h.ledger.request(reading('left' + n, 40));
    await delay(n % 9);
    const leaving = h.ledger.leave(work.id, { wanted_by: 'library' }), sent = h.model.sent.length;
    await leaving; await h.reaches(work.id, 'stopped');
    assert.equal(h.model.sent.length, sent, 'round ' + n);
  }
  await h.ledger.close();
});

test('case 9: what is read so far can be used, and only whole pages are given out', async () => {
  const h = await host();
  let letGo; const held = new Promise(resolve => { letGo = resolve; });
  defineReading(h.ledger, { page: async (one, { progress }) => { if (one.key.endsWith('3')) { progress({ done: 1, total: 2, text: 'half of the page' }); await held; } } });
  const { id } = await h.ledger.request(reading('scan', 4));
  await until(() => h.ledger.get(id).progress.step);
  assert.deepEqual((await h.ledger.completed(id)).map(page => page.result), ['text of scan/page-1', 'text of scan/page-2']);
  assert.deepEqual(h.ledger.get(id).progress, { done: 2, total: 4, step: { done: 1, total: 2, text: 'half of the page' } });
  letGo(); await h.reaches(id, 'done');
  await h.ledger.close();
});

test('case 10: deleting a draft, goal or conversation ends its own work only', async () => {
  const h = await host();
  const reads = defineReading(h.ledger, { page: () => delay(8) });
  const own = await h.ledger.request(reading('own', 30, { wanted_by: 'draft:1' }));
  const shared = await h.ledger.request(reading('shared', 10, { wanted_by: 'draft:1' }));
  await h.ledger.request(reading('shared', 10, { wanted_by: 'conversation:2' }));
  await until(() => reads.length > 3);
  await h.ledger.forget('draft:1');
  await h.reaches(own.id, 'stopped');
  assert.deepEqual(h.ledger.get(shared.id).wanted_by, ['conversation:2']);
  await h.reaches(shared.id, 'done');
  assert.ok(reads.filter(key => key.startsWith('own')).length < 30);
  await h.ledger.close();
});

test('case 10: of two who wait, one stops: the other gets it, and when that one stops too it ends, also after a restart', async () => {
  // Issue 59: a conversation and a book share the notes on one material.
  const directory = await folder();
  let h = await host({ directory }), reads = defineReading(h.ledger, { page: () => delay(20) });
  const { id } = await h.ledger.request(reading('same', 30, { wanted_by: 'conversation:a' }));
  await h.ledger.request(reading('same', 30, { wanted_by: 'book:b' }));
  await until(() => reads.length > 2);
  await h.ledger.leave(id, { wanted_by: 'conversation:a' });
  await h.ledger.close();

  h = await host({ directory }); reads = defineReading(h.ledger, { page: () => delay(20) });
  assert.deepEqual(h.ledger.get(id).wanted_by, ['book:b']);
  await until(() => reads.length > 2);
  await h.ledger.leave(id, { wanted_by: 'book:b' });
  await h.reaches(id, 'stopped');
  assert.ok(reads.length < 20);
  await h.ledger.close();

  h = await host({ directory }); reads = defineReading(h.ledger, { page: () => delay(20) });
  await delay(150);
  assert.deepEqual([h.ledger.get(id).state, reads.length], ['stopped', 0]);
  await h.ledger.close();
});

test('case 11: a changed file is read again, the others are not opened', async () => {
  const h = await host(), opened = [];
  defineWork(h.ledger, 'sync', {
    steps: ({ input }) => input.files.map(([name, hash]) => ({ key: name + '@' + hash })), product: ({ input, result }) => result(input.files.at(-1).join('@')),
    run: async one => { opened.push(one.key); await delay(10); return 1; },
  });
  const sync = files => h.ledger.request({ workspace: 'home', key: 'sync:kb', kind: 'sync', input: { files }, targets: ['library:kb'], wanted_by: 'library' });
  const { id } = await sync([['a', 1], ['b', 1], ['c', 1]]);
  await h.reaches(id, 'done'); opened.length = 0;
  await sync([['a', 1], ['b', 2], ['c', 1]]);
  await until(() => opened.length === 1);
  // A change during the run follows after it, not beside it.
  const during = await sync([['a', 1], ['b', 2], ['c', 3]]);
  assert.equal(during.state, 'running');
  await until(() => h.state(id) === 'done' && h.ledger.get(id).round === 3);
  assert.deepEqual(opened, ['b@2', 'c@3']);
  await h.ledger.close();
});

test('case 12: the ledger itself keeps the event loop free, also with 300 pages and forty waiting works', async () => {
  const h = await host({ slots: { next: 4, background: 3 } });
  const text = 'x'.repeat(3000), delays = monitorEventLoopDelay({ resolution: 5 });
  defineWork(h.ledger, 'read', { parallel: 4, steps: ({ input }) => Array.from({ length: input.pages }, (_, n) => ({ key: `${input.hash}/${n}` })), run: async () => { await delay(1); return text; }, product: ({ input, result }) => result(`${input.hash}/${input.pages - 1}`) });
  for (let n = 0; n < 40; n++) await h.ledger.request(reading('small' + n, 300));
  delays.enable();
  const big = await h.ledger.request(reading('big', 300, { priority: 'next' }));
  await h.reaches(big.id, 'done', 60_000);
  delays.disable();
  assert.ok(delays.percentile(99) / 1e6 < 100, `held for ${Math.round(delays.percentile(99) / 1e6)} ms`);
  await h.ledger.close();
});

test('case 13: closing the app in the middle of a scan loses the page under way and no more', async () => {
  const directory = await folder();
  const first = await host({ directory });
  const before = defineReading(first.ledger, { page: () => delay(20) });
  const { id } = await first.ledger.request(reading('scan', 8));
  await until(() => before.length === 4);
  await first.ledger.close();
  const second = await host({ directory });
  const after = defineReading(second.ledger, { page: () => delay(1) });
  await second.reaches(id, 'done');
  assert.ok(before.length + after.length <= 9, `${before.length} + ${after.length}`);
  assert.deepEqual([...new Set([...before, ...after])].length, 8);
  await second.ledger.close();
});

test('case 11: what was broken off goes before the work that waited for it', async () => {
  const directory = await folder(), run = { runner: 'tutor', kinds: ['read'], wait_ms: 5000 };
  let h = await host({ directory });
  const claim = h.ledger.claim({ ...run, boot: '1' });
  const making = await h.ledger.request(reading('new', 2, { targets: ['library:one'] }));
  await claim; await delay(5);
  await h.ledger.request(reading('added', 2, { targets: ['library:one'] }));
  // Only the backend is gone, and then the whole app, with and without a farewell.
  for (const [boot, close] of [['2', () => {}], ['3', async () => { await h.ledger.close(); h = await host({ directory }); }], ['4', async () => { h = await host({ directory }); }]]) {
    await close();
    assert.equal((await h.ledger.claim({ ...run, boot })).id, making.id, boot);
  }
  await h.ledger.close();
});

test('case 14: a sleep of hours takes nobody\'s right away, silence while awake does', async () => {
  const clock = movableClock(), h = await host({ clock, leaseMs: 1000 });
  const claim = h.ledger.claim({ runner: 'tutor', boot: '1', kinds: ['read'], wait_ms: 5000 });
  const { id } = await h.ledger.request(reading('scan', 2)), { number } = await claim;
  for (let n = 0; n < 5; n++) { clock.move(3 * 3_600_000); await delay(25); }
  assert.deepEqual([h.state(id), h.ledger.mayWrite('document-text:scan', number)], ['running', true]);
  await h.ledger.renew(id, number);
  const from = Date.now();
  await h.reaches(id, 'waiting');
  assert.ok(Date.now() - from >= 750);
  assert.equal(h.ledger.get(id).reason.code, 'runner');
  await h.ledger.close();
});

test('case 15: the end of only the backend or only the Host leaves no "running" behind and loses no page', async t => {
  const directory = await folder(), options = { directory, leaseMs: 20_000 };
  let h = await host(options);
  const server = await serve(() => h.ledger);
  const outside = (...args) => { const child = spawn(process.execPath, [fileURLToPath(new URL('./support/background_work_outside.mjs', import.meta.url)), server.address, ...args], { stdio: ['ignore', 'pipe', 'inherit'] }); t.after(() => child.kill('SIGKILL')); child.read = []; child.stdout.on('data', part => child.read.push(...String(part).trim().split('\n'))); return child; };
  const first = outside('5', '3');
  const { id } = await h.ledger.request(reading('scan', 6));
  await until(() => first.read.length === 3);
  // Only the backend ends. A new one says so by its first claim, before the lease is over.
  first.kill('SIGKILL');
  const from = Date.now(), second = outside('60');
  await until(() => second.read.length === 1, 'the new backend', 10_000);
  assert.ok(Date.now() - from < 10_000);
  assert.equal(second.read[0], 'scan/page-3');
  assert.equal((await h.ledger.completed(id)).length, 2);
  // Only the Host ends, without a close. The runner goes on with its number.
  const { number } = JSON.parse(await readFile(join(directory, id, 'work.json'), 'utf8')).grant;
  await until(() => second.read.length === 2);
  const next = await host(options);
  h = next;
  assert.equal(h.state(id), 'running');
  const work = await h.reaches(id, 'done', 10_000);
  assert.deepEqual(work.progress, { done: 6, total: 6 });
  assert.deepEqual([...first.read, ...second.read], [1, 2, 3, 3, 4, 5, 6].map(n => 'scan/page-' + n));
  assert.ok(number > 0);
  second.kill('SIGKILL'); await server.close(); await h.ledger.close();
});

test('case 16: a question sent while the last answer is being stopped waits its turn, and the stopped answer writes nothing more', async () => {
  const h = await host({ stopGraceMs: 60 }), written = [];
  defineWork(h.ledger, 'answer', {
    steps: () => [{ key: 'answer' }], product: ({ result }) => result('answer'),
    run: async (one, { input, write }) => {
      for (let n = 0; n < 12; n++) { await delay(15); await write(() => written.push(input.question)); }
      return 1;
    },
  });
  const ask = question => h.ledger.request({ workspace: 'home', key: 'turn:' + question, kind: 'answer', input: { question }, targets: ['conversation:1'], priority: 'now', wanted_by: 'conversation:1' });
  const one = await ask('one');
  await until(() => written.length === 2);
  const before = written.length, [stopping, two] = await Promise.all([h.ledger.stop(one.id), ask('two')]);
  assert.equal(stopping.state, 'stopping');
  assert.ok(['waiting', 'running'].includes(two.state));
  await h.reaches(two.id, 'done');
  assert.equal(h.state(one.id), 'stopped');
  const from = written.indexOf('two');
  assert.deepEqual(written.slice(from), Array(12).fill('two'));
  assert.ok(from <= before + 1);
  await h.ledger.close();
});

test('case 17: no model is asked without a visible work that says so', async () => {
  const h = await host();
  defineBook(h.ledger);
  for (const priority of ['background', 'next']) await assert.rejects(h.model.send({}, { priority, connection: 'cloud' }), cause => cause.code === 'SEAT_UNNAMED');
  const { id } = await h.ledger.request(book('a'));
  const work = await h.reaches(id, 'done');
  assert.ok(h.model.sent.every(call => call.what === id));
  assert.equal(work.model_calls.asked, h.model.sent.length);
  // Nothing goes on after the end, and a runner that has ended cannot ask either.
  await delay(100);
  assert.equal(h.model.sent.length, 3);
  await assert.rejects(h.ledger.ask(id, 1, { step: 'a//chapter-1', request: {} }), cause => cause.code === 'WORK_NUMBER_OLD');
  await h.ledger.close();
});

test('case 18: a time that passed while the app was closed is run once, also after a break in between', async () => {
  const directory = await folder(), runs = [];
  const start = async run => { const h = await host({ directory }); defineWork(h.ledger, 'daily', { steps: ({ input }) => [{ key: 'ask@' + input.at }], product: ({ input, result }) => result('ask@' + input.at), run }); return h; };
  const due = (ledger, at) => ledger.request({ workspace: 'home', key: 'schedule:7', kind: 'daily', input: { at }, occurrence: at, wanted_by: 'schedule:7' });
  let h = await start(one => { runs.push(one.key); return 1; });
  // Three times have passed. The latest is named, by two clocks at once, and the older ones do not follow.
  const [{ id }] = await Promise.all([due(h.ledger, 30), due(h.ledger, 30)]);
  await due(h.ledger, 10); await due(h.ledger, 20);
  await h.reaches(id, 'done');
  assert.deepEqual(runs, ['ask@30']);
  await h.ledger.close();
  h = await start(one => { runs.push(one.key); return new Promise(() => {}); });
  assert.equal((await due(h.ledger, 30)).state, 'done');
  // The app ends between the start of the question and the note that it was asked.
  await due(h.ledger, 40);
  await until(() => runs.at(-1) === 'ask@40'); await delay(20);
  h = await start(one => { runs.push(one.key + ' again'); return 1; });
  await due(h.ledger, 40);
  await h.reaches(id, 'done');
  await due(h.ledger, 40); await due(h.ledger, 30);
  await delay(40);
  assert.deepEqual(runs, ['ask@30', 'ask@40', 'ask@40 again']);
  await h.ledger.close();
});

test('case 19: waiting for the learner\'s answer is no failure and lasts over a restart', async () => {
  const directory = await folder(), got = [];
  const start = async () => { const h = await host({ directory }); defineWork(h.ledger, 'goal', { steps: () => [{ key: 'plan' }], product: ({ result }) => result('plan'), run: (one, { question }) => { const answer = question('level', { text: 'How much do you know?' }); got.push(answer); return answer; } }); return h; };
  let h = await start();
  const { id } = await h.ledger.request({ workspace: 'home', key: 'goal:1', kind: 'goal', wanted_by: 'goal:1' });
  await h.reaches(id, 'waiting'); await h.ledger.close();
  h = await start();
  await delay(60);
  const waiting = h.ledger.get(id);
  assert.deepEqual([waiting.state, waiting.reason, waiting.missing], ['waiting', { code: 'question', name: 'level', question: { text: 'How much do you know?' } }, []]);
  await assert.rejects(h.ledger.answer(id, { name: 'other', answer: 1, workspace: 'home' }), cause => cause.code === 'WORK_ANSWER_INVALID');
  await h.ledger.answer(id, { name: 'level', answer: { from: 'zero' }, workspace: 'home' });
  assert.deepEqual((await h.reaches(id, 'done')).result, { from: 'zero' });
  assert.deepEqual(got, [{ from: 'zero' }]);
  await h.ledger.close();
});

test('case 20: the end is told after the result is saved, and the right to write is returned last', async () => {
  const h = await host(), order = [];
  defineBook(h.ledger, { count: 1 });
  h.ledger.onFinished(async work => {
    order.push('told', h.ledger.mayWrite('book:a', numbers.at(-1)) || h.state(next.id));
    order.push(JSON.parse(await readFile(join(h.directory, work.id, 'work.json'), 'utf8')).state);
  });
  const numbers = [];
  defineWork(h.ledger, 'index', { steps: () => [{ key: 's' }], product: () => null, run: () => { order.push('next writer'); return 1; } });
  const { id } = await h.ledger.request(book('a')), next = await h.ledger.request({ ...book('a'), key: 'index:a', kind: 'index' });
  await h.reaches(id, 'done'); await until(() => order.length >= 4);
  assert.deepEqual(order.slice(0, 2), ['told', 'waiting']);
  assert.ok(order.indexOf('next writer') > 1);
  assert.equal(order.find((entry, at) => at > 1 && entry !== 'next writer'), 'done');
  await h.ledger.close();
  // A notice that nobody took is given again after the start, a taken one is not.
  const directory = await folder(), told = [];
  const quiet = await host({ directory }); defineBook(quiet.ledger, { count: 1 });
  const work = await quiet.ledger.request(book('b')); await quiet.reaches(work.id, 'done'); await quiet.ledger.close();
  for (let n = 0; n < 2; n++) { const again = await host({ directory }); again.ledger.onFinished(one => { told.push(one.title); }); await delay(40); await again.ledger.close(); }
  assert.deepEqual(told, ['b']);
});

test('case 21: a book deleted while it is written does not come back, also when the app ends meanwhile', async () => {
  const directory = await folder(), h = await host({ directory }), store = defineBook(h.ledger, { count: 30 });
  h.model.ms = 10;
  const writing = await h.ledger.request(book('a')), waiting = await h.ledger.request({ ...book('a'), key: 'index:a' });
  await until(() => store.get('a'));
  const removing = h.ledger.remove('book:a');
  await assert.rejects(h.ledger.request({ ...book('a'), wanted_by: 'late' }), cause => cause.code === 'WORK_TARGET_REMOVED');
  await removing;
  store.delete('a');
  await delay(80);
  assert.equal(store.has('a'), false);
  for (const { id } of [writing, waiting]) assert.throws(() => h.ledger.get(id), cause => cause.code === 'WORK_MISSING');
  // The app ends right after the deletion was noted and before the work was ended:
  // its runner does not listen, so the deletion waits for it.
  defineWork(h.ledger, 'stubborn', { steps: () => [{ key: 's' }], product: () => null, run: () => new Promise(() => {}) });
  const second = await h.ledger.request({ ...book('b'), kind: 'stubborn' });
  await until(() => h.ledger.get(second.id).steps[0]?.state === 'running');
  void h.ledger.remove('book:b').catch(() => {});
  await until(async () => (await readFile(join(directory, 'ledger.json'), 'utf8')).includes('book:b'));
  const again = await host({ directory });
  assert.deepEqual(again.ledger.list(), []);
  assert.throws(() => again.ledger.get(second.id), cause => cause.code === 'WORK_MISSING');
  await again.ledger.close(); await h.ledger.settled(second.id);
});
