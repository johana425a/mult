/** What a model gets of the earlier answers, its own and those of other models (ADR 0093). */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installEarlierAnswers, forModel } from '../earlier_answers.mjs';

const thought = { type: 'reasoning', text: 'The learner asks about membranes.' }, said = { type: 'text', text: 'A membrane is a bilayer.' };
const call = { type: 'tool-call', id: 'one', name: 'read', arguments: '{}' };
const question = { role: 'user', id: 'q', content: [{ type: 'text', text: 'And its proteins?' }], source: { kind: 'user' } };

/** An answer as the library keeps it: written over the connection that this turn had. */
const answer = (content, { provider = 'deepsteam-workspace-1', model = 'dsexec_1', by = 'deepseek-flash' } = {}) => ({ role: 'assistant', id: 'a', content,
  source: { kind: 'model', provider, model, replayState: { response: { kind: 'pi-ai', version: 1, api: 'openai-completions', provider, model, responseModel: by, stopReason: 'stop' },
    blocks: content.map(({ type }) => ({ type })) } } });
const now = { provider: 'deepsteam-workspace-2', model: 'dsexec_2' };

test('the same model behind a new connection gets its thoughts back in their own field', () => {
  const earlier = answer([thought, said]), [sent] = forModel({ ...now, messages: [earlier, question] }, 'deepseek/deepseek-flash');
  assert.deepEqual(sent.content, [thought, said]);
  // The library compares these, and writes the thoughts of "another model" into the answer.
  for (const place of [sent.source, sent.source.replayState.response]) assert.deepEqual([place.provider, place.model], [now.provider, now.model]);
  assert.deepEqual(sent.source.replayState.blocks, earlier.source.replayState.blocks);
  assert.equal(earlier.source.provider, 'deepsteam-workspace-1', 'the conversation on disk stays as it is');
});

test('another model gets the answer without the thoughts', () => {
  const messages = [answer([thought, said]), answer([thought]), answer([thought, call]), answer([said]), question];
  const sent = forModel({ ...now, messages }, 'gpt-6-luna');
  assert.deepEqual(sent.map(message => message.content), [[said], [call], [said], question.content]);
  assert.equal(sent[0].source.replayState, undefined, 'it describes blocks that are gone');
});

const called = (...ids) => ids.map(id => ({ ...call, id })), result = toolCallId => ({ role: 'tool', id: `r-${toolCallId}`, toolCallId, content: [{ type: 'text', text: 'page' }], source: { kind: 'tool', callId: toolCallId } });
const names = messages => messages.flatMap(message => message.role === 'tool' ? [`=${message.toolCallId}`] : message.role === 'assistant' ? message.content.filter(block => block.type === 'tool-call').map(block => block.id) : []);

test('the calls of another model get names that every service takes, and so do their results', () => {
  const long = 'chatcmpl-tool-' + 'a'.repeat(40);
  const messages = [answer(called('functions.read:0', 'functions.read:1')), result('functions.read:0'), result('functions.read:1'), question,
    answer(called('functions.read:0')), result('functions.read:0'), answer(called(long + '1', long + '2')), result(long + '1'), result(long + '2'),
    answer(called('call_7'), now), result('call_7'), answer(called('call_7')), result('call_7')];
  const sent = forModel({ ...now, messages }, 'claude-opus-5-6'), cut = long.slice(0, 40);
  assert.deepEqual(names(sent), ['functions_read_0', 'functions_read_1', '=functions_read_0', '=functions_read_1', 'functions_read_0_2', '=functions_read_0_2',
    cut, cut.slice(0, 38) + '_2', '=' + cut, '=' + cut.slice(0, 38) + '_2', 'call_7', '=call_7', 'call_7_2', '=call_7_2']);
  assert.equal(sent[9], messages[9], 'a call of this connection keeps its name');
  assert.equal(forModel({ ...now, messages: sent }, 'claude-opus-5-6'), sent, 'the second time there is nothing left to do');
});

test('a model keeps its own names, without the part that belongs to one connection', () => {
  const messages = [answer(called('functions.read:0')), result('functions.read:0'), answer(called('call_1|fc_' + 'a'.repeat(50))), result('call_1|fc_' + 'a'.repeat(50)), question];
  assert.deepEqual(names(forModel({ ...now, messages }, 'deepseek-flash')), ['functions.read:0', '=functions.read:0', 'call_1', '=call_1']);
  // The Claude format writes its colon as an underscore, so no other call may have that name.
  const mixed = [answer(called('functions.read:0')), result('functions.read:0'), answer(called('functions.read:0'), { by: 'kimi-k3' }), result('functions.read:0'), question];
  assert.deepEqual(names(forModel({ ...now, messages: mixed }, 'deepseek-flash')), ['functions.read:0', '=functions.read:0', 'functions_read_0_2', '=functions_read_0_2']);
});

test('nothing changes where there is nothing to do', () => {
  const messages = [answer([said], now), answer([thought, said], now), question];
  assert.equal(forModel({ ...now, messages }, 'deepseek-flash'), messages);
});

test('the built-in DeepSeek connection gets something in place of a missing thought', () => {
  const route = { provider: 'deepseek-official', model: 'deepseek-flash' }, own = [answer([thought, said], route), answer([call], route)];
  const messages = [...own, answer([thought, said]), question], [first, step, foreign] = forModel({ ...route, messages }, 'deepseek-flash');
  assert.equal(first, own[0]);
  assert.deepEqual(step.content, [{ type: 'reasoning', text: ' ' }, call]);
  assert.deepEqual(foreign.content, [{ type: 'reasoning', text: ' ' }, said]);
  const byAccount = { ...route, provider: 'deepseek-account' };
  assert.deepEqual(forModel({ ...byAccount, messages: own }, 'deepseek-flash').map(message => message.content[0]), [thought, { type: 'reasoning', text: ' ' }]);
  assert.equal(forModel({ ...route, messages: own, reasoningEffort: 'off' }, 'deepseek-flash'), own, 'without thinking it asks for none');
});

test('what went through here once stays as it is', () => {
  const routes = [now, { provider: 'deepseek-official', model: 'deepseek-flash' }, { provider: 'deepseek-account', model: 'deepseek-flash' }];
  const contents = [[thought, said], [thought], [said], [thought, ...called('functions.read:0')], called('functions.read:0'), called('call_1|fc_1', 'call_1|fc_2')];
  for (const route of routes) for (const reasoningEffort of ['off', 'high']) for (const name of ['deepseek-flash', 'gpt-6-luna']) {
    const messages = routes.flatMap(from => contents.map(content => answer(content, from)));
    const sent = forModel({ ...route, reasoningEffort, messages }, name);
    assert.equal(forModel({ ...route, reasoningEffort, messages: sent }, name), sent, 'the Host would ask itself for ever');
  }
});

test('the changed conversation is sent once', async () => {
  let listener; const asked = [];
  const stream = payload => listener(payload, () => { asked.push(payload); return 'answered'; });
  installEarlierAnswers({ on: (_event, added) => { listener = added; }, llm: { stream } }, { modelOf: () => ({ model: 'gpt-6-luna' }) });
  assert.equal(stream(Object.freeze({ ...now, sessionId: 's', messages: [answer([thought, said]), question] })), 'answered');
  assert.equal(asked.length, 1);
  assert.deepEqual([asked[0].sessionId, asked[0].messages[0].content], ['s', [said]]);
});
