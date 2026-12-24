/** The Host reaches a provider itself (ADR 0100): the way out, the time limits and a whole turn.
 *
 * tests/test_host_models.py compares every request and answer with the backend's.
 */
import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { getDefaultResultOrder } from 'node:dns';
import { connect, createServer as createTcpServer, getDefaultAutoSelectFamily, getDefaultAutoSelectFamilyAttemptTimeout, Socket } from 'node:net';
import { mkdtemp, mkdir, readdir, readFile, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ModelConnections } from '../model_connections.mjs';
import { ProviderError } from '../model_failures.mjs';
import { RequestLimits, refusedSetting } from '../model_limits.mjs';
import { postJson } from '../model_network.mjs';
import { longestAnswer } from '../workspaces.mjs';

const harness = dirname(dirname(fileURLToPath(import.meta.url)));
const KEY = 'sk-provider-secret-key', GUARD = 'guard-of-this-execution-0123456789';
const rules = { body: {}, extras: [], output: { field: 'max_tokens', room: 0 }, temperature: true };
const plan = (base_url, network) => ({ version: 1, base_url, keys: [KEY], headers: {}, longest_answer: null, fallback: null, network,
  shape: { protocol: 'chat', model: 'some-model', usage_option: true, short_tool_ids: false, cache_marks: false,
    steps: { plain: rules, tools: rules, question: rules } } });
const QUESTION = { messages: [{ role: 'user', content: 'Hello' }] };
const piece = (delta, finish_reason = null) => `data: ${JSON.stringify({ choices: [{ index: 0, delta, finish_reason }] })}\n\n`;

