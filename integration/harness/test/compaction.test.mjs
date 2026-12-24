/** Long conversations on a scripted local model. The official session, token
 * meter and agent loop are real; there is no cloud inference. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { contextBudget, digestMessages, evenLimit, keepFinishedAnswer, quoteMessages, readableStart, shortenMessages, statedWindow, writtenSummary } from '../compaction.mjs';
import { denseTokens } from '../token_estimate.mjs';
import { conversation, python } from './support/conversation.mjs';

const FACT = 'My exam is on March 9. Always answer with a table.';

test('a conversation longer than the window goes on, with the first requirement word for word', { skip: !python, timeout: 120000 }, async () => {
  const f = await conversation({ window: 32768 }), steps = [];
  try {
    for (let i = 1; i <= 14; i += 1) {
      const { state, events, sent } = await f.ask(i === 1 ? FACT : `Question ${i}: go on.`);
      steps.push(...events.map(event => event.type).filter(type => type.startsWith('compaction/')));
      assert.equal(state.status, 'completed', `turn ${i}: ${JSON.stringify(state.error)}`);
      const answered = sent.at(-1);
      assert.ok(answered.text.includes(FACT), `turn ${i} lost the first requirement`);
      if (i > 1) assert.ok(answered.text.includes(`Question ${i}: go on.`));
      // The summary is written by the model of the turn that needs it.
      assert.ok(sent.every(item => item.model === `dsexec_turn_${i}` && !item.refused));
    }
    assert.ok(f.requests.some(item => item.summary), 'the conversation was compacted');
    assert.ok(steps.length && steps.every((type, i) => type === (i % 2 ? 'compaction/end' : 'compaction/start')), steps.join());
  } finally { await f.close(); }
});

test('a provider with a smaller window than declared is asked again with a shorter history', { skip: !python, timeout: 120000 }, async () => {
  const f = await conversation({ window: 24576, declared: 65536 });
  try {
    for (let i = 1; i <= 8; i += 1) {
      const { state, sent } = await f.ask(i === 1 ? FACT : `Question ${i}: go on.`);
      assert.equal(state.status, 'completed', `turn ${i}: ${JSON.stringify(state.error)}`);
      assert.ok(sent.at(-1).text.includes(FACT));
    }
    assert.ok(f.requests.some(item => item.refused));
  } finally { await f.close(); }
});

test('a conversation goes on when no model writes a summary, and after a switch to a small model', { skip: !python, timeout: 120000 }, async () => {
  const f = await conversation({ window: 200000, failSummaries: true });
  try {
    for (let i = 1; i <= 9; i += 1) assert.equal((await f.ask(i === 1 ? FACT : `Question ${i}: go on.`)).state.status, 'completed');
    f.limits.window = f.limits.declared = 24576;
    const { state, sent } = await f.ask('Question 10: go on.');
    assert.equal(state.status, 'completed', JSON.stringify(state.error));
    assert.ok(sent.at(-1).text.includes(FACT) && sent.at(-1).text.includes('Shortened copy of the earlier conversation'));
  } finally { await f.close(); }
});

test('a message that the model cannot read whole ends with that reason and is never shortened', { skip: !python, timeout: 60000 }, async () => {
  const f = await conversation({ window: 24576 });
  try {
    await f.ask(FACT);
    const { state } = await f.ask('Summarize: ' + 'A protein is a chain of amino acids. '.repeat(3500));
    assert.equal(state.status, 'failed');
    assert.equal(state.error.code, 'CONTEXT_WINDOW_EXCEEDED');
  } finally { await f.close(); }
});

/** Numbered lines, so that a test sees which part of a text is missing. */
const lines = (name, count = 750) => Array.from({ length: count }, (_, i) => `${name} ${String(i).padStart(5, '0')} ${'fact '.repeat(5)}`);
const unseen = (text, name) => lines(name).filter(line => !text.includes(line)).length;
const PARTS = ['alpha', 'beta', 'gamma', 'delta'];
const readAll = f => Promise.all(PARTS.map(name => writeFile(join(f.folder, `${name}.txt`), lines(name).join('\n'))));
const readPart = (f, name) => ['read', { file_path: join(f.folder, `${name}.txt`) }];

