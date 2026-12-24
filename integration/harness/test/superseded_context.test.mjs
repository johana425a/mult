/** Old snapshots and old lesson states must not travel with every request, and nothing else may get lost (ADR 0110). */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { installDeclinedHistory } from '../declined_history.mjs';
import { DECLINED } from '../model_failures.mjs';
import { BEFORE_QUESTION, installSupersededContext, LESSON_STATE, questionSource, shareSent, withoutLessonState, withoutSuperseded } from '../superseded_context.mjs';
import { conversation, python } from './support/conversation.mjs';

const say = (role, id, blocks, kind = role) => ({ role, id, source: { kind }, content: blocks.map(block => typeof block === 'string' ? { type: 'text', text: block } : block) });
const system = say('system', 's', ['fixed rules'], 'system-prompt');
const context = (turn, size = 2000) => say('user', `c${turn}`, [`snapshot ${turn} ${'c'.repeat(size)}`], 'runtime-context');
const data = (text = '{"runtime_context": "2026-12-23"}') => text + BEFORE_QUESTION;
const lesson = (turn, size = 4000) => `\n\n${LESSON_STATE}state ${turn} ${'l'.repeat(size)}`;
const range = (words, state, after = '') => ({ start: words.length, end: words.length + state.length, length: words.length + state.length + after.length });
const question = (turn, { state = '', before = data(), words = `question ${turn}` } = {}) => {
  const text = words + state;
  const source = questionSource({ text, task_context: { task_id: `task-${turn}`,
    interaction: { runtime_context: before, lesson_range: state ? range(words, state) : undefined } } });
  return { ...say('user', `q${turn}`, [...(before ? [before] : []), text]), source };
};
const answer = (turn, text = `answer ${turn}`) => say('assistant', `a${turn}`, [text], 'model');
const call = (id, size = 10) => [say('assistant', `call-${id}`, [{ type: 'tool-call', id, name: 'read', arguments: '{}' }], 'model'),
  { ...say('tool', `result-${id}`, [`result ${id} ${'r'.repeat(size)}`]), toolCallId: id }];
const text = messages => messages.flatMap(message => message.content.map(block => block.text ?? block.name)).join('\n');
const ids = messages => messages.map(message => message.id);
const contexts = messages => ids(messages.filter(message => message.source.kind === 'runtime-context'));
const long = turns => Array.from({ length: turns }, (_, index) => [context(index + 1), question(index + 1, { state: lesson(index + 1) }),
  ...call(`${index + 1}`), answer(index + 1)]).flat();

/** Every request of a conversation, one for each answer. */
const requests = messages => messages.flatMap((message, index) => message.role === 'assistant' ? [messages.slice(0, index)] : []);

test('a short conversation goes out as it is', () => {
  const messages = [system, context(1, 900), question(1), answer(1), context(2, 900), question(2)];
  assert.equal(withoutSuperseded(messages), messages);
  assert.deepEqual(withoutSuperseded([]), []);
});

test('old snapshots and lesson states go, and what was said, done and read stays', () => {
  const messages = [system, ...long(6), context(7), question(7, { state: lesson(7) })], sent = withoutSuperseded(messages), words = text(sent);
  for (let turn = 1; turn < 7; turn += 1) {
    assert.match(words, new RegExp(`question ${turn}\\n`));
    assert.match(words, new RegExp(`read\\nresult ${turn} r+\\nanswer ${turn}`), 'a call keeps its result');
    assert.doesNotMatch(words, new RegExp(`(snapshot|state) ${turn} `));
  }
  assert.deepEqual(sent.slice(-2), messages.slice(-2), 'the coming question, its state and the newest snapshot are complete');
  assert.equal(sent[0], system);
  assert.equal(withoutSuperseded(sent), sent, 'a second look changes nothing');
  assert.equal(text(messages).match(/snapshot \d/g).length, 7, 'the session keeps its messages');
});

test('the requests of one answer begin alike, and nothing that went comes back', () => {
  const messages = [system, ...long(4), context(5), question(5, { state: lesson(5) }), ...call('5a', 50000), ...call('5b'), answer(5), ...long(9).slice(25)];
  let before = [], out = new Set();
  for (const request of requests(messages)) {
    const sent = withoutSuperseded(request), now = sent.map(message => JSON.stringify(message));
    const samePlace = request.at(-1).role === 'tool' || before.length === 0;
    if (samePlace) assert.deepEqual(now.slice(0, before.length), before, 'the provider knows the beginning');
    const words = text(sent), gone = [...text(request).matchAll(/(snapshot|state) \d+ /g)].map(([name]) => name).filter(name => !words.includes(name));
    for (const name of out) assert.ok(gone.includes(name), `${name} came back`);
    out = new Set(gone); before = now;
  }
  assert.ok(out.size > 10);
});

test('a small old piece in front of a long reading stays, because all of that would be read again', () => {
  const messages = [context(1, 4000), question(1), ...call('book', 60000), answer(1), context(2, 4000), question(2), answer(2), context(3, 4000), question(3)];
  assert.deepEqual(contexts(withoutSuperseded(messages)), ['c1', 'c3']);
});

