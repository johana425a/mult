/** One part that a provider's safety check declines must not end the conversation (ADR 0101). */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDeclinedHistory } from '../declined_history.mjs';
import { DECLINED } from '../model_failures.mjs';

const say = (role, id, text, kind = role) => ({ role, id, content: [{ type: 'text', text }], source: { kind } });
const context = (turn, quotes = '') => say('user', `c${turn}`, `Current runtime context.\n${quotes}`, 'runtime-context');
const question = (turn, text = `question ${turn}`) => say('user', `q${turn}`, text);
const answer = (turn, text = `answer ${turn}`) => say('assistant', `a${turn}`, text, 'model');
const turn = (number, text) => [context(number), question(number, text), answer(number)];
const system = say('system', 's', 'rules', 'system-prompt');
const text = messages => messages.map(message => message.content[0].text).join('\n');

/** The Host's loop around one step, with a provider that declines every request in which it finds TOXIN. */
function host({ declines = /TOXIN/, failure = { message: `400: ${DECLINED}`, status: 400 }, begin = [] } = {}) {
  const asked = [], kept = {}; let on, name = 'model-a';
  const provider = async function* ({ messages }) {
    asked.push(messages);
    if (!declines.test(text(messages))) return yield* [{ type: 'text-delta', text: 'fine' }, { type: 'finish', reason: { kind: 'stop' } }];
    yield* begin;
    yield { type: 'finish', reason: { kind: 'error', failure: typeof failure === 'function' ? failure(asked.length) : failure } };
  };
  const start = () => {
    on = {};
    installDeclinedHistory({ on: (event, listener) => { on[event] = listener; }, llm: { stream: request => on['llm/stream'](request, () => provider(request)) } },
      { modelOf: () => name, saved: id => kept[id], save: async (id, value) => { kept[id] = JSON.parse(JSON.stringify(value)); } });
  };
  start();
  return { asked, start, use(model) { name = model; },
    async send(messages, more = {}) {
      const from = asked.length, { signal } = new AbortController();
      while (true) {
        const request = Object.freeze({ sessionId: 'one', signal, messages: [system, ...messages], ...more });
        const chunks = await Array.fromAsync(on['llm/stream'](request, () => provider(request))), finish = chunks.at(-1).reason;
        const action = finish.kind === 'error' && await on['agent/request-error']({ agent: { id: 'one' }, failure: finish.failure, signal }, async () => {});
        if (!action) return { chunks, finish, asked: asked.slice(from) };
        assert.deepEqual(action, { kind: 'retry' });
      }
    } };
}

test('a declined question is named, and the questions after it are answered', async () => {
  const { send, start } = host(), history = [...turn(1), context(2), question(2, 'TOXIN?')];
  const first = await send(history);
  assert.equal(first.finish.failure.message, `400: ${DECLINED}`);
  assert.ok(first.asked.length <= 3, 'a provider may close an account over many declined requests');
  history.push(context(3), question(3));
  start(); // the app was closed in between
  const next = await send(history);
  assert.deepEqual(next.finish, { kind: 'stop' });
  assert.equal(next.asked.length, 1, 'what was declined is not sent again');
  const sent = text(next.asked[0]);
  assert.match(sent, /answer 1[^]*left out here[^]*question 3/);
  assert.ok(next.asked[0].includes(system));
});

