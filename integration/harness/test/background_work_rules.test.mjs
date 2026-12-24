/** The four rules of the one scheduler (ADR 0104), with work that has no content. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { createSeats, SEAT_NEEDED } from '../background_seats.mjs';
import { defineWork } from '../background_runner.mjs';
import { workId } from '../background_work.mjs';
import { book, defineBook, delay, failure, folder, host, movableClock, rateLimit, until } from './support/background_work.mjs';

const code = name => cause => cause.code === name || (() => { throw cause; })();

test('rule 1: work that names the same data runs one after another, other work beside it', async () => {
  const h = await host({ slots: { next: 4, background: 9 } });
  const open = { 'goal:7': 0, 'goal:8': 0 }, most = { 'goal:7': 0, 'goal:8': 0 }, ran = [];
  let beside = false;
  defineWork(h.ledger, 'plain', {
    steps: () => [{ key: 'a' }, { key: 'b' }], product: ({ result }) => result('b'),
    run: async (one, { input }) => {
      ran.push(input.target);
      most[input.target] = Math.max(most[input.target], ++open[input.target]);
      beside ||= open['goal:7'] > 0 && open['goal:8'] > 0;
      await delay(15);
      open[input.target]--;
      return 1;
    },
  });
  const works = await Promise.all(['goal:7', 'goal:7', 'goal:7', 'goal:8'].map((target, n) => h.ledger.request({ workspace: 'home', key: 'k' + n, kind: 'plain', input: { target, n }, targets: [target], wanted_by: 'x' })));
  for (const { id } of works) await h.reaches(id, 'done');
  assert.deepEqual([ran.length, most, beside], [8, { 'goal:7': 1, 'goal:8': 1 }, true]);
  await h.ledger.close();
});

test('rule 1: the number of a grant grows, and an old number is refused everywhere', async () => {
  const h = await host({ stopGraceMs: 40 });
  const late = [], numbers = [];
  let first = true, letGo;
  const held = new Promise(resolve => { letGo = resolve; });
  defineWork(h.ledger, 'stubborn', {
    steps: () => [{ key: 'only' }], product: ({ number }) => numbers.length > 1 && numbers.at(-1) === number ? 'made' : null,
    run: async (one, context) => {
      numbers.push(context.number);
      if (!first) return 'second';
      first = false;
      await held; // does not listen to the stop
      late.push(await context.write(() => 'overwritten').then(() => 'written', cause => cause.code));
      return 'first';
    },
  });
  const spec = { workspace: 'home', key: 'one', kind: 'stubborn', targets: ['goal:1'], wanted_by: 'x', by: 'learner' };
  const { id } = await h.ledger.request(spec);
  await until(() => numbers.length === 1);
  assert.equal(h.ledger.mayWrite('goal:1', numbers[0]), true);
  await h.ledger.stop(id);
  assert.equal(h.ledger.mayWrite('goal:1', numbers[0]), false);
  assert.equal((await h.reaches(id, 'stopped')).reason.code, 'not_confirmed');
  await h.ledger.request(spec);
  await h.reaches(id, 'done');
  letGo();
  await until(() => late.length);
  assert.deepEqual(late, ['WORK_NUMBER_OLD']);
  assert.ok(numbers[1] > numbers[0]);
  assert.equal(await h.ledger.result(id, 'only'), 'second');
  await h.ledger.close();
});

test('rule 1: a write that has begun ends before the next writer begins, also when its runner does not listen', async () => {
  const h = await host({ stopGraceMs: 30 }), order = [];
  defineWork(h.ledger, 'slow', { steps: () => [{ key: 's' }], product: () => null, run: (one, { write }) => write(async () => { order.push('begins'); await delay(150); order.push('ends'); }) });
  defineWork(h.ledger, 'other', { steps: () => [{ key: 's' }], product: () => null, run: () => { order.push('next writer'); } });
  const { id } = await h.ledger.request({ workspace: 'home', key: 'a', kind: 'slow', targets: ['goal:1'], wanted_by: 'x' });
  await h.ledger.request({ workspace: 'home', key: 'b', kind: 'other', targets: ['goal:1'], wanted_by: 'x' });
  await until(() => order.length);
  await h.ledger.stop(id);
  await until(() => order.length === 3);
  assert.deepEqual(order, ['begins', 'ends', 'next writer']);
  await h.ledger.close();
});

test('rule 1: a runner that did not listen to the end of the app writes nothing after it', async () => {
  const h = await host({ closeMs: 30 });
  let late;
  defineWork(h.ledger, 'stubborn', { steps: () => [{ key: 's' }], product: () => null, run: async (one, { write }) => { await delay(90); late = await write(() => 'written').catch(cause => cause.code); } });
  const { id } = await h.ledger.request({ workspace: 'home', key: 'a', kind: 'stubborn', targets: ['goal:1'], wanted_by: 'x' });
  await until(() => h.ledger.get(id).steps[0]?.state === 'running');
  await h.ledger.close();
  await until(() => late);
  assert.equal(late, 'WORK_NUMBER_OLD');
  const again = await host({ directory: h.directory });
  assert.deepEqual([h.ledger.get(id).state, again.ledger.get(id).steps[0].state], ['queued', 'queued']);
  await again.ledger.close();
});

test('rule 1: numbers go on growing after a restart, a lost ledger file and a clock that was put back', async () => {
  const clock = movableClock(), directory = await folder(), numbers = [];
  for (const [n, change] of [() => {}, () => clock.move(-86_400_000), () => writeFile(join(directory, 'ledger.json'), '{"num')].entries()) {
    await change();
    const h = await host({ directory, clock });
    defineWork(h.ledger, 'plain', { steps: () => [{ key: 'a' }], run: (one, { number }) => { numbers.push(number); }, product: ({ number }) => numbers.at(-1) === number || null });
    const { id } = await h.ledger.request({ workspace: 'home', key: 'k' + n, kind: 'plain', wanted_by: 'x' });
    await h.reaches(id, 'done');
    await h.ledger.close();
  }
  assert.deepEqual(numbers, [...numbers].sort((a, b) => a - b));
  assert.equal(new Set(numbers).size, 3);
});

test('rule 1: two pieces of work with several targets cannot wait for each other for ever', async () => {
  const h = await host({ slots: { next: 4, background: 9 } });
  const ran = [];
  defineWork(h.ledger, 'plain', { steps: () => [{ key: 'a' }, { key: 'b' }], run: async (one, { input }) => { ran.push(input.n); await delay(5); }, product: ({ input }) => ran.filter(n => n === input.n).length === 2 || null });
  const targets = [['a:1', 'b:1'], ['b:1', 'a:1'], ['b:1', 'c:1'], ['c:1', 'a:1']];
  const works = await Promise.all(targets.map((names, n) => h.ledger.request({ workspace: 'home', key: 'k' + n, kind: 'plain', input: { n }, targets: names, wanted_by: 'x' })));
  for (const { id } of works) await h.reaches(id, 'done');
  await h.ledger.close();
});

test('rule 1: work that needs other work gives everything back meanwhile, and a circle is refused', async () => {
  const h = await host({ slots: { next: 1, background: 1 } });
  const seen = [];
  defineWork(h.ledger, 'text', { steps: () => [{ key: 'read' }], run: async () => { await delay(60); return 'the text'; }, product: ({ result }) => result('read') });
  defineWork(h.ledger, 'book', {
    steps: () => [{ key: 'write' }], product: ({ result }) => result('write'),
    run: async (one, { need }) => { const text = await need({ key: 'text', kind: 'text', targets: ['book:1'] }); seen.push(text.state); return text.result; },
  });
  const { id } = await h.ledger.request({ workspace: 'home', key: 'book', kind: 'book', targets: ['book:1'], wanted_by: 'x', priority: 'next' });
  const waiting = await h.reaches(id, 'waiting');
  assert.deepEqual(waiting.reason, { code: 'other_work', on: workId('home', 'text') });
  // Whoever waits lends its own place in the order, also when that changes.
  assert.equal(h.ledger.get(workId('home', 'text')).priority, 'next');
  await h.ledger.request({ workspace: 'home', key: 'book', kind: 'book', targets: ['book:1'], wanted_by: 'page', priority: 'now' });
  assert.equal(h.ledger.get(workId('home', 'text')).priority, 'now');
  assert.equal((await h.reaches(id, 'done')).result, 'the text');
  assert.deepEqual(seen, ['done']);

  for (const [own, other] of [['left', 'right'], ['right', 'left']]) defineWork(h.ledger, own, { steps: () => [{ key: 's' }], product: () => null, run: (one, { need }) => need({ key: other, kind: other }) });
  const left = await h.ledger.request({ workspace: 'home', key: 'left', kind: 'left', wanted_by: 'x' });
  assert.equal((await h.reaches(left.id, 'failed')).reason.name, 'WORK_RESULT_NOT_OPENED');
  assert.equal(h.ledger.get(workId('home', 'right')).reason.name, 'WORK_CYCLE');
  await h.ledger.close();
});

test('rule 2: after a failure only the missing steps run, and paid answers are used again', async () => {
  const h = await host();
  let broken = true;
  const runs = [];
  const store = defineBook(h.ledger, { each: one => { runs.push(one.key); } });
  h.model.reply = request => broken && request.chapter.endsWith('2') ? failure('REFUSED', 'never', { scope: 'request', status: 400 }) : undefined;
  const { id } = await h.ledger.request(book('a'));
  const failed = await h.reaches(id, 'failed');
  assert.equal(failed.reason.name, 'REFUSED');
  assert.deepEqual(failed.missing.map(step => step.key), ['a//chapter-2']);
  assert.deepEqual(failed.progress, { done: 2, total: 3 });
  broken = false; runs.length = 0;
  await h.ledger.request(book('a', { by: 'learner' }));
  await h.reaches(id, 'done');
  assert.deepEqual(runs, ['a//chapter-2']);
  assert.equal(h.model.answered.length, 3);
  // The file of the book is lost: it is made again from the answers on disk.
  store.clear();
  assert.equal((await h.ledger.request(book('a', { gone: true }))).state, 'running');
  await h.reaches(id, 'done');
  assert.equal(Object.keys(store.get('a')).length, 4);
  assert.equal(h.model.sent.length, 4);
  await h.ledger.close();
});

test('rule 2: a result that reached the disk just before the app ended is not made again', async () => {
  const first = await host();
  defineBook(first.ledger);
  const { id } = await first.ledger.request(book('a'));
  await first.reaches(id, 'done'); await first.ledger.close();
  // The state as a kill leaves it: the result file is there, the ledger does not know yet.
  const file = join(first.directory, id, 'work.json'), work = JSON.parse(await readFile(file, 'utf8'));
  Object.assign(work, { state: 'running', finished_at: null, grant: { number: work.since, runner: null } });
  Object.assign(work.steps[1], { state: 'running', starts: 1 });
  await writeFile(file, JSON.stringify(work));
  const second = await host({ directory: first.directory }), runs = [];
  defineWork(second.ledger, 'book', { steps: ({ input }) => [1, 2, 3].map(n => ({ key: `${input.book}//chapter-${n}` })), run: one => { runs.push(one.key); }, product: () => 1 });
  await second.reaches(id, 'done');
  assert.deepEqual(runs, []);
  await second.ledger.close();
});

test('rule 2: nothing starts before it is on disk, and forty requests at the same moment all end', async () => {
  const h = await host({ slots: { next: 4, background: 40 } });
  defineWork(h.ledger, 'plain', { steps: () => [{ key: 'a' }], run: () => 1, product: ({ result }) => result('a') });
  const works = await Promise.all(Array.from({ length: 40 }, (_, n) => h.ledger.request({ workspace: 'home', key: 'k' + n, kind: 'plain', wanted_by: 'x' })));
  for (const { id } of works) await h.reaches(id, 'done', 5000);
  // A moment in which the ledger looks for work while a new one is still being written.
  const arriving = h.ledger.request({ workspace: 'home', key: 'new', kind: 'plain', wanted_by: 'x' });
  h.ledger.define('something', () => {});
  await h.reaches((await arriving).id, 'done', 5000);
  await h.ledger.close();
});

test('rule 2: an answer cut at its length is never taken for a whole one', async () => {
  const h = await host();
  const got = [];
  defineWork(h.ledger, 'plain', {
    steps: () => [{ key: 'strict' }, { key: 'careful' }], product: () => null,
    run: async (one, { ask }) => { got.push((await ask('q', { one: 1 }, { allow_cut: one.key === 'careful' })).complete); },
  });
  h.model.reply = () => ({ complete: false, finish: 'length', text: 'half an ans' });
  const { id } = await h.ledger.request({ workspace: 'home', key: 'k', kind: 'plain', wanted_by: 'x' });
  const ended = await h.reaches(id, 'failed');
  assert.deepEqual(ended.steps.map(step => step.failure?.name ?? step.state), ['WORK_ANSWER_CUT', 'done']);
  assert.deepEqual(got, [false]);
  // "Try again" asks again and does not find the same half on the disk.
  h.model.reply = () => {};
  await h.ledger.request({ workspace: 'home', key: 'k', kind: 'plain', wanted_by: 'x', by: 'learner' });
  await until(() => h.ledger.get(id).steps[0].state === 'done');
  await h.ledger.close();
});

test('rule 2: a full disk loses no paid answer and is not shown as done', async () => {
  const h = await host();
  defineBook(h.ledger, { count: 1 });
  const { rename, rm, mkdir } = await import('node:fs/promises');
  const directory = join(h.directory, workId('home', 'book:a'));
  let once = true;
  h.model.reply = async () => { if (once) { once = false; await rename(directory, directory + '-away'); await writeFile(directory, 'in the way'); } };
  const { id } = await h.ledger.request(book('a'));
  const waiting = await h.reaches(id, 'waiting');
  assert.equal(waiting.reason.code, 'storage');
  await rm(directory); await rename(directory + '-away', directory); await mkdir(directory, { recursive: true });
  await h.ledger.request(book('a', { by: 'learner' }));
  await h.reaches(id, 'done');
  assert.equal(h.model.sent.length, 1);
  await h.ledger.close();
});

test('rule 2: a damaged ledger file of one work harms no other and keeps the paid answers', async () => {
  const directory = await folder();
  const first = await host({ directory });
  defineBook(first.ledger);
  const a = await first.ledger.request(book('a')), b = await first.ledger.request(book('b'));
  await first.reaches(a.id, 'done'); await first.reaches(b.id, 'done');
  await first.ledger.close();
  await writeFile(join(directory, a.id, 'work.json'), '{"id": "wor');
  const second = await host({ directory });
  defineBook(second.ledger);
  assert.deepEqual(second.ledger.list().map(work => work.title), ['b']);
  await second.ledger.request(book('a'));
  assert.equal((await second.reaches(a.id, 'done')).progress.done, 3);
  assert.equal(second.model.sent.length, 0);
  await second.ledger.close();
});

test('rule 3: on a connection with four seats three are used, and "now" always gets one', async () => {
  const seats = createSeats({ describe: () => ({ limit: 4 }) });
  const others = []; for (let n = 0; n < 5; n++) void seats.acquire('c', { priority: 'background', what: 'w' + n }).then(seat => others.push(seat));
  await delay(1);
  assert.equal(others.length, 3);
  const now = [await seats.acquire('c'), await seats.acquire('c')];
  others[0].release('answered'); others[1].release('answered');
  await delay(1);
  // Two chats and two others fill the four seats.
  assert.equal(others.length, 4);
  now[0].release('answered'); await delay(1);
  assert.equal(others.length, 5);
});

test('rule 3: "next" goes before "background" in the queue, and a raised one moves up', async () => {
  const seats = createSeats({ describe: () => ({ limit: 1 }) });
  const order = [], ask = (what, priority) => seats.acquire('c', { priority, what }).then(async seat => { order.push(what); await delay(2); seat.release('answered'); });
  const all = [ask('first', 'background'), ask('b1', 'background'), ask('b2', 'background'), ask('n1', 'next')];
  seats.raise('b2', 'next');
  await Promise.all(all);
  assert.deepEqual(order, ['first', 'n1', 'b2', 'b1']);
});

test('rule 3: work the learner now waits for passes the others, for data and for the model', async () => {
  const h = await host({ describe: () => ({ limit: 2 }), slots: { next: 4, background: 9 } }), order = [];
  let letGo, held = new Promise(resolve => { letGo = resolve; });
  // The order in which the model is asked. Which answer is on the disk first is up to the disk.
  h.model.reply = async ({ n }) => { order.push(n); await held; };
  defineWork(h.ledger, 'plain', { steps: () => [{ key: 'a' }], product: ({ result }) => result('a'), run: async (one, { input, ask }) => { await ask('q', input, { connection: 'cloud' }); return 1; } });
  const ask = (n, more) => h.ledger.request({ workspace: 'home', key: 'k' + n, kind: 'plain', input: { n }, wanted_by: 'x', ...more });
  // For the model: three want one free seat, the last one gets a reader.
  const works = [await ask(1), await ask(2), await ask(3)];
  await until(() => h.seats.list().length === 3);
  // Which of the three comes first is up to the disk.
  const [first, second, last] = h.seats.list().map(({ what }) => works.findIndex(({ id }) => id === what) + 1);
  await ask(last, { priority: 'next', wanted_by: 'page' });
  letGo();
  for (const { id } of works) await h.reaches(id, 'done');
  assert.deepEqual(order, [first, last, second]);
  // For the data: two wait for the same goal, the later one is needed on a screen.
  order.length = 0; held = new Promise(resolve => { letGo = resolve; });
  const goal = { targets: ['goal:1'] }, others = [await ask(4, goal), await ask(5, goal), await ask(6, { ...goal, priority: 'next' })];
  letGo();
  for (const { id } of others) await h.reaches(id, 'done');
  assert.ok(order.indexOf(6) < order.indexOf(5), order.join());
  await h.ledger.close();
});

test('rule 3: a local model with one seat still does background work, and gives way to the learner', async () => {
  const h = await host({ describe: () => ({ local: true }), quietMs: 30, model: { ms: 150 } });
  defineBook(h.ledger, { count: 2 });
  const { id } = await h.ledger.request(book('a'));
  await until(() => h.model.open === 1);
  const from = Date.now();
  await h.model.send({ chat: 1 }, { priority: 'now', connection: 'cloud' });
  assert.ok(Date.now() - from < 270, 'the chat waited for the book');
  assert.equal(h.model.cut, 1);
  const done = await h.reaches(id, 'done', 3000);
  // Giving way is no failure: the step was simply asked again.
  assert.deepEqual([done.round, done.missing, done.model_calls], [1, [], { asked: 3, answered: 2 }]);
  await h.ledger.close();
});

test('rule 3: a connection in the cloud with one seat works while nobody asks, and cuts nothing that is paid for', async () => {
  // Issue 60: one seat, and one is always kept free. That must not leave none.
  const h = await host({ describe: () => ({ limit: 1 }), model: { ms: 60 } });
  defineBook(h.ledger, { count: 3 });
  const { id } = await h.ledger.request(book('a'));
  await until(() => h.model.open === 1);
  assert.equal((await h.model.send({ chat: 1 }, { priority: 'now', connection: 'cloud' })).complete, true);
  const done = await h.reaches(id, 'done', 3000);
  assert.deepEqual([h.model.cut ?? 0, done.missing, done.model_calls], [0, [], { asked: 3, answered: 3 }]);
  await h.ledger.close();
});

test('rule 3: a refusal that counts requests at one time teaches the limit, and the work behind gives way', async () => {
  const clock = movableClock(), seats = createSeats({ clock, quietMs: 40 }), alive = setInterval(() => {}, 1000);
  const refusal = extra => Object.assign(failure('LIMIT', 'later'), extra), cut = [];
  const behind = async what => { const seat = await seats.acquire('c', { priority: 'background', what }); seat.signal.addEventListener('abort', () => cut.push([what, seat.signal.reason.name, seat.signal.reason.midway])); return seat; };
  const [first, second] = [await behind('first'), await behind('second')];
  // Any other limit cuts nothing: the place would help nobody.
  (await seats.acquire('c')).release(refusal());
  assert.deepEqual([cut, seats.blocked('c').again], [[], 'later']);
  clock.move(60_000);
  (await seats.acquire('c')).release(refusal({ full: true }));
  assert.deepEqual(cut, [['second', SEAT_NEEDED, true]]);
  assert.equal(seats.blocked('c'), null, 'with one place fewer there is nothing to wait for');
  second.release();
  // Two at once is what this provider takes: the next question finds its place at once.
  const now = await seats.acquire('c');
  let third = null; void behind('third').then(seat => { third = seat; });
  await delay(5);
  assert.deepEqual([cut.length, third], [1, null]);
  // Then a smaller account: only one at once. The question is asked again before the work.
  clock.move(60_000);
  now.release(refusal({ full: true })); first.release();
  await delay(5);
  assert.deepEqual([cut.length, third], [2, null]);
  (await seats.acquire('c')).release('answered');
  await delay(5); assert.equal(third, null, 'between two steps of a chat');
  clock.move(50); await until(() => third);
  await seats.acquire('c');
  assert.deepEqual(cut.at(-1), ['third', SEAT_NEEDED, true]);
  clearInterval(alive);
});

test('rule 3: a clock that was put back does not keep the work behind waiting after a chat', async () => {
  const clock = movableClock(), seats = createSeats({ clock, describe: () => ({ local: true }) });
  (await seats.acquire('c')).release('answered');
  clock.move(-86_400_000);
  let got = null; void seats.acquire('c', { priority: 'background', what: 'w' }).then(seat => { got = seat; });
  await delay(5);
  assert.ok(got);
});

test('rule 3: what a refusal has taught is forgotten after an hour, and when the key is changed', async () => {
  for (const forget of [({ clock }) => clock.move(3_600_001), ({ seats }) => seats.open('c')]) {
    const clock = movableClock(), seats = createSeats({ clock }), got = [];
    const held = await seats.acquire('c');
    (await seats.acquire('c')).release(Object.assign(failure('LIMIT', 'later'), { full: true }));
    held.release('answered');
    for (let n = 0; n < 3; n++) void seats.acquire('c', { priority: 'background', what: 'w' + n }).then(seat => got.push(seat));
    clock.move(10_000); (await seats.acquire('c')).release('answered'); clock.move(10_000); (await seats.acquire('d')).release();
    await delay(5);
    assert.ok(got.length <= 1);
    forget({ clock, seats });
    void seats.acquire('c', { priority: 'background', what: 'w' }).then(seat => got.push(seat));
    await until(() => got.length === 3);
  }
});

test('rule 3: a learner who asks again and again during a pause does not make it longer each time', async () => {
  const clock = movableClock(), seats = createSeats({ clock });
  for (let n = 0; n < 6; n++) { (await seats.acquire('c')).release(failure('LIMIT', 'later')); clock.move(1000); }
  assert.deepEqual(Math.round(seats.blocked('c').retry_after_ms / 1000), 9);
});

test('rule 3: a provider that asks for one second every time is asked less often, and never sooner than it says', async () => {
  for (const [asked, waits] of [[1000, [1, 4, 16, 64]], [60_000, [60, 60, 60, 80]]]) {
    const clock = movableClock(), seats = createSeats({ clock }), seen = [];
    for (let n = 0; n < 4; n++) {
      (await seats.acquire('c')).release(failure('LIMIT', 'later', { retry_after_ms: asked }));
      const wait = seats.blocked('c').retry_after_ms; seen.push(Math.round(wait / 1000)); clock.move(wait);
    }
    assert.deepEqual(seen, waits);
  }
});

test('rule 3: between two steps of a chat the local model is not given to a long request', async () => {
  const seats = createSeats({ describe: () => ({ local: true }), quietMs: 40 }), alive = setInterval(() => {}, 1000);
  const now = await seats.acquire('c');
  let got = 0;
  const other = seats.acquire('c', { priority: 'background', what: 'w' }).then(seat => { got = Date.now(); return seat; });
  now.release('answered'); const released = Date.now();
  const seat = await other;
  assert.ok(got - released >= 35);
  const reason = new Promise(resolve => seat.signal.addEventListener('abort', () => resolve(seat.signal.reason)));
  await seats.acquire('c');
  assert.equal((await reason).name, SEAT_NEEDED);
  clearInterval(alive);
});

test('rule 3: long work of the same class takes turns, so that nothing waits for ever', async () => {
  const h = await host({ slots: { next: 1, background: 1 }, sliceMs: 60 });
  const order = [];
  defineBook(h.ledger, { each: async (one, { input }) => { order.push(input.book); await delay(25); } });
  const long = await h.ledger.request(book('long', { input: { count: 12 } }));
  await until(() => order.length);
  const short = await h.ledger.request(book('short', { input: { count: 2 } }));
  await h.reaches(short.id, 'done');
  assert.notEqual(h.state(long.id), 'done');
  await h.reaches(long.id, 'done');
  // Taking turns costs nothing: every step ran once.
  assert.equal(order.length, 14);
  await h.ledger.close();
});

test('rule 3: one overloaded model does not hold up the other models of its provider', async () => {
  const seats = createSeats();
  const overloaded = failure('OVERLOADED', 'later', { scope: 'model', retry_after_ms: 60_000 });
  (await seats.acquire('c', { priority: 'background', what: 'w', model: 'big' })).release(overloaded);
  await assert.rejects(seats.acquire('c', { priority: 'next', what: 'w', model: 'big' }), cause => cause.name === 'OVERLOADED' && cause.retry_after_ms > 50_000);
  (await seats.acquire('c', { priority: 'background', what: 'w', model: 'small' })).release('answered');
  (await seats.acquire('c', { priority: 'now', model: 'big' })).release();
});

test('rule 3: refusals that come together count once, pauses grow, and a put-back clock does not lengthen them', async () => {
  const clock = movableClock(), seats = createSeats({ clock });
  const pauses = [];
  for (let round = 0; round < 3; round++) {
    const three = [];
    // After a refusal one request tries first.
    for (let n = 0; n < (round ? 1 : 3); n++) three.push(await seats.acquire('c', { priority: 'background', what: 'w' }));
    for (const seat of three) seat.release(failure('NETWORK', 'soon'));
    pauses.push(Math.round(seats.blocked('c').retry_after_ms / 1000));
    clock.move(120_000);
  }
  assert.deepEqual(pauses, [5, 10, 20]);
  // When the pause is over one asks first; its answer lets the others follow.
  const got = [];
  for (let n = 0; n < 3; n++) void seats.acquire('c', { priority: 'background', what: 'w' }).then(seat => got.push(seat));
  await delay(1);
  assert.equal(got.length, 1);
  got[0].release('answered'); await delay(1);
  assert.equal(got.length, 3);
  for (const seat of got) seat.release('answered');
  (await seats.acquire('c', { priority: 'background', what: 'w' })).release(rateLimit(3_600_000));
  assert.ok(seats.blocked('c'));
  clock.move(-86_400_000);
  assert.equal(seats.blocked('c'), null);
});

test('rule 4: the ledger refuses "done" while a step is missing or the result was not opened', async () => {
  const h = await host();
  const grant = h.ledger.claim({ runner: 'test', boot: '1', kinds: ['remote'], wait_ms: 5000 });
  const { id } = await h.ledger.request({ workspace: 'home', key: 'k', kind: 'remote', wanted_by: 'x' });
  const { number } = await grant;
  await assert.rejects(h.ledger.finish(id, number, {}), code('WORK_STEPS_MISSING'));
  await h.ledger.plan(id, number, [{ key: 'a' }, { key: 'b' }]);
  assert.equal((await h.ledger.next(id, number)).step.key, 'a');
  await h.ledger.done(id, number, 'a', 1);
  await assert.rejects(h.ledger.finish(id, number, { opened: true }), code('WORK_STEPS_MISSING'));
  await h.ledger.next(id, number); await h.ledger.done(id, number, 'b', 2);
  await h.ledger.finish(id, number, { opened: false });
  assert.deepEqual([h.state(id), h.ledger.get(id).reason.name], ['failed', 'WORK_RESULT_NOT_OPENED']);
  await h.ledger.close();
});

test('rule 4: work with some steps failed is "partial" and says what is missing; what builds on them is not run', async () => {
  const h = await host();
  const ran = [];
  defineWork(h.ledger, 'plain', {
    steps: () => [{ key: 'a' }, { key: 'b', title: 'Part B' }, { key: 'c', needs: ['b'], title: 'Part C' }], product: ({ result }) => result('a'),
    run: one => { ran.push(one.key); if (one.key === 'b') throw new TypeError('no such page'); return 1; },
  });
  const { id } = await h.ledger.request({ workspace: 'home', key: 'k', kind: 'plain', wanted_by: 'x' });
  const work = await h.reaches(id, 'partial');
  assert.deepEqual(ran, ['a', 'b']);
  assert.deepEqual(work.missing.map(step => [step.title, step.failure.name]), [['Part B', 'WORK_ERROR'], ['Part C', 'WORK_STEP_NEEDS_OTHER']]);
  assert.equal(work.reason.message, 'no such page');
  await h.ledger.close();
});

test('rule 4: whatever waits says why, and work without a runner says that too', async () => {
  const h = await host({ model: { ms: 40 } });
  defineBook(h.ledger);
  const nobody = await h.ledger.request({ workspace: 'home', key: 'k', kind: 'unknown', wanted_by: 'x', targets: ['book:a'] });
  const a = await h.ledger.request(book('a')), again = await h.ledger.request({ ...book('a'), key: 'index:a' });
  const reasons = h.ledger.list().map(work => [work.state, work.reason?.code]);
  assert.deepEqual(reasons, [['waiting', 'runner'], ['running', undefined], ['waiting', 'other_work']]);
  assert.equal(h.ledger.get(again.id).reason.on, a.id);
  // Work that nobody can do holds up nothing.
  await h.reaches(a.id, 'done');
  assert.equal(h.ledger.get(nobody.id).reason.code, 'runner');
  await h.ledger.close();
});

test('rule 4: "stopped" is said when the runner and its child process have ended', async () => {
  const { spawn } = await import('node:child_process');
  const h = await host({ stopGraceMs: 5000 });
  let child, closed = false;
  defineWork(h.ledger, 'plain', { steps: () => [{ key: 'a' }], product: () => null, run: (one, { signal }) => new Promise((resolve, reject) => {
    child = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { signal });
    child.on('error', () => {}); child.on('close', () => { closed = true; reject(signal.reason); });
  }) });
  const { id } = await h.ledger.request({ workspace: 'home', key: 'k', kind: 'plain', wanted_by: 'x' });
  await until(() => child?.pid);
  assert.equal((await h.ledger.stop(id)).state, 'stopping');
  const work = await h.reaches(id, 'stopped');
  assert.deepEqual([closed, work.reason, work.stopped_by], [true, null, 'learner']);
  await h.ledger.close();
});

test('rule 4: a stop pressed at any moment is never lost', async () => {
  const h = await host({ model: { ms: 1 }, slots: { next: 4, background: 50 } });
  const store = defineBook(h.ledger, { count: 4 });
  const works = await Promise.all(Array.from({ length: 24 }, (_, n) => h.ledger.request(book('b' + n))));
  await Promise.all(works.map(async ({ id }, n) => { await delay(n * 3); await h.ledger.stop(id); }));
  for (const { id } of works) await h.ledger.settled(id);
  const before = JSON.stringify([...store]);
  for (const { id, title } of works) {
    const work = h.ledger.get(id);
    // Finished just before the stop is also a true end.
    assert.ok(work.state === 'stopped' && work.stopped_by === 'learner' || work.state === 'done' && Object.keys(store.get(title)).length === 5, work.state);
  }
  const sent = h.model.sent.length;
  await delay(80);
  assert.deepEqual([h.model.sent.length, JSON.stringify([...store])], [sent, before]);
  await h.ledger.close();
});

test('rule 4: a stop is kept when it comes while the work gives its place back, and when the app ends right after it', async () => {
  const h = await host({ stopGraceMs: 60_000, closeMs: 10 });
  defineWork(h.ledger, 'asks', { steps: () => [{ key: 's' }], product: () => null, run: (one, { write, question }) => { void write(() => delay(80)); return question('q', 'Which one?'); } });
  defineWork(h.ledger, 'stubborn', { steps: () => [{ key: 's' }], product: () => null, run: () => new Promise(() => {}) });
  const ask = kind => h.ledger.request({ workspace: 'home', key: kind, kind, wanted_by: 'x' });
  const asks = await ask('asks'), stubborn = await ask('stubborn');
  await delay(50);
  assert.equal(h.state(asks.id), 'running');
  await h.ledger.stop(asks.id); await h.ledger.settled(asks.id);
  assert.equal(h.state(asks.id), 'stopped');
  assert.equal((await h.ledger.stop(stubborn.id)).state, 'stopping');
  // The app is gone before the runner has answered.
  const again = await host({ directory: h.directory });
  assert.deepEqual(again.ledger.list().map(work => [work.state, work.stopped_by]), [['stopped', 'learner'], ['stopped', 'learner']]);
  await again.ledger.close(); await h.ledger.close();
});

test('a step that takes the app down each time fails after three starts instead of at every start', async () => {
  const directory = await folder(), states = [];
  let h, id;
  for (let start = 0; start < 5; start++) {
    let began = false;
    h = await host({ directory });
    defineWork(h.ledger, 'plain', { steps: () => [{ key: 'good' }, { key: 'deadly' }], product: ({ result }) => result('good'),
      run: one => { if (one.key === 'good') return 1; began = true; return new Promise(() => {}); } });
    ({ id } = await h.ledger.request({ workspace: 'home', key: 'k', kind: 'plain', wanted_by: 'x' }));
    await until(() => ['partial', 'failed'].includes(h.state(id)) || began);
    states.push(h.state(id)); // The Host is dropped without a close, as in a crash.
  }
  assert.deepEqual(states, ['running', 'running', 'running', 'partial', 'partial']);
  assert.equal(h.ledger.get(id).reason.name, 'WORK_STEP_ENDED_APP');
});

test('a step with an effect outside is not repeated after a crash; the learner says whether it happened', async () => {
  const directory = await folder();
  for (const [answer, runs] of [['done', 0], ['again', 1]]) {
    const spec = { workspace: 'home', key: 'send-' + answer, kind: 'plain', wanted_by: 'x' };
    const open = async run => { const h = await host({ directory }); defineWork(h.ledger, 'plain', { steps: () => [{ key: 'send', title: 'Send the mail', effect: true }, { key: 'note', needs: ['send'] }], product: ({ result }) => result('note'), run }); return h; };
    let began = false;
    const first = await open(() => { began = true; return new Promise(() => {}); });
    const { id } = await first.ledger.request(spec);
    await until(() => began);
    let sent = 0;
    const second = await open(one => { if (one.key === 'send') sent++; return 1; });
    const waiting = await second.reaches(id, 'waiting');
    assert.deepEqual(waiting.reason, { code: 'unclear', step: 'send', title: 'Send the mail' });
    await second.ledger.answer(id, { name: 'send', answer, workspace: 'home' });
    await second.reaches(id, 'done');
    assert.equal(sent, runs);
    await second.ledger.close();
  }
});

test('a stop during a step with an effect outside does not let it run a second time unseen', async () => {
  const h = await host();
  let sent = 0;
  defineWork(h.ledger, 'plain', { steps: () => [{ key: 'send', effect: true }], product: ({ result }) => result('send'), run: async (one, { signal }) => { sent++; await new Promise((resolve, reject) => signal.addEventListener('abort', () => reject(signal.reason))); } });
  const spec = { workspace: 'home', key: 'k', kind: 'plain', wanted_by: 'x', by: 'learner' }, { id } = await h.ledger.request(spec);
  await until(() => sent);
  await h.ledger.stop(id); await h.reaches(id, 'stopped');
  assert.equal(h.ledger.get(id).steps[0].state, 'unclear');
  await h.ledger.close();
});

test('new content while the learner stops the work does not start it again; a new answer is asked for a new question', async () => {
  const h = await host(), asked = [];
  defineWork(h.ledger, 'plain', { steps: ({ input }) => [{ key: 'a' + input.n }], product: ({ input, result }) => result('a' + input.n), run: async (one, { input, question }) => { await delay(20); const answer = question('level', 'How far with ' + input.n + '?'); asked.push(answer); return answer; } });
  const ask = (n, more) => h.ledger.request({ workspace: 'home', key: 'k', kind: 'plain', input: { n }, wanted_by: 'x', ...more });
  const { id } = await ask(1);
  const [, late] = await Promise.all([h.ledger.stop(id), ask(2)]);
  assert.ok(['stopping', 'stopped'].includes(late.state));
  await h.reaches(id, 'stopped'); await delay(40);
  assert.equal(h.state(id), 'stopped');
  await ask(2, { by: 'learner' });
  await h.reaches(id, 'waiting');
  await h.ledger.answer(id, { name: 'level', answer: 'two', workspace: 'home' });
  await h.reaches(id, 'done');
  // Other content for work that waits: it goes on waiting, with the new question after it.
  await ask(3);
  assert.equal((await h.reaches(id, 'waiting')).reason.question, 'How far with 3?');
  assert.deepEqual(asked, ['two']);
  await h.ledger.close();
});

test('work that runs every day does not keep the files of every day', async () => {
  const h = await host();
  defineWork(h.ledger, 'daily', { steps: ({ input }) => [{ key: 'day-' + input.day }], product: ({ input, result }) => result('day-' + input.day), run: async (one, { ask }) => (await ask('q', { one: one.key }, { connection: 'cloud' })).text });
  let id;
  for (let day = 1; day < 6; day++) { ({ id } = await h.ledger.request({ workspace: 'home', key: 'daily', kind: 'daily', input: { day }, occurrence: day, wanted_by: 'x' })); await until(() => h.state(id) === 'done' && h.ledger.get(id).round === day); await h.ledger.settled(id); }
  // Windows lists a removed file for as long as a virus scanner still has it open.
  let names;
  for (let n = 0; n < 100 && (names = (await readdir(join(h.directory, id))).sort()).length > 3; n++) await delay(50);
  assert.deepEqual(names.map(name => name.split('-')[0]), ['answer', 'step', 'work.json']);
  assert.deepEqual(h.ledger.get(id).model_calls, { asked: 1, answered: 1 });
  await h.ledger.close();
});

test('an answer that the disk did not take at once is not written after its work has gone on', async () => {
  const h = await host({ tickMs: 5 });
  defineWork(h.ledger, 'daily', { steps: ({ input }) => [{ key: 'day-' + input.day }], product: ({ input, result }) => result('day-' + input.day), run: async (one, { ask }) => (await ask('q', { one: one.key }, { connection: 'cloud' })).text });
  const names = async id => (await readdir(join(h.directory, id))).map(name => name.split('-')[0]).sort();
  const day = async n => { const { id } = await h.ledger.request({ workspace: 'home', key: 'daily', kind: 'daily', input: { day: n }, occurrence: n, wanted_by: 'x' }); await until(() => h.state(id) === 'done' && h.ledger.get(id).round === n); await h.ledger.settled(id); return id; };
  const id = await day(1);
  // While the model answers, a folder takes the name of the second answer, so no write of it succeeds.
  const key = createHash('sha256').update(JSON.stringify(['day-2', 'q', { one: 'day-2' }])).digest('hex').slice(0, 32);
  const taken = join(h.directory, id, 'answer-' + key + '.json');
  h.model.reply = async request => { if (request.one === 'day-2') await mkdir(join(taken, 'held'), { recursive: true }); };
  await day(2); await day(3);
  assert.deepEqual(await names(id), ['answer', 'answer', 'step', 'work.json']);
  await rm(taken, { recursive: true }); await delay(100);
  assert.deepEqual(await names(id), ['answer', 'step', 'work.json']);
  await h.ledger.close();
});

test('an old file that cannot be removed does not keep the others', async () => {
  const h = await host(), names = async id => (await readdir(join(h.directory, id))).sort().map(name => name.split('-')[0]);
  defineWork(h.ledger, 'daily', { steps: ({ input }) => [{ key: 'day-' + input.day }], product: ({ input, result }) => result('day-' + input.day), run: async one => one.key });
  const day = async n => { const { id } = await h.ledger.request({ workspace: 'home', key: 'daily', kind: 'daily', input: { day: n }, occurrence: n, wanted_by: 'x' }); await until(() => h.state(id) === 'done' && h.ledger.get(id).round === n); await h.ledger.settled(id); return id; };
  const id = await day(1);
  // Comes first in the list, and is a folder with something in it: no removal of a file succeeds.
  await mkdir(join(h.directory, id, 'answer-' + '0'.repeat(32) + '.json', 'held'), { recursive: true });
  await day(2);
  assert.deepEqual(await names(id), ['answer', 'step', 'work.json']);
  await h.ledger.close();
});

test('a request that always breaks fails in the end, although the connection works for others', async () => {
  const clock = movableClock(), h = await host({ clock });
  defineBook(h.ledger, { count: 1 });
  h.model.reply = request => request.chapter?.startsWith('bad') ? failure('SERVER', 'soon', { scope: 'connection', status: 500 }) : undefined;
  const { id } = await h.ledger.request(book('bad'));
  const tries = () => h.model.sent.filter(call => call.request.chapter).length;
  for (let n = 1; n < 6; n++) {
    await until(() => tries() === n && h.state(id) === 'waiting');
    await h.model.send({ chat: n }, { priority: 'now', connection: 'cloud' });
    clock.move(120_000);
  }
  assert.equal((await h.reaches(id, 'failed')).reason.name, 'SERVER');
  assert.equal(tries(), 6);
  await h.ledger.close();
});

test('finished work is cleared after its time, but a schedule keeps what it has run', async () => {
  const clock = movableClock(), directory = await folder();
  const first = await host({ directory, clock });
  defineBook(first.ledger);
  const a = await first.ledger.request(book('a')), plan = await first.ledger.request({ ...book('b'), occurrence: 5 });
  await first.reaches(a.id, 'done'); await first.reaches(plan.id, 'done');
  first.ledger.onFinished(() => {}); await delay(30);
  await first.ledger.close();
  clock.move(30 * 86_400_000);
  const second = await host({ directory, clock });
  assert.deepEqual(second.ledger.list().map(work => work.title), ['b']);
  assert.deepEqual((await readdir(directory)).sort(), ['ledger.json', plan.id].sort());
  await second.ledger.close();
});

test('nothing of a request is lost: it is on disk when the request returns', async () => {
  const h = await host();
  const { id } = await h.ledger.request(book('a'));
  assert.equal(JSON.parse(await readFile(join(h.directory, id, 'work.json'), 'utf8')).key, 'book:a');
  for (const [bad, name] of [[{ workspace: '' }, 'WORK_WORKSPACE_REQUIRED'], [{ wanted_by: undefined }, 'WORK_REQUESTER_REQUIRED'], [{ targets: ['book'] }, 'WORK_TARGET_INVALID'], [{ priority: 'soon' }, 'WORK_PRIORITY_INVALID'], [{ kind: 'other' }, 'WORK_KEY_TAKEN']])
    await assert.rejects(h.ledger.request({ ...book('a'), ...bad }), code(name));
  await h.ledger.close();
});
