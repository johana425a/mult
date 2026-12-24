/** The routes of the work ledger (ADR 0104), as a screen and a runner outside the Host use them. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { backgroundWorkRequest } from '../background_work_http.mjs';
import { book, defineBook, delay, host } from './support/background_work.mjs';

async function open(options) {
  const h = await host(options);
  const call = async (method, path, body) => {
    const url = new URL('/background-work' + path, 'http://host');
    return (await backgroundWorkRequest(h.ledger, method, url.pathname, url.searchParams, body && JSON.parse(JSON.stringify(body)))).value;
  };
  return { ...h, get: path => call('GET', path), post: (path, body = {}) => call('POST', path, body) };
}
const refused = (status, code) => cause => cause.status === status && (!code || cause.code === code) || (() => { throw cause; })();

test('a screen asks for work, follows it and sees only its own workspace', async () => {
  const h = await open({ model: { ms: 150 } });
  defineBook(h.ledger);
  const { work } = await h.post('', book('a'));
  let seen = await h.get('?workspace=home&wanted_by=shelf'), states = [seen.work[0].progress.done];
  while (seen.work[0].state !== 'done') { seen = await h.get(`?workspace=home&wait_ms=5000&after=${seen.revision}`); states.push(seen.work[0].progress.done); }
  // Each look returns because something has changed, and what changes together is one look.
  assert.deepEqual([...new Set(states)], [0, 1, 2, 3]);
  assert.ok(states.length < 10, states.join());
  assert.equal((await h.get(`/${work.id}/completed?workspace=home`)).steps.length, 3);
  assert.deepEqual((await h.get('?workspace=other')).work, []);
  for (const path of ['', '/completed']) await assert.rejects(h.get(`/${work.id}${path}?workspace=other`), refused(404));
  for (const [path, body] of [['stop', { workspace: 'other' }], ['leave', { workspace: 'other', wanted_by: 'shelf' }], ['answer', { workspace: 'other', name: 'q', answer: 1 }]]) await assert.rejects(h.post(`/${work.id}/${path}`, body), refused(404));
  await assert.rejects(h.get(''), refused(400));
  await h.ledger.close();
});

test('a runner outside does a whole work, its question to a model lasts longer than one call', async () => {
  const h = await open({ model: { ms: 120 } });
  const claim = h.post('/claim', { runner: 'tutor', boot: 'b1', kinds: ['plan'], wait_ms: 5000 });
  const { work } = await h.post('', { workspace: 'home', key: 'goal:1', kind: 'plan', input: { goal: 1 }, targets: ['goal:1'], wanted_by: 'goal:1' });
  const { grant } = await claim, own = { number: grant.number }, at = '/' + work.id;
  assert.deepEqual([grant.input, grant.workspace, grant.targets], [{ goal: 1 }, 'home', ['goal:1']]);
  assert.deepEqual(await h.post(at + '/next', own), { do: 'plan' });
  await h.post(at + '/plan', { ...own, steps: [{ key: 'outline', data: { pages: 2 } }] });
  assert.deepEqual((await h.post(at + '/next', own)).step, { key: 'outline', title: '', data: { pages: 2 } });
  const ask = { ...own, step: 'outline', name: 'draft', request: { model: 'm', text: 'plan it' }, connection: 'cloud', wait_ms: 25 };
  const answers = [];
  while (!answers.at(-1)?.answer) answers.push(await h.post(at + '/ask', ask));
  assert.ok(answers.length > 2 && answers[0].pending);
  assert.equal(h.model.sent.length, 1);
  await h.post(at + '/progress', { ...own, done: 1, total: 2 });
  await h.post(at + '/done', { ...own, step: 'outline', result: answers.at(-1).answer.text });
  assert.equal((await h.post(at + '/result', { ...own, step: 'outline' })).result, answers.at(-1).answer.text);
  // The learner is asked, the work waits, and another grant goes on.
  await assert.rejects(h.post(at + '/question', { ...own, name: 'level', question: 'How far?' }), refused(409, 'WORK_WAITS'));
  assert.deepEqual(await h.post(at + '/next', own), { do: 'end' });
  await h.post(at + '/end', own);
  assert.equal((await h.get(`${at}?workspace=home`)).work.reason.code, 'question');
  await h.post(at + '/answer', { workspace: 'home', name: 'level', answer: 'all' });
  const second = (await h.post('/claim', { runner: 'tutor', boot: 'b1', kinds: ['plan'], wait_ms: 1000 })).grant;
  await assert.rejects(h.post(at + '/next', own), refused(409, 'WORK_NUMBER_OLD'));
  assert.equal((await h.post(at + '/question', { number: second.number, name: 'level', question: 'How far?' })).answer, 'all');
  for (const expected of ['plan', 'finish']) assert.equal((await h.post(at + '/next', { number: second.number })).do, expected);
  await h.post(at + '/finish', { number: second.number, opened: true, result: { ok: 1 } });
  assert.deepEqual((await h.get(`${at}?workspace=home`)).work.result, { ok: 1 });
  await h.ledger.close();
});

test('a stop reaches a runner outside at once through its open renewal', async () => {
  const h = await open();
  const claim = h.post('/claim', { runner: 'tutor', boot: 'b1', kinds: ['plan'], wait_ms: 5000 });
  const { work } = await h.post('', { workspace: 'home', key: 'k', kind: 'plan', wanted_by: 'x' }), { grant } = await claim;
  const renewal = h.post(`/${work.id}/renew`, { number: grant.number, wait_ms: 10_000 });
  await delay(20);
  const from = Date.now();
  await h.post(`/${work.id}/stop`, { workspace: 'home' });
  assert.deepEqual(await renewal, { end: true, stop: true });
  assert.ok(Date.now() - from < 500);
  await h.post(`/${work.id}/end`, { number: grant.number });
  assert.equal(h.state(work.id), 'stopped');
  // Nothing to do is an answer too, after the time that was asked for.
  assert.deepEqual(await h.post('/claim', { runner: 'tutor', boot: 'b1', kinds: ['plan'], wait_ms: 30 }), { grant: null });
  await h.post('', { workspace: 'home', key: 'k2', kind: 'plan', wanted_by: 'x', targets: ['goal:2'] });
  await h.post('/forget', { workspace: 'home', wanted_by: 'x' });
  await h.post('/remove', { target: 'goal:2' });
  assert.deepEqual((await h.get('?workspace=home')).work.map(one => one.key), ['k']);
  await h.ledger.close();
});

test('unknown fields, names and methods are refused, other paths are not touched', async () => {
  const h = await open();
  defineBook(h.ledger);
  const { work } = await h.post('', book('a'));
  await assert.rejects(h.post('', { ...book('b'), secret: 1 }), refused(400));
  await assert.rejects(h.post(`/${work.id}/finish`, { number: 1, opened: true }), refused(409, 'WORK_NUMBER_OLD'));
  await assert.rejects(h.post(`/${work.id}/nothing`), refused(404));
  await assert.rejects(backgroundWorkRequest(h.ledger, 'DELETE', '/background-work/' + work.id, new URLSearchParams(), {}), refused(405));
  assert.equal(await backgroundWorkRequest(h.ledger, 'GET', '/sessions', new URLSearchParams()), null);
  await h.ledger.close();
});