test('a large tool result reaches the model whole, and is shortened only after that', { skip: !python, timeout: 120000 }, async () => {
  const f = await conversation({ window: 32768, answer: 'All read.', calls: (turn, step) =>
    turn === 2 && step <= PARTS.length ? [readPart(f, PARTS[step - 1])] : [] });
  try {
    await readAll(f); await f.ask(FACT);
    const { state, events, sent } = await f.ask('Read all four files.');
    assert.equal(state.status, 'completed', JSON.stringify(state.error));
    PARTS.forEach((name, index) => assert.equal(unseen(sent[index + 1].text, name), 0, `the model saw all of ${name}`));
    const last = sent.at(-1).text;
    assert.ok(unseen(last, 'alpha') > 0 && last.includes('removed after you had read it'));
    assert.ok(!last.includes('You have NOT read'));
    // Shortening is the model's view. The learner sees each result once, as it was.
    const results = events.filter(event => event.type === 'tool/result');
    assert.deepEqual(results.map(event => [event.tool_name, unseen(event.text, PARTS[results.indexOf(event)])]), PARTS.map(() => ['read', 0]));
    assert.ok(sent.every(item => !item.refused));
  } finally { await f.close(); }
});

test('results that cannot fit together say what the model has not read', { skip: !python, timeout: 120000 }, async () => {
  const f = await conversation({ window: 24576, answer: 'Read.', calls: (turn, step) =>
    step > 1 ? [] : turn === 1 ? [readPart(f, 'alpha')] : turn === 2 ? [...PARTS.slice(1).map(name => readPart(f, name)), ['glob', { pattern: '*.txt' }]] : [] });
  try {
    await readAll(f); await f.ask(FACT);
    const { state, sent } = await f.ask('Read the other files at once.');
    assert.equal(state.status, 'completed', JSON.stringify(state.error));
    const { text, refused } = sent.at(-1);
    assert.ok(!refused && text.includes(FACT));
    // The old result went first, the short one stays whole, and the start of each new one is there.
    assert.ok(unseen(text, 'alpha') > 500 && text.includes('alpha.txt'));
    for (const name of PARTS.slice(1)) assert.ok(unseen(text, name) > 0 && unseen(text, name) < 700, name);
    assert.equal(text.split('You have NOT read').length - 1, 3);
  } finally { await f.close(); }
});

const sizes = sent => JSON.stringify(sent.map(item => [item.summary ? 'summary' : 'answer', item.tokens, Boolean(item.refused)]));
for (const [name, declared, silent, refused] of [['declared', 20480, false, 0], ['undeclared', 1000000, false, 1], ['unstated', 1000000, true, 6]]) {
  test(`a switch to a much smaller model takes few steps, its size being ${name}`, { skip: !python, timeout: 120000 }, async () => {
    const f = await conversation({ window: 1000000 });
    try {
      for (let i = 1; i <= 30; i += 1) await f.ask(i === 1 ? FACT : `Question ${i}: go on.`);
      Object.assign(f.limits, { window: 20480, declared, silent });
      const { state, sent } = await f.ask('Question 31: go on.');
      assert.equal(state.status, 'completed', JSON.stringify(state.error));
      assert.ok(sent.at(-1).text.includes(FACT) && !sent.at(-1).refused);
      assert.ok(sent.filter(item => item.summary && !item.refused).length <= 4, sizes(sent));
      assert.ok(sent.filter(item => item.refused).length <= refused, sizes(sent));
      if (silent) return;
      // What the provider said also holds for the next turn.
      const next = await f.ask('Question 32: go on.');
      assert.equal(next.state.status, 'completed');
      assert.ok(next.sent.every(item => !item.refused), sizes(next.sent));
    } finally { await f.close(); }
  });
}

test('a refusal without a size is understood when a request leaves out parts of old messages', { skip: !python, timeout: 120000 }, async () => {
  const f = await conversation({ window: 1000000 }), more = { runtime_context: 'The folder holds these notes. ' + 'membranes.pdf '.repeat(300) };
  try {
    for (let i = 1; i <= 8; i += 1) await f.ask(i === 1 ? FACT : `Question ${i}: go on.`, more);
    Object.assign(f.limits, { window: 20480, declared: 1000000, silent: true });
    for (let i = 9; i <= 11; i += 1) {
      const { state, sent } = await f.ask(`Question ${i}: go on.`, more);
      assert.equal(state.status, 'completed', `turn ${i}: ${JSON.stringify(state.error)} ${sizes(sent)}`);
      assert.ok(sent.at(-1).text.includes(FACT), `turn ${i} lost the first requirement`);
    }
  } finally { await f.close(); }
});