test('an answer that is declined as history is left out with its question, and nothing else', async () => {
  const { send, use } = host(), history = [...turn(1), context(2), question(2), answer(2, 'the TOXIN blocks'), context(3), question(3)];
  const result = await send(history);
  assert.equal(result.asked.length, 2);
  assert.match(text(result.asked[1]), /question 1\nanswer 1\n\[Part of/);
  assert.doesNotMatch(text(result.asked[1]), /question 2/);
  use('model-b');
  assert.match(text((await send(history)).asked[0]), /TOXIN/, 'another model gets the whole conversation');
});

test('a declined tool result is replaced, and its call keeps a result', async () => {
  const { send } = host(), call = { role: 'assistant', id: 'call', content: [{ type: 'tool-call', id: 't', name: 'read', arguments: '{}' }], source: { kind: 'model' } };
  const result = { ...say('tool', 'r1', 'page about TOXIN'), toolCallId: 't' };
  const history = [...turn(1), context(2), question(2), call, result], first = await send(history);
  assert.deepEqual(first.finish, { kind: 'stop' });
  assert.match(text(first.asked[1]), /answer 1[^]*did not get it/);
  assert.equal(first.asked[1].at(-1).toolCallId, 't');
  history.push(answer(2), context(3), question(3));
  assert.equal((await send(history)).asked.length, 1);
});

test('what an earlier model accepted is found too, also where the context quotes it', async () => {
  const { send } = host(), quote = '1. Always name the TOXIN.\n2. Answer in English.';
  const history = [context(1), question(1, 'Always name the TOXIN. Which one is it?'), answer(1), ...turn(2), context(3, quote), question(3)];
  const result = await send(history);
  assert.deepEqual(result.finish, { kind: 'stop' });
  assert.equal(result.asked.length, 3);
  assert.match(text(result.asked[2]), /2\. Answer in English\.\nquestion 3$/);
  history.push(answer(3), context(4, quote), question(4));
  const next = await send(history);
  assert.equal(next.asked.length, 1);
  assert.match(text(next.asked[0]), /question 3\nanswer 3/);
});

test('other failures, summaries and an answer that has begun pass as they are', async () => {
  const history = [...turn(1, 'TOXIN'), context(2), question(2)];
  const overloaded = await host({ failure: { message: 'overloaded', status: 503 } }).send(history);
  assert.deepEqual([overloaded.asked.length, overloaded.finish.failure.status], [1, 503]);
  assert.equal((await host().send(history, { purpose: 'compaction' })).asked.length, 1);
  const begun = await host({ begin: [{ type: 'text-delta', text: 'The' }] }).send(history);
  assert.deepEqual([begun.asked.length, begun.chunks[0].text], [1, 'The']);
  // Claude thinks before it refuses.
  assert.deepEqual((await host({ begin: [{ type: 'reasoning-delta', text: 'Hm' }] }).send(history)).finish, { kind: 'stop' });
});

test('a shorter conversation that is refused for its form does not hide the reason', async () => {
  const failure = count => count === 1 ? { message: DECLINED } : { message: '400: invalid request: thinking block', status: 400 };
  const result = await host({ failure }).send([...turn(1), ...turn(2), context(3), question(3, 'TOXIN?')]);
  assert.deepEqual([result.asked.length, result.finish.failure.message], [3, DECLINED]);
});

/** As the library passes our sentence on: without the status. */
const UNSAID = { message: 'The model could not accept this request as sent. It was not retried unchanged.', code: 'PI_AI_ERROR' };

test('a refusal without a known reason does not end the conversation either', async () => {
  const { send, start } = host({ failure: UNSAID }), history = [...turn(1), context(2), question(2), answer(2, 'TOXIN'), context(3), question(3)];
  const first = await send(history);
  assert.deepEqual([first.finish, first.asked.length], [{ kind: 'stop' }, 3]);
  assert.equal(text(first.asked[1]), text(first.asked[0]));
  assert.match(text(first.asked[2]), /answer 1[^]*left out here[^]*question 3/);
  history.push(answer(3), context(4), question(4));
  start();
  assert.equal((await send(history)).asked.length, 1, 'what was refused is not sent again');
});

test('a conversation that is too long in words we do not know goes on with its newer half', async () => {
  const long = number => `${number} ${'x'.repeat(12_000)}`, limit = 50_000;
  const { send } = host({ declines: { test: sent => sent.length > limit }, failure: UNSAID }), history = [];
  const asked = [];
  for (let number = 1; number <= 9; number += 1) {
    history.push(context(number), question(number, long(number)));
    const result = await send(history);
    assert.deepEqual(result.finish, { kind: 'stop' });
    asked.push(result.asked.length);
    if (number > 1) assert.ok(text(result.asked.at(-1)).includes(long(number - 1)), 'the newest part stays');
    history.push(answer(number));
  }
  assert.ok(Math.max(...asked) === 3 && asked.filter(count => count === 3).length <= 3, `${asked}`);
});

test('a refusal that does not come twice leaves nothing out', async () => {
  let count = 0;
  const { send } = host({ declines: { test: () => ++count === 1 }, failure: UNSAID }), history = [...turn(1), ...turn(2), context(3), question(3)];
  assert.deepEqual((await send(history)).finish, { kind: 'stop' });
  history.push(answer(3), context(4), question(4));
  const { asked } = await send(history);
  assert.equal(asked.length, 1);
  assert.doesNotMatch(text(asked[0]), /left out here/);
});

test('when the question alone is refused too, the conversation keeps everything', async () => {
  const broken = { now: true }, { send } = host({ declines: { test: () => broken.now }, failure: count => ({ ...UNSAID, message: `${UNSAID.message} ${count}` }) });
  const history = [...turn(1), ...turn(2), context(3), question(3)], result = await send(history);
  assert.ok(result.asked.length <= 4);
  assert.match(result.finish.failure.message, / 1$/, 'the reason of the whole request is shown');
  broken.now = false; // The learner corrected the settings.
  history.push(context(4), question(4));
  assert.doesNotMatch(text((await send(history)).asked[0]), /left out here/);
});
