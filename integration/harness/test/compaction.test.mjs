/** Long conversations on a scripted local model. The official session, token
 * meter and agent loop are real; there is no cloud inference. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdtemp, mkdir, writeFile } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHost } from '../host.mjs';
import { contextBudget, denseTokens, digestMessages, evenLimit, keepFinishedAnswer, quoteMessages, readableStart, shortenMessages, statedWindow, writtenSummary } from '../compaction.mjs';
import { requestCredential } from '../credentials.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const python = process.env.DEEPSTEAM_HARNESS_TEST_PYTHON;
const FACT = 'My exam is on March 9. Always answer with a table.';
const ANSWER = 'The membrane is a lipid bilayer with proteins in it. '.repeat(160);
const SUMMARY = '## Primary Request and Intent\n- The user studies membranes.\n' + ['Key Technical Concepts', 'Files and Code',
  'Errors and Fixes', 'Pending Jobs', 'Current Work', 'Next Step', 'Critical Context'].map(name => `## ${name}\n- (none)\n`).join('');
const words = message => typeof message?.content === 'string' ? message.content
  : (message?.content ?? []).map(part => part.text ?? '').join('\n');

/** Every turn gets a model name of its own, as an own-key model does. */
async function conversation({ window, declared = window, failSummaries = false, calls = () => [], answer = ANSWER } = {}) {
  const root = await mkdtemp(join(process.env.DEEPSTEAM_HARNESS_TEST_ROOT, 'compaction-'));
  const profile = join(root, 'profile'), folder = join(root, 'folder');
  await Promise.all([mkdir(profile), mkdir(folder)]);
  const requests = []; let turn = 0;
  const limits = { window, declared };
  const server = createServer(async (req, res) => {
    let raw = ''; for await (const chunk of req) raw += chunk;
    const input = JSON.parse(raw);
    const summary = words(input.messages.at(-1)).includes('compaction engine');
    const tokens = Math.ceil(raw.length / 4);
    const request = { turn, model: input.model, summary, tokens, text: input.messages.map(words).join('\n'), tools: input.tools };
    requests.push(request);
    if (tokens + (input.max_tokens ?? input.max_completion_tokens) > limits.window || (summary && failSummaries)) {
      request.refused = true;
      res.writeHead(400, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: { message: summary && failSummaries ? 'refused'
        : limits.silent ? 'Prompt too long' : `This model's maximum context length is ${limits.window} tokens.` } }));
      return;
    }
    const chunk = (delta, finish, usage) => 'data: ' + JSON.stringify({ id: 'fixture', object: 'chat.completion.chunk',
      created: 0, model: input.model, choices: [{ index: 0, delta, finish_reason: finish }], ...(usage ? { usage } : {}) }) + '\n\n';
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    const step = requests.filter(item => item.turn === turn && !item.summary && !item.refused).length;
    const wanted = summary ? [] : calls(turn, step);
    res.end(chunk(wanted.length ? { tool_calls: wanted.map(([name, args], index) => ({ index, id: `call-${turn}-${step}-${index}`,
      type: 'function', function: { name, arguments: JSON.stringify(args) } })) } : { content: summary ? SUMMARY : answer }, null)
      + chunk({}, wanted.length ? 'tool_calls' : 'stop', { prompt_tokens: tokens, completion_tokens: 2000, total_tokens: tokens + 2000 }) + 'data: [DONE]\n\n');
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const host = await createHost({ profile, sessions: join(profile, 'sessions'), permissionMode: 'authorized-task', port: 0, python,
    credentialHelper: join(here, '../credential_store.py'), documentHelper: join(here, '../../../scripts/workspace_document_reader.py'),
    resolveWorkspaceRoute: async () => ({ route_id: `turn-${turn}`, provider: 'deepsteam-custom', model: `dsexec_turn_${turn}`,
      base_url: `http://127.0.0.1:${server.address().port}/v1`, vision_verified: false, context_window: limits.declared, max_output_tokens: 4096,
      resolved_model: { provider: 'fixture', model: 'fixture', selection_source: 'default' },
      runWithCredentials: callback => requestCredential.run({ apiKey: 'fixture-no-secret' }, callback) }),
    resolveWorkspaceMetadata: async () => null });
  const { workspace } = await host.workspaces.register({ path: folder, name: 'Fixture' });
  return { requests, limits, folder, async ask(text) {
    turn += 1;
    const { task } = await host.tasks.create({ owner: 'fixture', source: 'chat', surface: 'chat', task_key: `turn-${turn}`,
      workspace_id: workspace.id, conversation_id: 'fixture', text,
      interaction: { surface: 'chat', context_ref: `turn-${turn}`, tools: [], output_dir: join(folder, 'outputs'), system_prompt: 'Teach.', images: [] } });
    for (const end = Date.now() + 30000; Date.now() < end;) {
      const { task: state, events } = await host.tasks.get(task.id, 'fixture');
      if (['completed', 'failed', 'cancelled'].includes(state.status)) return { state, events, sent: requests.filter(item => item.turn === turn) };
      await new Promise(resolve => setTimeout(resolve, 30));
    }
    throw new Error('fixture_wait_timeout');
  }, async close() { await host.ctx.fiber.dispose(); await new Promise(resolve => server.close(resolve)); } };
}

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