async function serve(t, handler) {
  const server = createServer(async (req, res) => {
    let raw = ''; for await (const part of req) raw += part;
    handler(raw && req.headers['content-type']?.includes('json') ? JSON.parse(raw) : raw, res, req);
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => { server.closeAllConnections(); server.close(); });
  return Object.assign(server, { url: `http://127.0.0.1:${server.address().port}` });
}
const stream = (res, ...parts) => { res.writeHead(200, { 'Content-Type': 'text/event-stream' }); for (const part of parts) res.write(part); };

test('a silent model is waited for before its first word, and given up in the middle of one', async t => {
  let slow = true;
  const provider = await serve(t, (_, res) => {
    if (slow) { stream(res); setTimeout(() => res.end(piece({ content: 'late' }) + piece({}, 'stop')), 300); }
    else stream(res, piece({ content: 'half' }));
  });
  const connections = new ModelConnections({ limits: { first: 2000, idle: 150 }, retry: { delays: [] } });
  let text = '';
  await connections.ask(plan(provider.url), QUESTION, { onContent: part => { text += part; } });
  assert.equal(text, 'late');
  slow = false;
  await assert.rejects(connections.ask(plan(provider.url), QUESTION), error => error.code === 'model_connection_interrupted'
    && error.details.partial_output && error.details.again === 'soon');
});

test('while a limited question waits for its next attempt, everybody can see until when', async t => {
  let times = 0;
  const provider = await serve(t, (_, res) => {
    if (times += 1, times > 1) { stream(res, piece({ content: 'whole' }), piece({}, 'stop')); return res.end(); }
    res.writeHead(429, { 'Content-Type': 'application/json', 'Retry-After': '1' }); res.end('{"error":{"message":"Rate limit reached"}}');
  });
  const connections = new ModelConnections(), started = Date.now();
  const answer = connections.ask(plan(provider.url), { ...QUESTION, model: 'dsexec_1' });
  while (!connections.waiting('dsexec_1') && Date.now() - started < 5000) await new Promise(resolve => setTimeout(resolve, 10));
  const { code, until } = connections.waiting('dsexec_1');
  assert.equal(code, 'model_rate_or_quota_limit');
  assert.ok(until - started >= 1000 && until - Date.now() <= 1000);
  assert.equal(connections.waiting('dsexec_2'), undefined);
  assert.equal((await answer).finish, 'stop');
  assert.ok(Date.now() >= until);
  assert.equal(connections.waiting('dsexec_1'), undefined);
});

test('a stream that closes without a word about the end is an answer that broke off', async t => {
  let parts;
  const provider = await serve(t, (_, res) => { stream(res, ...parts); res.end(); });
  const connections = new ModelConnections({ retry: { delays: [] } });
  const ask = () => connections.ask(plan(provider.url), QUESTION);
  const brokeOff = error => error.code === 'model_connection_interrupted' && error.details.partial_output;
  for (const end of [piece({}, 'stop'), 'data: [DONE]\n\n', piece({}, 'stop') + 'data: [DONE]']) {
    parts = [piece({ content: 'whole' }), end];
    assert.equal((await ask()).finish, 'stop');
  }
  parts = [piece({ content: 'half' })];
  for (let time = 0; time < 3; time += 1) await assert.rejects(ask(), brokeOff);
});

test('a service that never marks the end of an answer can still be used', async t => {
  const provider = await serve(t, (_, res) => { stream(res, piece({ content: 'whole' })); res.end(); });
  const connections = new ModelConnections({ retry: { delays: [] } });
  await assert.rejects(connections.ask(plan(provider.url), QUESTION), { code: 'model_connection_interrupted' });
  for (let time = 0; time < 2; time += 1) assert.equal((await connections.ask(plan(provider.url), QUESTION)).finish, 'stop');
});

test('a stream is read as services really send it', async t => {
  let answer;
  const provider = await serve(t, (_, res) => { res.writeHead(200, { 'Content-Type': answer.type ?? 'text/event-stream' }); for (const part of [answer.text].flat()) res.write(part); res.end(); });
  const connections = new ModelConnections({ retry: { delays: [] } });
  const ask = async () => { let text = ''; await connections.ask(plan(provider.url), QUESTION, { onContent: part => { text += part; } }); return text; };
  const tight = [piece({ content: 'one ' }), piece({ content: 'two' }), piece({}, 'stop'), 'data: [DONE]\n\n'].join('').replaceAll('\n\n', '\n');
  const whole = JSON.stringify({ choices: [{ index: 0, message: { role: 'assistant', content: 'one two' }, finish_reason: 'stop' }] }, null, 1);
  // Without an empty line between two events, also cut anywhere; one whole answer under the name of a stream.
  for (answer of [{ text: tight }, { text: tight.trimEnd() }, { text: tight.match(/[^]{1,7}/g) }, { text: whole }, { text: whole, type: 'text/plain' }])
    assert.equal(await ask(), 'one two', String(answer.text).slice(0, 40));
  // A refusal under the status 200, as JSON, as an event, as plain words, and beside the last piece.
  const broke = { base_resp: { status_code: 1008, status_msg: 'insufficient balance' }, choices: null };
  const midway = { choices: [{ index: 0, delta: {}, finish_reason: 'error', error: { code: 502, message: 'Provider returned error' } }] };
  for (const [sent, code] of [[{ text: JSON.stringify(broke), type: 'application/json' }, 'model_rate_or_quota_limit'], [{ text: `data: ${JSON.stringify(broke)}\n\n` }, 'model_rate_or_quota_limit'],
    [{ text: 'invalid api key: authentication required', type: 'text/plain' }, 'model_authentication_required'], [{ text: `data: ${JSON.stringify(midway)}\n\n` }, 'model_connection_interrupted']]) {
    answer = sent;
    await assert.rejects(ask(), { code }, String(answer.text));
  }
});

test('a service that does not stream a model gives the whole answer', async t => {
  const call = { name: 'look', arguments: '{"at": 1}' };
  const answers = {
    chat: { choices: [{ index: 0, finish_reason: 'tool_calls', message: { role: 'assistant', content: 'whole', reasoning_content: 'hm', tool_calls: [{ id: 'call_1', type: 'function', function: call }] } }], usage: { prompt_tokens: 3, completion_tokens: 2 } },
    responses: { object: 'response', status: 'completed', error: null, usage: { input_tokens: 3, output_tokens: 2 }, output: [{ type: 'reasoning', id: 'rs_1', summary: [{ type: 'summary_text', text: 'hm' }] },
      { type: 'message', id: 'msg_1', content: [{ type: 'output_text', text: 'whole' }] }, { type: 'function_call', id: 'fc_1', call_id: 'call_1', ...call }] } };
  for (const protocol of ['chat', 'responses']) {
    const asked = [];
    const provider = await serve(t, (body, res) => {
      asked.push([body.stream, 'stream_options' in body]);
      res.writeHead(body.stream ? 400 : 200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(body.stream ? { error: { message: 'Your organization must be verified to stream this model.', param: 'stream', code: 'unsupported_value' } } : answers[protocol]));
    });
    const connections = new ModelConnections({ retry: { delays: [] } }), shape = { ...plan(provider.url).shape, protocol };
    for (let time = 0; time < 2; time += 1) {
      const seen = { text: '', thought: '' };
      const answer = await connections.ask({ ...plan(provider.url), shape }, QUESTION, { onContent: part => { seen.text += part; }, onReasoning: part => { seen.thought += part; } });
      assert.deepEqual([seen, answer.calls.map(({ name, arguments: given }) => ({ name, arguments: given })), answer.usage.total_tokens], [{ text: 'whole', thought: 'hm' }, [call], 5], protocol);
    }
    assert.deepEqual(asked, [[true, protocol === 'chat'], [false, false], [false, false]]);
  }
});

test('the agent gets the words it knows for the end of an answer', async t => {
  let word;
  const provider = await serve(t, (_, res) => { stream(res, piece({ content: 'text' }), piece({}, word)); res.end(); });
  const connections = new ModelConnections({ retry: { delays: [] } });
  const seen = {};
  for (word of ['stop', 'STOP', 'end_turn', 'eos_token', 'MAX_TOKENS', 'length', 'tool_use', 'something_new'])
    seen[word] = (await connections.ask(plan(provider.url), QUESTION)).finish;
  assert.deepEqual(seen, { stop: 'stop', STOP: 'stop', end_turn: 'stop', eos_token: 'stop', MAX_TOKENS: 'length', length: 'length',
    tool_use: 'tool_calls', something_new: 'something_new' });
  // Words of the services for an answer that their safety check stopped.
  for (word of ['content_filter', 'refusal', 'sensitive'])
    await assert.rejects(connections.ask(plan(provider.url), QUESTION), { code: 'model_declined' }, word);
});

test('a character that nobody sees does not make a service refuse the conversation', async t => {
  let sent;
  const provider = await serve(t, (body, res) => { sent = body; stream(res, piece({ content: 'ok' }), piece({}, 'stop')); res.end(); });
  await new ModelConnections().ask(plan(provider.url), { ...QUESTION, messages: [{ role: 'user', content: 'mito\0chondria \\u0000' }] });
  assert.equal(sent.messages[0].content, 'mitochondria \\u0000');
});

test('a refusal that comes inside a stream is answered with another request, too', async t => {
  const asked = [];
  const provider = await serve(t, (body, res) => {
    asked.push(body.tool_choice);
    stream(res, ...(typeof body.tool_choice === 'object'
      ? [`data: ${JSON.stringify({ error: { code: 400, message: 'This model does not support this tool_choice' } })}\n\n`]
      : [piece({ content: 'ok' }), piece({}, 'stop')]));
    res.end();
  });
  const tool = { type: 'function', function: { name: 'look', parameters: { type: 'object', properties: {} } } };
  await new ModelConnections({ retry: { delays: [] } }).ask(plan(provider.url), { ...QUESTION, tools: [tool],
    tool_choice: { type: 'function', function: { name: 'look' } } });
  assert.deepEqual(asked, [{ type: 'function', function: { name: 'look' } }, 'required']);
});

test('a model without sight answers about everything but the picture of the question itself', async t => {
  const asked = [], picture = name => ({ type: 'image_url', image_url: { url: `data:image/png;base64,${name}` } });
  let refusal = 'The model does not support image input', sees = false;
  const provider = await serve(t, (body, res) => {
    const text = JSON.stringify(body.messages);
    asked.push([...text.matchAll(/base64,(\w+)/g)].map(match => match[1]).join(' '));
    if (asked.at(-1) && !sees) { res.writeHead(400).end(JSON.stringify({ error: { message: refusal } })); return; }
    assert.equal(text.includes('A picture was here'), !sees);
    stream(res, piece({ content: 'ok' }), piece({}, 'stop')); res.end();
  });
  const user = (...content) => ({ role: 'user', content }), words = text => ({ type: 'text', text });
  const earlier = [user(words('What is this?'), picture('earlier')), { role: 'assistant', content: 'A cell.' }];
  const connections = new ModelConnections({ retry: { delays: [] } });
  const ask = (...messages) => { asked.length = 0; return connections.ask(plan(provider.url), { messages }); };

  await ask(...earlier, user(words('And the membrane?')));
  assert.deepEqual(asked, ['earlier', '']);
  // It is remembered, also for a picture that a tool opened.
  const call = { id: 'c', type: 'function', function: { name: 'read_image', arguments: '{}' } };
  await ask(user(words('Look at the file')), { role: 'assistant', content: null, tool_calls: [call] },
    { role: 'tool', tool_call_id: 'c', content: '(see attached image)' }, user(words('Attached image(s) from tool result:'), picture('tool')));
  assert.deepEqual(asked, ['']);
  await assert.rejects(ask(...earlier, user(words('And this?'), picture('own'))), { code: 'model_vision_unsupported' });
  assert.deepEqual(asked, ['own']);
  // The learner may put another model behind the same name.
  sees = true;
  await ask(user(words('And this?'), picture('own')));
  await ask(...earlier, user(words('And the membrane?')));
  assert.deepEqual(asked, ['earlier']);

  // A service that knows text as its only form says so in other words; other refusals change nothing.
  sees = false;
  for (const [words_, requests] of [['messages[0].content: invalid type: sequence, expected a string', ['earlier', '']], ['Invalid image format', ['earlier']]]) {
    refusal = words_;
    asked.length = 0;
    const answer = new ModelConnections({ retry: { delays: [] } }).ask(plan(provider.url), { messages: [...earlier, user(words('And the membrane?'))] });
    await (requests.length > 1 ? answer : assert.rejects(answer, { code: 'model_request_rejected' }));
    assert.deepEqual(asked, requests);
  }
});

test('stopping an answer ends the request to the provider', async t => {
  const closed = Promise.withResolvers(), begun = Promise.withResolvers();
  const provider = await serve(t, (_, res) => { res.on('close', closed.resolve); stream(res, piece({ content: 'half' })); });
  const controller = new AbortController();
  const answer = new ModelConnections().ask(plan(provider.url), QUESTION, { signal: controller.signal, onContent: begun.resolve });
  await begun.promise; controller.abort();
  await assert.rejects(answer, { name: 'AbortError' });
  await closed.promise;
});

test('each connection takes its own proxy, and a dead one is named as a connection failure', async t => {
  const provider = await serve(t, (_, res) => { stream(res, piece({ content: 'ok' }), piece({}, 'stop')); res.end(); });
  const proxied = [];
  const proxy = await serve(t, (body, res, req) => {
    proxied.push(req.url);
    fetch(req.url, { method: 'POST', body: JSON.stringify(body) }).then(async answer => { stream(res, await answer.text()); res.end(); });
  });
  proxy.on('connect', (req, socket) => {
    proxied.push(req.url);
    const [host, port] = req.url.split(':'), target = connect(Number(port), host, () => { socket.write('HTTP/1.1 200 OK\r\n\r\n'); target.pipe(socket).pipe(target); });
    target.on('error', () => socket.destroy()); socket.on('error', () => target.destroy());
  });
  const connections = new ModelConnections({ retry: { delays: [] } });
  await connections.ask(plan(provider.url), QUESTION);
  assert.deepEqual(proxied, []);
  await connections.ask(plan(provider.url, { proxy: proxy.url, verify: true, ca_file: null }), QUESTION);
  assert.equal(proxied.length, 1);
  await assert.rejects(connections.ask(plan(provider.url, { proxy: 'http://127.0.0.1:9', verify: true, ca_file: null }), QUESTION),
    { code: 'model_unreachable' });
  await assert.rejects(postJson('http://127.0.0.1:9/v1', { body: {} }), { name: 'ProviderError', network: true });
});

test('a website and a key that cannot be sent are named, and nothing is asked twice', async t => {
  let asked = 0;
  const website = await serve(t, (_, res) => { asked += 1; res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); res.end('<!doctype html><html></html>'); });
  const connections = new ModelConnections({ retry: { delays: [1, 1] } });
  await assert.rejects(connections.ask(plan(website.url), QUESTION), { code: 'model_address_wrong' });
  assert.equal(asked, 1);
  // A letter that no header can hold: it was taken for a broken connection, and the page asked to try again.
  await assert.rejects(connections.ask({ ...plan(website.url), keys: ['密钥'] }, QUESTION), { code: 'model_authentication_required' });
  assert.equal(asked, 1);
});