test('a state stays until a later one replaces it', () => {
  const messages = [...long(3), context(4), question(4, { state: lesson(4) }), answer(4)];
  const rewrite = [...messages, question('rewrite')], chat = [...rewrite, answer('rewrite'), context(5), question(5), answer(5), context(6), question(6)];
  for (const request of [rewrite, chat]) {
    const words = text(withoutSuperseded(request));
    assert.match(words, /question 4\n\n\[Current-turn mastery_status snapshot\]\nstate 4 l+/);
    assert.doesNotMatch(words, /state 3/);
  }
});

test('what was looked up for one question stays, and words are never cut away', () => {
  const found = '\n\n[Current-turn question_bank read: the learner\'s wrong answers from every course]\n3 wrong answers';
  const asked = 'Which did I get wrong?', graded = '[Mastery] graded: correct';
  assert.equal(withoutLessonState(asked + lesson(1) + found, range(asked, lesson(1), found)), asked + found);
  assert.equal(withoutLessonState(graded + lesson(1), range(graded, lesson(1))), graded);
  assert.equal(withoutLessonState('an ordinary question'), 'an ordinary question');
  const onlyState = lesson(1);
  assert.equal(withoutLessonState(onlyState, range('', onlyState)), onlyState, 'a provider refuses an empty text');
  const words = '表を引用 🧭\n\n' + LESSON_STATE + Array.from({ length: 80 }, (_, i) => `| ${i + 1} | ${'x'.repeat(46)} |\n`).join('') + 'END-80';
  assert.equal(withoutLessonState(words), words);
  const ordinary = [question(1, { words }), answer(1), question(2), answer(2), question(3, { words })];
  assert.equal(withoutSuperseded(ordinary)[0].content.at(-1).text, words);
  const lessonTurns = [question(1, { words, state: '\n\n' + lesson(1) }), answer(1), question(2, { state: lesson(2) })];
  assert.equal(withoutSuperseded(lessonTurns)[0].content.at(-1).text, words);
});

test('runtime data goes only when a later question repeats it word for word', () => {
  const read = data(`{"sources": "${'s'.repeat(9000)}"}`), picture = { type: 'image', attachment: { id: 'p' } };
  const messages = [context(1, 4000), question(1, { before: data('{"seed": "earlier conversation"}') }), answer(1),
    context(2), { ...question(2, { before: read }), content: [...question(2, { before: read }).content, picture] }, answer(2),
    context(3), question(3), answer(3), context(4), question(4), answer(4), context(5), question(5)];
  const sent = withoutSuperseded(messages), of = id => sent.find(message => message.id === id).content;
  assert.equal(of('q1').length, 2);
  assert.deepEqual(of('q2'), messages[4].content);
  assert.deepEqual(of('q3').map(block => block.text), ['question 3']);
  assert.equal(of('q5').length, 2);
});

test('a snapshot that changed between two steps does not disturb the running answer', () => {
  const start = [...long(2), context(3), question(3, { state: lesson(3) }), ...call('3a', 4000)];
  const changed = [...start, context('3b'), ...call('3b')], before = withoutSuperseded(start);
  assert.deepEqual(withoutSuperseded(changed).slice(0, before.length), before);
  assert.deepEqual(contexts(withoutSuperseded([...changed, answer(3), context(4), question(4, { state: lesson(4) })])), ['c4']);
});

test('sessions of earlier versions keep the snapshot behind the question', () => {
  const messages = Array.from({ length: 5 }, (_, index) => [question(index + 1), context(index + 1, 4000), answer(index + 1)]).flat();
  const names = ids(withoutSuperseded([...messages, question(6), context(6)]));
  assert.deepEqual(names, ['q1', 'a1', 'q2', 'a2', 'q3', 'a3', 'q4', 'a4', 'q5', 'a5', 'q6', 'c6']);
});

test('22 short questions no longer carry 21 old snapshots', () => {
  // The numbers of issue 70: the learner's wishes are quoted in full beside each question, so each snapshot is longer than the last.
  const messages = Array.from({ length: 22 }, (_, index) => [context(index + 1, 1100 + 260 * index), question(index + 1), answer(index + 1, 'a'.repeat(120))]).flat().slice(0, -1);
  const size = list => text(list).length, last = messages.at(-2);
  assert.ok(size(messages) > 80000);
  assert.ok(size(withoutSuperseded(messages)) < 20000);
  assert.ok(withoutSuperseded(messages).includes(last));
});

test('what does not go out does not count for the size of a conversation', () => {
  const messages = [system, ...long(5), context(6), question(6, { state: lesson(6) })], share = shareSent(messages);
  const sent = new Map(withoutSuperseded(messages).map(message => [message.id, text([message]).length]));
  messages.forEach((message, index) => assert.ok(Math.abs(share[index] * text([message]).length - (sent.get(message.id) ?? 0)) < 8, message.id));
});