// After "regenerate", on a branch, or when a stored session is gone: nothing comes before the first question, so there is
// nothing to summarize. Before, that question and all later ones of the conversation failed.
for (const [name, declared, silent, refused] of [['declared', 0, false, 0], ['undeclared', 1000000, false, 1], ['unstated', 1000000, true, 2]]) {
  // The Host asks for a shorter answer where it knows that there is less room.
  const answer = declared ? 4096 : 0;
  test(`a new session starts from a shorter conversation when the model has no room for all of it, its size being ${name}`, { skip: !python, timeout: 120000 }, async () => {
    const f = await conversation({ window: 1000000, answer: 'Yes.' });
    try {
      const fixed = (await f.ask('Hello.')).sent[0].tokens, window = fixed + answer + 4000;
      Object.assign(f.limits, { window, declared: declared || window, silent });
      const history = JSON.stringify(Array.from({ length: 14 }, (_, n) => ({ role: n % 2 ? 'assistant' : 'user', content: `row-${n} ` + 'x'.repeat(1600) })));
      const branch = (turn, parent) => ({ history, runtime_context: 'NOTES', native_branch: { turn, path: turn, ...(parent ? { parent_turn: parent, parent_path: parent } : {}) } });
      const { state, sent, events } = await f.ask('Which row was the last one?', branch('two'));
      assert.equal(state.status, 'completed', JSON.stringify(state.error));
      assert.ok(sent.filter(item => item.refused).length <= refused, sizes(sent));
      const { text } = sent.at(-1);
      for (const part of ['row-13 ', 'of 14 messages', 'section=history', 'NOTES', 'Which row was the last one?']) assert.ok(text.includes(part), part);
      assert.ok(!text.includes('row-0 '));
      // The learner wrote one question. The shorter copy is for the model alone.
      assert.deepEqual(events.filter(event => event.type === 'user/message').map(event => event.text), ['Which row was the last one?']);
      // The session goes on, and learns what the store condenses of the part that it does not hold.
      const next = await f.ask('And before that?', { ...branch('three', 'two'), history_summary: 'ROWS-CONDENSED' });
      assert.equal(next.state.status, 'completed', JSON.stringify(next.state.error));
      assert.equal(next.state.session_id, state.session_id);
      assert.ok(next.sent.at(-1).text.includes('has not seen in full:\nROWS-CONDENSED'));
    } finally { await f.close(); }
  });
}

test('a window that the learner has made larger counts at the next question', { skip: !python, timeout: 60000 }, async () => {
  const f = await conversation({ window: 8192, declared: 65536 });
  try {
    const { state, sent } = await f.ask('Hello.');
    assert.equal(state.status, 'failed');
    assert.ok(sent.length && sent.every(item => item.refused));
    f.limits.window = 200000;
    for (const text of ['Again.', 'And now?']) {
      const next = await f.ask(text);
      assert.equal(next.state.status, 'completed', JSON.stringify(next.state.error));
      assert.deepEqual(next.sent.map(item => [item.refused, item.summary]), [[undefined, false]], 'one request, and nothing was summarized');
    }
  } finally { await f.close(); }
});

test('a question that is longer than the declared window is sent once as it is', { skip: !python, timeout: 60000 }, async () => {
  const f = await conversation({ window: 1000000, declared: 24576 });
  try {
    const question = 'Summarize: ' + 'A protein is a chain of amino acids. '.repeat(3500);
    const { state, sent } = await f.ask(question);
    assert.equal(state.status, 'completed', JSON.stringify(state.error));
    assert.ok(sent.length === 1 && sent[0].text.includes(question));
  } finally { await f.close(); }
});