test('a busy service is asked once with each key', async t => {
  const asked = [];
  const busy = await serve(t, (_, res, req) => { asked.push(req.headers.authorization); res.writeHead(429); res.end('{"error":{"message":"Rate limit reached for requests"}}'); });
  const connections = new ModelConnections({ retry: { delays: [] } });
  for (const keys of [['a'], ['b', 'c']]) {
    asked.length = 0;
    await assert.rejects(connections.ask({ ...plan(busy.url), keys }, QUESTION), { code: 'model_rate_or_quota_limit' });
    assert.deepEqual(asked, keys.map(key => `Bearer ${key}`));
  }
});

test('a service that is far away has time to answer the first packet', () => {
  // Node's own 250 ms for each address let every question fail on a slow network. No test here can slow one down:
  // the trial with a lost first packet is in docs/adr-0100-the-host-calls-the-model.md.
  assert.ok(!getDefaultAutoSelectFamily() || getDefaultAutoSelectFamilyAttemptTimeout() >= 2000);
  assert.equal(getDefaultResultOrder(), 'ipv4first');
});

test('a question goes through a SOCKS5 proxy, which is given the name of the service', async t => {
  const provider = await serve(t, (body, res) => {
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    res.end(piece({ content: 'Hi' }) + piece({}, 'stop') + 'data: [DONE]\n\n');
  }), port = Number(new URL(provider.url).port), named = [];
  const proxy = createTcpServer(socket => {
    socket.on('error', () => {});
    socket.once('data', () => {
      socket.write(Buffer.from([5, 0]));
      socket.once('data', request => {
        named.push(request.subarray(5, 5 + request[4]).toString());
        const way = connect(port, '127.0.0.1', () => { socket.write(Buffer.from([5, 0, 0, 1, 0, 0, 0, 0, 0, 0])); socket.pipe(way).pipe(socket); });
        way.on('error', () => socket.destroy());
      });
    });
  });
  await new Promise(resolve => proxy.listen(0, '127.0.0.1', resolve));
  t.after(() => proxy.close());
  let said = '';
  const network = { proxy: `socks5://127.0.0.1:${proxy.address().port}`, verify: true, ca_file: null };
  await new ModelConnections({ readCalls: async () => [] }).ask(plan('http://models.test/v1', network), QUESTION, { onContent: text => { said += text; } });
  assert.equal(said, 'Hi');
  assert.deepEqual(named, ['models.test']);
});

