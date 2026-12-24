/** A conversation that reads the files of a folder, through the real tools and the local reader. Only the model is scripted. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHost } from '../host.mjs';
import { requestCredential } from '../credentials.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const python = process.env.DEEPSTEAM_HARNESS_TEST_PYTHON;
const testRoot = process.env.DEEPSTEAM_HARNESS_TEST_ROOT;
const skip = !python || !testRoot;
const textOf = message => typeof message.content === 'string' ? message.content : (message.content ?? []).map(part => part.text ?? '').join('\n');
const NOTES = 6;

/** A Host with one folder of notes and one folder beside it. The model calls the given tools in turn, then answers. */
async function conversation() {
  const root = await mkdtemp(join(testRoot, 'many-files-'));
  const profile = join(root, 'profile'), folder = join(root, 'course'), beside = join(root, 'beside');
  await Promise.all([profile, join(folder, 'notes'), join(beside, 'week 1')].map(path => mkdir(path, { recursive: true })));
  await Promise.all(Array.from({ length: NOTES }, (_, index) => writeFile(join(folder, 'notes', `section ${index + 1}.md`), `# Section ${index + 1}\n\nThe rate is half of Vmax at Km.\n`)));
  await writeFile(join(beside, 'week 1', 'slides.md'), '# Week 1\n\nEnzymes lower the activation energy.\n');
  const requests = []; let steps = [];
  const server = createServer(async (request, response) => {
    let raw = ''; for await (const chunk of request) raw += chunk;
    const input = JSON.parse(raw), tools = Boolean(input.tools?.length), step = tools ? steps.shift() : undefined;
    if (tools) requests.push(input.messages);
    const chunk = (delta, finish_reason = null) => 'data: ' + JSON.stringify({ id: 'scripted', object: 'chat.completion.chunk', created: 0, model: 'scripted', choices: [{ index: 0, delta, finish_reason }] }) + '\n\n';
    response.writeHead(200, { 'Content-Type': 'text/event-stream' });
    response.end(chunk(step ? { tool_calls: [{ index: 0, id: 'call-' + requests.length, type: 'function', function: { name: step[0], arguments: JSON.stringify(step[1]) } }] } : { content: 'Done.' })
      + chunk({}, step ? 'tool_calls' : 'stop') + 'data: [DONE]\n\n');
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const host = await createHost({ profile, sessions: join(profile, 'sessions'), permissionMode: 'authorized-task', port: 0, python,
    credentialHelper: join(here, '../credential_store.py'), documentHelper: join(here, '../../../scripts/workspace_document_reader.py'),
    resolveWorkspaceRoute: async () => ({ route_id: 'scripted', provider: 'deepsteam-custom', model: 'scripted', base_url: `http://127.0.0.1:${server.address().port}/v1`, vision_verified: false,
      resolved_model: { provider: 'synthetic', model: 'scripted', configuration_revision: 'one' },
      runWithCredentials: callback => requestCredential.run({ apiKey: 'synthetic-no-key' }, callback) }) });
  const { workspace } = await host.workspaces.register({ path: folder, name: 'Course' });
  const { session } = await host.workspaces.createSession({ workspace_id: workspace.id });
  /** One message of the learner. Returns the requests of its turn and what the tools answered. */
  async function say(text, ...script) {
    steps = [...script]; const from = requests.length, before = (await host.workspaces.events(session.id)).next_seq;
    await host.workspaces.turn(session.id, { text });
    const deadline = Date.now() + 90000;
    while (true) {
      const state = await host.workspaces.events(session.id, { after_seq: before });
      if (state.session.status === 'idle' && state.events.some(event => event.type === 'turn/end')) break;
      if (Date.now() > deadline) throw new Error('conversation_timeout');
      await new Promise(resolve => setTimeout(resolve, 30));
    }
    const sent = requests.slice(from), answers = sent.at(-1).filter(message => message.role === 'tool').slice(-script.length).map(textOf);
    return { sent, answers };
  }
  return { say, host, folder, beside, async close() { await host.ctx.fiber.dispose(); await new Promise(resolve => server.close(resolve)); } };
}
const instructionsIn = messages => messages.map(textOf).filter(text => text.includes('Task starting directory:'));

test('files read one by one leave the instructions of the turn in the conversation once', { skip, timeout: 180000 }, async () => {
  const chat = await conversation();
  try {
    const names = Array.from({ length: NOTES }, (_, index) => `notes/section ${index + 1}.md`);
    const { sent, answers } = await chat.say('Read every note.', ['catalog_workspace', { path: 'notes' }],
      ...names.flatMap(path => [['read_document', { path }], ['save_task_progress', { source_path: path, source_summary: 'Km.' }]]));
    const listed = JSON.parse(answers[0]);
    assert.deepEqual(listed.sources.map(source => source.path), names); assert.equal(listed.catalog_complete, true);
    assert.match(answers[1], /Section 1/); assert.match(answers.at(-1), /"saved":true/);
    assert.equal(instructionsIn(sent.at(-1)).length, 1);
    // Six notes of 50 characters. The list of files used to be added again, whole, after each of them.
    const grown = sent.at(-1).map(textOf).join('').length - sent[1].map(textOf).join('').length;
    assert.ok(grown < NOTES * 1500, `${grown} characters for ${NOTES} notes`);
    const next = await chat.say('What have you read?', ['read_task_progress', {}]);
    const now = instructionsIn(next.sent.at(-1));
    assert.equal(now.length, 2, 'the next turn begins with the present state'); assert.match(now[1], /"complete_count":6/);
    assert.equal(JSON.parse(next.answers[0]).coverage.complete_count, NOTES);
  } finally { await chat.close(); }
});

test('files of a folder outside the opened one are listed by paths that can be read', { skip, timeout: 180000 }, async () => {
  const chat = await conversation();
  try {
    await chat.host.workspaces.setAccess({ default_access: 'full' });
    const slides = join(chat.beside, 'week 1', 'slides.md').replaceAll('\\', '/');
    const { answers } = await chat.say('Read that folder.', ['catalog_workspace', { path: chat.beside }], ['read_document', { path: slides }], ['read_task_progress', { folder: chat.beside }]);
    const [listed, read, after] = answers.map(answer => JSON.parse(answer));
    assert.deepEqual(listed.sources.map(source => source.path), [slides]);
    assert.equal(read.path, slides); assert.match(read.units[0].text, /activation energy/);
    assert.deepEqual([after.sources.length, after.sources[0].path, after.sources[0].complete], [1, slides, true]);
  } finally { await chat.close(); }
});

test('a folder is listed as it is now, not as it was the first time', { skip, timeout: 180000 }, async () => {
  const chat = await conversation(), list = ['catalog_workspace', { path: '.' }];
  try {
    const first = await chat.say('What is in this folder?', list, ['read_document', { path: 'notes/section 1.md' }]);
    assert.equal(JSON.parse(first.answers[0]).total_discovered, NOTES);
    await writeFile(join(chat.folder, 'lecture 3.md'), '# Lecture 3\n\nAdded later.\n');
    for (const name of ['section 1.md', 'section 2.md']) await rm(join(chat.folder, 'notes', name));
    const { answers } = await chat.say('I have put lecture 3 there. What is in it now?', list);
    const now = JSON.parse(answers[0]), left = now.sources.filter(source => !source.no_longer_in_folder).map(source => source.path);
    assert.deepEqual(left, ['lecture 3.md', ...[3, 4, 5, 6].map(number => `notes/section ${number}.md`)]);
    assert.deepEqual([now.total_discovered, now.coverage.source_count, now.next_unread[0]], [NOTES - 1, NOTES - 1, 'lecture 3.md']);
    assert.deepEqual(now.sources.filter(source => source.no_longer_in_folder).map(source => source.path), ['notes/section 1.md']);
  } finally { await chat.close(); }
});
