'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const net = require('node:net');
const { createServiceWatch, probe, PAUSES_MS, STEADY_MS } = require('./service-watch.cjs');

function fixture(outcomes = []) {
  const states = { engine: 'up', portal: 'up' };
  const events = [];
  let restarts = 0;
  let clock = 1000;
  const watch = createServiceWatch({
    ports: { engine: 1, portal: 2 },
    check: async (port) => (port === 1 ? states.engine : states.portal),
    restart: async () => {
      restarts += 1;
      if (outcomes.shift() === 'fail') throw new Error('fixture');
      states.engine = 'up'; states.portal = 'up';
    },
    report: (event, services) => events.push([event, ...services]),
    now: () => clock,
  });
  return { watch, states, events, restarts: () => restarts, wait: (ms) => { clock += ms; } };
}

test('a service that ended is started again, once, and named', async () => {
  const f = fixture();
  await f.watch.run();
  f.states.engine = 'down';
  await f.watch.run();
  assert.equal(f.restarts(), 0, 'one refusal can be a service that is being replaced');
  await f.watch.run();
  assert.equal(f.restarts(), 1);
  assert.deepEqual(f.events, [['service_lost', 'engine'], ['service_restarted', 'engine']]);
  await f.watch.run(); await f.watch.run();
  assert.equal(f.restarts(), 1);
});

test('a busy service is left alone', async () => {
  const f = fixture();
  f.states.engine = 'unknown';
  for (let i = 0; i < 10; i += 1) await f.watch.run();
  assert.equal(f.restarts(), 0);
});

test('a service that cannot start is tried less and less often', async () => {
  const f = fixture(Array(20).fill('fail'));
  f.states.engine = 'down';
  await f.watch.run(); await f.watch.run();
  assert.equal(f.restarts(), 1);
  const waits = [];
  while (waits.length < 6) {
    let waited = 0;
    const before = f.restarts();
    while (f.restarts() === before) { f.wait(1000); waited += 1000; await f.watch.run(); }
    waits.push(waited);
  }
  assert.deepEqual(waits, [...PAUSES_MS, PAUSES_MS.at(-1)]);
});

test('one that keeps ending waits longer; one that ran well starts over', async () => {
  const f = fixture();
  const lose = async () => { f.states.engine = 'down'; await f.watch.run(); await f.watch.run(); };
  await lose(); f.wait(PAUSES_MS[0]);
  await lose();
  assert.equal(f.restarts(), 2);
  f.wait(PAUSES_MS[0]); await lose();
  assert.equal(f.restarts(), 2, 'the second pause is longer');
  f.wait(STEADY_MS); await lose();
  assert.equal(f.restarts(), 3);
  f.wait(PAUSES_MS[0]); await lose();
  assert.equal(f.restarts(), 4);
});

test('quitting waits for a restart that is under way', async () => {
  let finish;
  const watch = createServiceWatch({ ports: { engine: 1 }, check: async () => 'down',
    restart: () => new Promise((resolve) => { finish = resolve; }) });
  watch.start();
  await watch.run();
  const second = watch.run();
  await new Promise((resolve) => setImmediate(resolve));
  let stopped = false;
  const stop = watch.stop().then(() => { stopped = true; });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(stopped, false);
  finish(); await stop; await second;
  assert.equal(stopped, true);
});

test('the check tells an ended service from a listening one', async () => {
  const server = net.createServer(() => {});
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address();
  assert.equal(await probe(net, port), 'up');
  await new Promise((resolve) => server.close(resolve));
  assert.equal(await probe(net, port), 'down');
});