test('a quiet connection is soon asked whether it is still there, also the one to a proxy', async t => {
  const signs = t.mock.method(Socket.prototype, 'setKeepAlive');
  const provider = await serve(t, (_, res) => { stream(res, piece({ content: 'ok' }), piece({}, 'stop')); res.end(); });
  const connections = new ModelConnections({ retry: { delays: [] } });
  for (const network of [undefined, { proxy: provider.url, verify: true, ca_file: null }]) {
    signs.mock.resetCalls();
    await connections.ask(plan(provider.url, network), QUESTION);
    assert.deepEqual(signs.mock.calls.map(call => call.arguments), [[true, 15_000]]);
  }
});

test('only the execution that owns a plan can use it', () => {
  const connections = new ModelConnections();
  connections.open('dsexec_1', GUARD, plan('http://127.0.0.1:1'));
  assert.ok(connections.authorized('dsexec_1', GUARD));
  for (const [id, guard] of [['dsexec_1', 'wrong'], ['dsexec_1', ''], ['dsexec_1', undefined], ['dsexec_2', GUARD], [undefined, undefined]])
    assert.equal(connections.authorized(id, guard), null);
  assert.throws(() => connections.open('dsexec_3', GUARD, { version: 2 }), { code: 'MODEL_CONNECTION_INVALID' });
});

