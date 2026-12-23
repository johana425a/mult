/** One finished chat and one folder outside the app in an older DeepSteam's Harness, made by that
 * version's own Host (CI only).
 *
 *     <old>/runtime/node/node.exe upgrade_seed_chat.mjs <old install root> <old state root> <folder outside> <out.json>
 *
 * The Host files a chat under the name of its working folder. When the data moved to a new version,
 * that name stayed behind and the new version's Host did not start (issue 67). The model is a
 * stand-in on this computer: no inference, no key. */
import { createServer } from 'node:http';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const [root, state, outside, output] = process.argv.slice(2);
const harness = join(root, 'runtime', 'harness'), profile = join(state, 'runtime', 'harness-state', 'profile');
const old = name => import(pathToFileURL(join(harness, name)).href);
const { createHost } = await old('host.mjs'), { requestCredential } = await old('credentials.mjs');
const question = 'CI: what is a lipid raft?', answer = 'CI: a small, ordered membrane domain.';

const model = createServer(async (request, response) => {
  for await (const _ of request); // the whole question first
  const event = (delta, finish_reason) => 'data: ' + JSON.stringify({ id: 'ci', object: 'chat.completion.chunk', created: 0,
    model: 'ci', choices: [{ index: 0, delta, finish_reason }], usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 } }) + '\n\n';
  response.writeHead(200, { 'Content-Type': 'text/event-stream' });
  response.end(event({ content: answer }, null) + event({}, 'stop') + 'data: [DONE]\n\n');
});
await new Promise(resolve => model.listen(0, '127.0.0.1', resolve));

// The app keeps the chats of its default workspace in such a folder of its own data.
const folder = join(state, 'data', 'deeptutor', 'outputs', '.deeptutor', 'chat', 'ci-learner', 'workspaces', 'ws_ci');
await mkdir(folder, { recursive: true }); await mkdir(profile, { recursive: true });
const host = await createHost({ profile, sessions: join(profile, 'sessions'), port: 0, permissionMode: 'authorized-task',
  python: join(root, 'runtime', 'python', 'python.exe'), credentialHelper: join(harness, 'credential_store.py'),
  documentHelper: join(root, 'scripts', 'workspace_document_reader.py'),
  resolveWorkspaceRoute: async () => ({ route_id: 'ci', provider: 'deepsteam-custom', model: 'ci',
    base_url: `http://127.0.0.1:${model.address().port}/v1`, vision_verified: false, context_window: 32000, max_output_tokens: 2000,
    resolved_model: { provider: 'ci', model: 'ci', selection_source: 'default' },
    runWithCredentials: callback => requestCredential.run({ apiKey: 'ci-no-key' }, callback) }),
  resolveWorkspaceMetadata: async () => null });
const { workspace: external } = await host.workspaces.register({ path: outside, name: 'CI folder outside' });
const { workspace } = await host.workspaces.register({ path: folder, name: 'CI learner' });
const { session } = await host.workspaces.createSession({ workspace_id: workspace.id });
await host.workspaces.turn(session.id, { text: question });
let events = [];
for (const end = Date.now() + 60000; !events.some(event => event.type === 'turn/end');) {
  if (Date.now() > end) throw new Error('the older Host did not finish the chat: ' + JSON.stringify(events).slice(-600));
  await new Promise(resolve => setTimeout(resolve, 100));
  ({ events } = await host.workspaces.events(session.id));
}
if (!JSON.stringify(events).includes(answer)) throw new Error('the older Host did not keep the answer: ' + JSON.stringify(events).slice(-600));
await host.ctx.fiber.dispose(); model.close();
await writeFile(output, JSON.stringify({ session: session.id, workspace: workspace.id, folder, external: external.path, question, answer }));
process.exit(0);
