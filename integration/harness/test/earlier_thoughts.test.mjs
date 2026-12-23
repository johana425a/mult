/** Thoughts go back as thoughts, to the model that had them, and to no other (ADR 0093). */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installEarlierThoughts, thoughtsApart } from '../earlier_thoughts.mjs';

const thought = { type: 'reasoning', text: 'The learner asks about membranes.' }, said = { type: 'text', text: 'A membrane is a bilayer.' };
const call = { type: 'tool-call', id: 'one', name: 'read', arguments: '{}' };
const question = { role: 'user', id: 'q', content: [{ type: 'text', text: 'And its proteins?' }], source: { kind: 'user' } };

/** An answer as the library keeps it: written over the connection that this turn had. */
const answer = (content, { provider = 'deepsteam-workspace-1', model = 'dsexec_1', by = 'deepseek-flash' } = {}) => ({ role: 'assistant', id: 'a', content,
  source: { kind: 'model', provider, model, replayState: { response: { kind: 'pi-ai', version: 1, api: 'openai-completions', provider, model, responseModel: by, stopReason: 'stop' },
    blocks: content.map(({ type }) => ({ type })) } } });
const now = { provider: 'deepsteam-workspace-2', model: 'dsexec_2' };

test('the same model behind a new connection gets its thoughts back in their own field', () => {
  const earlier = answer([thought, said]), [sent] = thoughtsApart({ ...now, messages: [earlier, question] }, 'deepseek/deepseek-flash');
  assert.deepEqual(sent.content, [thought, said]);
  // The library compares these, and writes the thoughts of "another model" into the answer.
  for (const place of [sent.source, sent.source.replayState.response]) assert.deepEqual([place.provider, place.model], [now.provider, now.model]);
  assert.deepEqual(sent.source.replayState.blocks, earlier.source.replayState.blocks);
  assert.equal(earlier.source.provider, 'deepsteam-workspace-1', 'the conversation on disk stays as it is');
});

test('another model gets the answer without the thoughts', () => {
  const messages = [answer([thought, said]), answer([thought]), answer([thought, call]), answer([said]), question];
  const sent = thoughtsApart({ ...now, messages }, 'gpt-6-luna');
  assert.deepEqual(sent.map(message => message.content), [[said], [call], [said], question.content]);
  assert.equal(sent[0].source.replayState, undefined, 'it describes blocks that are gone');
});

test('nothing changes where there is nothing to do', () => {
  const messages = [answer([said], now), answer([thought, said], now), question];
  assert.equal(thoughtsApart({ ...now, messages }, 'deepseek-flash'), messages);
});

test('the built-in DeepSeek connection gets something in place of a missing thought', () => {
  const route = { provider: 'deepseek-official', model: 'deepseek-flash' }, own = [answer([thought, said], route), answer([call], route)];
  const messages = [...own, answer([thought, said]), question], [first, step, foreign] = thoughtsApart({ ...route, messages }, 'deepseek-flash');
  assert.equal(first, own[0]);
  assert.deepEqual(step.content, [{ type: 'reasoning', text: ' ' }, call]);
  assert.deepEqual(foreign.content, [{ type: 'reasoning', text: ' ' }, said]);
  assert.equal(thoughtsApart({ ...route, messages: own, reasoningEffort: 'off' }, 'deepseek-flash'), own, 'without thinking it asks for none');
});

test('the changed conversation is sent once', async () => {
  let listener; const asked = [];
  const stream = payload => listener(payload, () => { asked.push(payload); return 'answered'; });
  installEarlierThoughts({ on: (_event, added) => { listener = added; }, llm: { stream } }, { modelOf: () => ({ model: 'gpt-6-luna' }) });
  assert.equal(stream(Object.freeze({ ...now, sessionId: 's', messages: [answer([thought, said]), question] })), 'answered');
  assert.equal(asked.length, 1);
  assert.deepEqual([asked[0].sessionId, asked[0].messages[0].content], ['s', [said]]);
});