const python = process.env.DEEPSTEAM_HARNESS_TEST_PYTHON;
async function filesBelow(folder) {
  const entries = await readdir(folder, { recursive: true, withFileTypes: true });
  return Promise.all(entries.filter(entry => entry.isFile()).map(async entry => [entry.name, await readFile(join(entry.parentPath, entry.name), 'latin1')]));
}

test('a whole turn: the program itself asks the provider, runs the tool and keeps no key', { skip: !python }, async t => {
  const asked = [], read = [], usage = [];
  let recordDown = true;
  const provider = await serve(t, (body, res, req) => {
    asked.push({ key: req.headers.authorization, path: req.url, body });
    if (asked.length === 1) stream(res, piece({ reasoning_content: 'I look first.' }), piece({ tool_calls: [{ index: 0, id: 'call_1', type: 'function',
      function: { name: 'read', arguments: JSON.stringify({ file_path: join(folder, 'note.txt') }) } }] }), piece({}, 'tool_calls'));
    else stream(res, piece({ content: 'The note says ' }), piece({ content: 'membrane.' }), piece({}, 'stop'),
      `data: ${JSON.stringify({ choices: [], usage: { prompt_tokens: 100, completion_tokens: 7, total_tokens: 107 } })}\n\n`);
    res.end();
  });
  const portal = await serve(t, (body, res, req) => {
    const answers = { 'workspace-provider': () => ({ provider: 'deepsteam-custom', model: 'dsexec_turn', route_id: 'dsexec_turn', api_key: GUARD,
      base_url: 'http://127.0.0.1:9/never', context_window: 100_000, max_output_tokens: 4096, connection: plan(provider.url + '/v1'),
      resolved_model: { provider: 'custom', model: 'some-model', selection_source: 'default' } }),
    'workspace-metadata': () => ({ workspace: null }),
    'model-read-calls': () => { read.push(body); return { text: '', calls: body.calls }; } };
    if (req.url.endsWith('/model-calls')) {
      if (recordDown) { recordDown = false; res.writeHead(503); res.end('{}'); return; }
      usage.push(...body.calls);
    }
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify(answers[req.url.split('/').at(-1)]?.() ?? {}));
  });
  // The program protects its own folder, so the learner's folder lies elsewhere.
  const root = await mkdtemp(join(await realpath(tmpdir()), 'connections-')), folder = join(root, 'folder'), profile = join(root, 'profile');
  await mkdir(folder); await writeFile(join(folder, 'note.txt'), 'membrane'); await mkdir(join(root, 'private')); await writeFile(join(root, 'private/token'), 'T'.repeat(48));
  const free = createServer(); await new Promise(resolve => free.listen(0, '127.0.0.1', resolve));
  const { port } = free.address(); await new Promise(resolve => free.close(resolve));
  const child = spawn(process.execPath, [join(harness, 'sidecar.mjs')], { stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env,
    DEEPSTEAM_HARNESS_PROFILE: profile, DEEPSTEAM_HARNESS_TOKEN_FILE: join(root, 'private/token'), DEEPSTEAM_HARNESS_PYTHON: python,
    DEEPSTEAM_HARNESS_PORT: String(port), DEEPSTEAM_PORTAL_ORIGIN: portal.url } });
  const ended = new Promise(resolve => child.once('exit', resolve));
  let log = ''; for (const output of [child.stdout, child.stderr]) output.on('data', data => { log += data; });
  t.after(async () => { child.kill(); await ended; await rm(root, { recursive: true, force: true }); });
  const host = async (path, body) => {
    const response = await fetch(`http://127.0.0.1:${port}${path}`, { method: body ? 'POST' : 'GET', body: body && JSON.stringify(body),
      headers: { Authorization: 'Bearer ' + 'T'.repeat(48) } });
    const value = await response.json(); assert.ok(response.ok, JSON.stringify(value)); return value;
  };
  for (const end = Date.now() + 60_000; !log.includes('ready on loopback'); await new Promise(resolve => setTimeout(resolve, 50)))
    assert.ok(Date.now() < end && child.exitCode === null, log);
  const { workspace } = await host('/workspaces', { path: folder });
  let { task } = await host('/execution-tasks', { owner: 'fixture', source: 'chat', surface: 'chat', task_key: 'one', workspace_id: workspace.id,
    conversation_id: 'fixture', text: 'What does note.txt say?', interaction: { surface: 'chat', context_ref: 'one', tools: [],
      output_dir: join(folder, 'outputs'), system_prompt: 'Teach.', images: [] } });
  let events;
  for (const end = Date.now() + 60_000; !['completed', 'failed', 'cancelled'].includes(task.status); await new Promise(resolve => setTimeout(resolve, 50))) {
    assert.ok(Date.now() < end, log); ({ task, events } = await host(`/execution-tasks/${task.id}?owner=fixture`));
  }
  assert.equal(task.status, 'completed', JSON.stringify(task) + log);
  assert.equal(events.filter(event => event.type === 'assistant/message').at(-1).text, 'The note says membrane.');
  assert.deepEqual(asked.map(({ key, path }) => [key, path]), Array(2).fill([`Bearer ${KEY}`, '/v1/chat/completions']));
  assert.equal(asked[0].body.model, 'some-model');
  assert.ok(asked[1].body.messages.some(message => message.role === 'tool' && JSON.stringify(message.content).includes('membrane')));
  assert.equal(read[0].calls[0].name, 'read');
  // One record for each call, under the id that the turn uses, also after the record was out of reach (ADR 0101).
  for (const end = Date.now() + 20_000; usage.length < 2; await new Promise(resolve => setTimeout(resolve, 50))) assert.ok(Date.now() < end, log);
  const answers = events.filter(event => event.type === 'assistant/message');
  assert.deepEqual(usage.map(call => call.call_id), answers.map(event => event.stream_id));
  assert.ok(answers.at(-1).usage_recorded);
  assert.deepEqual(usage.map(call => [call.model, call.provider, call.execution_id, call.owner, call.session_id, call.source, call.status]),
    Array(2).fill(['some-model', 'custom', 'dsexec_turn', 'fixture', 'fixture', 'deepsteam-chat', 'completed']));
  assert.deepEqual([usage[0].estimated, usage[0].prompt_tokens > 0, usage[1].estimated, usage[1].prompt_tokens, usage[1].completion_tokens], [true, true, false, 100, 7]);
  assert.ok(!JSON.stringify(usage).includes('membrane'), 'no text in the record');
  const refused = await fetch(`http://127.0.0.1:${port}/model/v1/chat/completions`, { method: 'POST',
    headers: { Authorization: 'Bearer wrong' }, body: JSON.stringify({ model: 'dsexec_turn', ...QUESTION }) });
  assert.equal(refused.status, 409);
  // A request that the backend has built goes the same way out, and only the program itself may send one.
  const relay = (authorization, envelope) => fetch(`http://127.0.0.1:${port}/model/v1/relay`, { method: 'POST', body: '{"messages":[]}',
    headers: { Authorization: `Bearer ${authorization}`, 'x-deepsteam-envelope': Buffer.from(JSON.stringify(envelope)).toString('base64') } });
  const envelope = { url: provider.url + '/v1/relayed', method: 'POST', headers: [['Authorization', `Bearer ${KEY}`]], network: { proxy: null, verify: true } };
  const strange = await relay('wrong', envelope);
  assert.deepEqual([strange.status, strange.headers.get('x-deepsteam-relay'), asked.length], [401, null, 2]);
  const relayed = await relay('T'.repeat(48), envelope); await relayed.text();
  assert.equal(relayed.headers.get('x-deepsteam-relay'), 'answered');
  assert.deepEqual([asked[2].path, asked[2].key], ['/v1/relayed', `Bearer ${KEY}`]);
  assert.equal((await relay('T'.repeat(48), { ...envelope, url: 'file:///etc/passwd' })).status, 422);
  for (const [name, content] of [...await filesBelow(profile), ['log', log]])
    for (const secret of [KEY, GUARD]) assert.ok(!content.includes(secret), `${name} holds a key`);
});
after(() => setTimeout(() => process.exit(), 200).unref());

