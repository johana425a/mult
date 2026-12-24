/** The conversation that a new session starts from (ADR 0036). */
import test from 'node:test';
import assert from 'node:assert/strict';
import { SEED, conversationSeed, shorterSeed } from '../conversation_seed.mjs';

const rows = (count, size) => Array.from({ length: count }, (_, n) => ({ role: n % 2 ? 'assistant' : 'user', content: `row-${n} ` + 'x'.repeat(size) }));
const shown = text => JSON.parse(text.slice(text.lastIndexOf('\n') + 1));

test('a seed gets shorter from its oldest end and always says how much there is to read', () => {
  const history = JSON.stringify(rows(20, 1000)), whole = conversationSeed(history);
  assert.ok(whole.whole && whole.text.endsWith(history));
  const half = shorterSeed(whole.text, 10000);
  assert.ok(half.length < 11000 && half.includes(`the newest ${shown(half).length} of 20 messages`) && half.includes(`(${history.length} characters)`));
  assert.ok(shown(half).at(-1).content.startsWith('row-19 ') && !half.includes('row-1 '));
  // What was said about the whole conversation still holds when it gets shorter again.
  const less = shorterSeed(half, 3000);
  assert.ok(less.includes(`the newest ${shown(less).length} of 20 messages`) && less.includes(`(${history.length} characters)`));
  assert.ok(shown(less).length < shown(half).length && shown(less).at(-1).content.startsWith('row-19 '));
  // Without any room the pointer stays, with the rules for what the learner asked for.
  const none = shorterSeed(less, 0);
  assert.match(none, /still apply unless changed later[^]*section=history/);
  assert.ok(!none.includes('row-'));
  assert.equal(shorterSeed(none, 0), null);
  for (const text of [whole.text, half, less, none]) assert.equal(SEED.exec(`${text}\n\nSummary`)[0], text);
});

test('a long message keeps its start and its end, and the count of what is gone', () => {
  const long = JSON.stringify([{ role: 'user', content: 'Why?' }, { role: 'assistant', content: 'HEAD' + 'y'.repeat(60000) + 'TAIL' }]);
  let text = conversationSeed(long).text;
  for (const room of [12000, 4000, 1800]) {
    text = shorterSeed(text, room);
    const answer = shown(text).at(-1).content, [marker, gone] = /\n\[\.\.\. (\d+) characters left out here \.\.\.\]\n/.exec(answer);
    assert.ok(answer.startsWith('HEAD') && answer.endsWith('TAIL') && answer.length < room);
    assert.equal(answer.length - marker.length + Number(gone), 60008);
  }
});