test('a declined part is still found, and its request is the shorter one', async () => {
  const asked = [], on = [], provider = async function* ({ messages }) {
    asked.push(messages);
    yield { type: 'finish', reason: /TOXIN/.test(text(messages)) ? { kind: 'error', failure: { message: `400: ${DECLINED}`, status: 400 } } : { kind: 'stop' } };
  };
  const run = (event, first, last, place = 0) => { const listener = on.filter(([name]) => name === event)[place]?.[1]; return listener ? listener(first, () => run(event, first, last, place + 1)) : last(); };
  const ctx = { on: (event, listener) => on.push([event, listener]), llm: { stream: request => run('llm/stream', request, () => provider(request)) } };
  installSupersededContext(ctx);
  installDeclinedHistory(ctx, { modelOf: () => 'model', saved: () => undefined, save: async () => {} });
  const { signal } = new AbortController(), messages = [system, ...long(3), context(4), question(4, { state: lesson(4) }), answer(4, 'the TOXIN blocks'), context(5), question(5, { state: lesson(5) })];
  const request = Object.freeze({ sessionId: 'one', signal, messages });
  for (let attempt = 0; attempt < 5; attempt += 1) {
    const { reason } = (await Array.fromAsync(ctx.llm.stream(request))).at(-1);
    if (reason.kind === 'stop') break;
    assert.deepEqual(await run('agent/request-error', { agent: { id: 'one' }, failure: reason.failure, signal }, async () => null), { kind: 'retry' });
  }
  assert.equal(asked.length, 2);
  assert.doesNotMatch(text(asked[0]), /snapshot 1/);
  assert.match(text(asked[1]), /answer 3[^]*left out here[^]*question 5/);
  assert.doesNotMatch(text(asked[1]), /TOXIN|snapshot 1/);
});

test('the lesson writes its state under the heading that is looked for here', () => {
  const source = readFileSync(new URL('../../../upstream/DeepTutor/deeptutor/capabilities/mastery/loop.py', import.meta.url), 'utf8');
  assert.ok(source.includes(JSON.stringify(LESSON_STATE)));
  assert.ok(source.includes('"[Current-turn question_bank read:'));
});

/** A lesson of the Host's own sessions: each question brings new wishes, a new state and, sometimes, a file to read. */
async function lessons(f, turns) {
  const wishes = [];
  let last;
  for (let turn = 1; turn <= turns; turn += 1) {
    wishes.push(`${turn}. wish ${turn} ${'w'.repeat(300)}`);
    const words = `Question ${turn}: go on.`, state = lesson(turn);
    last = await f.ask(words + state, { lesson_range: range(words, state),
      runtime_context: '{"runtime_context": "2026-12-23"}', learner_requirements: wishes.join('\n') });
    assert.equal(last.state.status, 'completed', `turn ${turn}: ${JSON.stringify(last.state.error)}`);
  }
  return last;
}

test('a long lesson of the Host sends its questions, answers and tool results, and one state', { skip: !python, timeout: 60000 }, async () => {
  let folder;
  const f = await conversation({ window: 1000000, answer: 'An answer.', calls: (turn, step) => turn % 2 && step === 1 ? [['read', { file_path: join(folder, 'a.txt') }]] : [] });
  try {
    folder = f.folder; await writeFile(join(folder, 'a.txt'), 'the page that was read');
    const { sent: [{ text: words, messages }] } = await lessons(f, 8);
    const count = pattern => words.match(pattern)?.length ?? 0;
    assert.deepEqual([count(/Question \d: go on\./g), count(/An answer\./g), count(/the page that was read/g)], [8, 7, 4]);
    assert.deepEqual([count(/mastery_status snapshot/g), count(/state 8 /g), count(/This snapshot supersedes/g), count(/^1\. wish 1 /gm), count(/^8\. wish 8 /gm)], [1, 1, 1, 1, 1]);
    messages.forEach((message, index) => {
      if (message.role === 'tool') assert.ok(messages[index - 1].tool_calls.some(item => item.id === message.tool_call_id), 'a result follows its call');
    });
    // Between two questions the provider reads the same beginning again.
    for (const [index, { turn, messages: next }] of f.requests.entries()) {
      const before = f.requests[index - 1];
      if (before?.turn === turn) assert.deepEqual(next.slice(0, before.messages.length), before.messages);
    }
  } finally { await f.close(); }
});

test('a summary quotes the words of the learner, not the state of the lesson behind them', { skip: !python, timeout: 60000 }, async () => {
  const f = await conversation({ window: 32768 });
  try {
    await lessons(f, 14);
    const summary = f.requests.find(item => item.summary), quoted = f.requests.at(-1).text.match(/<earlier-messages-from-the-user>[^]*<\/earlier-messages-from-the-user>/)[0];
    assert.match(quoted, /- Question 1: go on\.\n/);
    assert.doesNotMatch(quoted, /mastery_status|state \d/);
    assert.ok(summary.text.match(/mastery_status snapshot/g)?.length <= 1, 'old states are not summarized either');
  } finally { await f.close(); }
});