const lengths = JSON.parse(await readFile(new URL('../../../tests/fixtures/answer_lengths.json', import.meta.url), 'utf8')).cases;
test('a service that refuses the length of the answer is asked for a shorter one, and for nothing else', () => {
  for (const { from, status, asked, then, text } of lengths)
    assert.deepEqual(refusedSetting(new ProviderError(JSON.stringify({ error: { message: text } }), { status }), { messages: [], stream: true, max_tokens: asked }), then, from);
});

test('a question that costs more than the account holds is asked again for less, and the next one for the whole length', async () => {
  const limits = new RequestLimits(), sent = [];
  const affordable = 9000, refused = asked => new ProviderError(`This request requires more credits, or fewer max_tokens. You requested up to ${asked} tokens, but can only afford ${affordable}`, { status: 402 });
  const create = async request => { sent.push(request.max_tokens); if (request.max_tokens > affordable) throw refused(request.max_tokens); return 'answer'; };
  assert.equal(await limits.send('route', { model: 'm', messages: [], max_tokens: 32768 }, [], create), 'answer');
  assert.equal(await limits.send('route', { model: 'm', messages: [], max_tokens: 32768 }, [], create), 'answer');
  assert.deepEqual(sent, [32768, 9000, 32768, 9000]);
});

test('a length that was only our guess can become shorter once more', async () => {
  const limits = new RequestLimits(), sent = [];
  const words = ['Invalid value for max_tokens.', 'max_tokens must be less than or equal to 4096'];
  const create = async request => { sent.push(request.max_tokens); if (words.length) throw new ProviderError(words.shift(), { status: 400 }); return 'answer'; };
  for (let count = 0; count < 2; count += 1) await limits.send('route', { model: 'm', messages: [], max_tokens: 32768 }, [], create);
  assert.deepEqual(sent, [32768, 8192, 4096, 4096]);
});

test('an answer gets a quarter of an unknown window, and what is known about the model', () => {
  for (const [route, tokens] of [[{}, 16384], [{ context_window: 65536 }, 16384], [{ context_window: 16384 }, 8192], [{ context_window: 1_000_000 }, 32768],
    [{ context_window: 128000, max_output_tokens: 4096 }, 4096], [{ context_window: 1_000_000, max_output_tokens: 384000 }, 384000],
    [{ context_window: 128000, maxTokens: 1024 }, 1024]]) assert.equal(longestAnswer(route), tokens, JSON.stringify(route));
});

test('a text that leaves less room than asked gets a shorter answer, in the words of vLLM and of Claude', () => {
  for (const [text, room] of [["This model's maximum context length is 32768 tokens and your request has 500 input tokens (131072 > 32768 - 500).", 32268],
    ['input length and `max_tokens` exceed context limit: 190000 + 131072 > 200000, decrease input length or `max_tokens` and try again', 10000]])
    assert.deepEqual(refusedSetting(new ProviderError(JSON.stringify({ error: { message: text } }), { status: 400 }), { messages: [], max_tokens: 131072 }), ['room', room]);
});
