/** Long conversations on a scripted local model. The official session, token
 * meter and agent loop are real; there is no cloud inference. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdtemp, mkdir } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHost } from '../host.mjs';
import { contextBudget, denseTokens, digestMessages, keepFinishedAnswer, quoteMessages, writtenSummary } from '../compaction.mjs';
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
async function conversation({ window, declared = window, failSummaries = false } = {}) {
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
    const request = { turn, model: input.model, summary, tokens, text: input.messages.map(words).join('\n') };
    requests.push(request);
    if (tokens + (input.max_tokens ?? input.max_completion_tokens) > limits.window || (summary && failSummaries)) {
      request.refused = true;
      res.writeHead(400, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: { message: summary && failSummaries ? 'refused'
        : `This model's maximum context length is ${limits.window} tokens.` } }));
      return;
    }
    const chunk = (delta, finish, usage) => 'data: ' + JSON.stringify({ id: 'fixture', object: 'chat.completion.chunk',
      created: 0, model: input.model, choices: [{ index: 0, delta, finish_reason: finish }], ...(usage ? { usage } : {}) }) + '\n\n';
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    res.end(chunk({ content: summary ? SUMMARY : ANSWER }, null)
      + chunk({}, 'stop', { prompt_tokens: tokens, completion_tokens: 2000, total_tokens: tokens + 2000 }) + 'data: [DONE]\n\n');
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
  return { requests, limits, async ask(text) {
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
  const f = await conversation({ window: 32768 });
  try {
    for (let i = 1; i <= 14; i += 1) {
      const { state, sent } = await f.ask(i === 1 ? FACT : `Question ${i}: go on.`);
      assert.equal(state.status, 'completed', `turn ${i}: ${JSON.stringify(state.error)}`);
      const answered = sent.at(-1);
      assert.ok(answered.text.includes(FACT), `turn ${i} lost the first requirement`);
      if (i > 1) assert.ok(answered.text.includes(`Question ${i}: go on.`));
      // The summary is written by the model of the turn that needs it.
      assert.ok(sent.every(item => item.model === `dsexec_turn_${i}` && !item.refused));
    }
    assert.ok(f.requests.some(item => item.summary), 'the conversation was compacted');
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