test('space is shared evenly and a cut text says how much is missing', () => {
  assert.equal(evenLimit([10, 20], 100), Infinity);
  assert.equal(evenLimit([10, 100, 100], 110), 50);
  assert.equal(readableStart([{ type: 'text', text: 'short' }], 100), null);
  const cut = readableStart([{ type: 'text', text: 'ab\u{1F600}'.repeat(100) }, { type: 'image' }], 7);
  assert.equal(cut[0].text, 'ab\u{1F600}ab');
  assert.equal(cut[1].type, 'image');
  assert.match(cut[2].text, /has 400 characters.*first 6 are above\. You have NOT read the other 394/s);
  const long = shortenMessages([{ role: 'system', content: [{ type: 'text', text: 'x'.repeat(5000) }] },
    { role: 'user', content: [{ type: 'text', text: 'keep this' }] }, { role: 'assistant', content: [{ type: 'text', text: 'y'.repeat(9000) }] }], 0.5);
  assert.deepEqual(long.map(message => message.content[0].text.length > 4600), [true, false, false]);
  assert.equal(long[1].content[0].text, 'keep this');
  const [{ content: [call] }] = shortenMessages([{ role: 'assistant', content: [{ type: 'tool-call', id: 'a', name: 'write', arguments: JSON.stringify({ text: 'z'.repeat(9000) }) }] }], 0.1);
  assert.ok(call.arguments.length < 1200 && JSON.parse(call.arguments).shortened);
});

test('a refusal that names the size of the window is understood', () => {
  assert.equal(statedWindow("This model's maximum context length is 131072 tokens. However, you requested 140000 tokens."), 131072);
  for (const message of ['Prompt too long', '', undefined]) assert.equal(statedWindow(message), Infinity);
});

test('budgets leave room for the answer, also in a small window', () => {
  assert.equal(contextBudget(undefined, 4096), null);
  for (const [window, output] of [[8192, 8192], [32768, 8192], [65536, 8192], [1000000, 8192]]) {
    const budget = contextBudget(window, output);
    assert.ok(budget.threshold < budget.hard && budget.retain < budget.threshold && budget.hard < window, String(window));
  }
  assert.equal(denseTokens('membrane'), 0);
  assert.equal(denseTokens('细胞膜'.repeat(100)), 105);
});

test('quotes keep the first and the newest messages and say what is missing', () => {
  const texts = Array.from({ length: 40 }, (_, index) => `message ${index} ` + 'x'.repeat(300));
  const quoted = quoteMessages(texts, 3000);
  for (const index of [0, 1, 2, 39]) assert.ok(quoted.includes(`message ${index} `));
  assert.ok(!quoted.includes('message 10 ') && quoted.includes('messages left out]'));
  assert.equal(quoteMessages(['', '  ']), '');
  assert.equal(quoteMessages(['twice', 'twice']).match(/twice/g).length, 1);
  assert.deepEqual(writtenSummary([{ type: 'text', text: 'summary' }, { type: 'text', text: quoted }]), [{ type: 'text', text: 'summary' }]);
});

test('a shortened copy names the tools and marks what is cut', () => {
  const message = (role, text, extra = []) => ({ role, content: [{ type: 'text', text }, ...extra] });
  const digest = digestMessages([message('system', 'rules'), message('user', FACT),
    message('assistant', 'y'.repeat(5000), [{ type: 'tool-call', name: 'read' }]), message('user', 'next')], 4000);
  assert.ok(digest.includes(FACT) && digest.includes('(used read)') && digest.includes('[...]') && !digest.includes('rules'));
  assert.ok(digestMessages([message('user', 'old'), message('user', 'z'.repeat(700))], 710).includes('[older messages left out]'));
});

test('a finished answer survives a size report that exceeds the declared window', () => {
  const overflow = { type: 'finish', reason: { kind: 'error', failure: { code: 'CONTEXT_WINDOW_EXCEEDED', message: 'pi-ai detected context overflow' } } };
  assert.deepEqual(keepFinishedAnswer(overflow, true).reason, { kind: 'stop' });
  assert.equal(keepFinishedAnswer(overflow, false), overflow);
  const refused = { type: 'finish', reason: { kind: 'error', failure: { code: 'CONTEXT_WINDOW_EXCEEDED', message: 'HTTP 400' } } };
  assert.equal(keepFinishedAnswer(refused, true), refused);
});
