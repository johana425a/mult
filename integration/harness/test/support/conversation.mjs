/** One conversation of a teaching page on a scripted local model. The official
 * session, token meter and agent loop are real; there is no cloud inference. */
import { createServer } from 'node:http';
import { mkdtemp, mkdir } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHost } from '../../host.mjs';
import { requestCredential } from '../../credentials.mjs';

const here = dirname(dirname(fileURLToPath(import.meta.url)));
export const python = process.env.DEEPSTEAM_HARNESS_TEST_PYTHON;
const ANSWER = 'The membrane is a lipid bilayer with proteins in it. '.repeat(160);
const SUMMARY = '## Primary Request and Intent\n- The user studies membranes.\n' + ['Key Technical Concepts', 'Files and Code',
  'Errors and Fixes', 'Pending Jobs', 'Current Work', 'Next Step', 'Critical Context'].map(name => `## ${name}\n- (none)\n`).join('');
const words = message => typeof message?.content === 'string' ? message.content
  : (message?.content ?? []).map(part => part.text ?? '').join('\n');

/** Every turn gets a model name of its own, as an own-key model does. */
export async function conversation({ window, declared = window, failSummaries = false, calls = () => [], answer = ANSWER } = {}) {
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
    const request = { turn, model: input.model, summary, tokens, text: input.messages.map(words).join('\n'), tools: input.tools, messages: input.messages };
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
  return { requests, limits, folder, host, async ask(text, more = {}) {
    turn += 1;
    const { task } = await host.tasks.create({ owner: 'fixture', source: 'chat', surface: 'chat', task_key: `turn-${turn}`,
      workspace_id: workspace.id, conversation_id: 'fixture', text,
      interaction: { surface: 'chat', context_ref: `turn-${turn}`, tools: [], output_dir: join(folder, 'outputs'), system_prompt: 'Teach.', images: [], ...more } });
    for (const end = Date.now() + 30000; Date.now() < end;) {
      const { task: state, events } = await host.tasks.get(task.id, 'fixture');
      if (['completed', 'failed', 'cancelled'].includes(state.status)) return { state, events, sent: requests.filter(item => item.turn === turn) };
      await new Promise(resolve => setTimeout(resolve, 30));
    }
    throw new Error('fixture_wait_timeout');
  }, async close() { await host.ctx.fiber.dispose(); await new Promise(resolve => server.close(resolve)); } };
}
