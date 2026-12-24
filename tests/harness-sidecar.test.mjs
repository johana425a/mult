/** Offline integration tests. The official adapters receive only scripted responses. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import { mkdtemp, mkdir, realpath, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { createExecutionTasks } from '../integration/harness/execution_tasks.mjs';
import { harnessReasoning, reasoningDeclaration } from '../integration/harness/execution_errors.mjs';
import { openStateJournal } from '../integration/harness/state_files.mjs';

// Windows distributions install the pinned dependencies in runtime/harness.
// Exercise the edited source without modifying the installed dependency tree.
const root = dirname(import.meta.dirname);
const source = new URL('../integration/harness/', import.meta.url).href;
const runtime = new URL('../runtime/harness/', import.meta.url).href;
registerHooks({
  resolve(id, context, next) {
    if (context.parentURL?.startsWith(source) && !id.startsWith('.') && !id.startsWith('node:')) {
      return next(id, { ...context, parentURL: context.parentURL.replace(source, runtime) });
    }
    return next(id, context);
  },
});
const { openAiResponse, convertRequest, checkedDeepSeekStream } = await import('../integration/harness/protocol.mjs');

async function temp(t, dispose) {
  const parent = await realpath(tmpdir());
  const folder = await mkdtemp(join(parent, 'deepsteam-harness-test-'));
  t.after(async () => {
    await dispose?.();
    const actual = await realpath(folder);
    assert.equal(dirname(actual), parent);
    assert.equal(actual, folder);
    await rm(actual, { recursive: true, force: true });
  });
  return folder;
}

async function until(check) {
  for (let i = 0; i < 300; i++) {
    const value = await check();
    if (value) return value;
    await delay(20);
  }
  throw new Error('Fixture timed out');
}

async function wire(chunks, streaming, options = {}) {
  const res = { data:'', writeHead(status) { this.status = status; },
    write(value) { this.data += value; }, end(value = '') { this.write(value); } };
  const ctx = {llm: {async *stream() { yield* chunks; }}};
  await openAiResponse(ctx, { publicModel:'route', ...options }, res, streaming);
  return res;
}
const tc = { type:'tool-call', id:'call1', name:'reader_goto', arguments:'{"locator":42}' };
const start = { type:'tool-call-delta', index:2, id:tc.id, name:tc.name, argumentsDelta:'' };
const end = { type:'block-end', index:2, block:tc };
const finish = { type:'finish', reason:{kind:'tool-calls'} };
const frames = res => res.data.split('\n\n').filter(line => line.startsWith('data: {')).map(line => JSON.parse(line.slice(6)));

test('stream and non-stream preserve complete arguments from the final tool block', async () => {
  const usage = {type:'usage', usage:{inputTokens:4, cacheReadTokens:3, outputTokens:2}};
  for (const prefix of ['', '{"locator":', tc.arguments]) {
    const chunks = [start, {...start, name:undefined, argumentsDelta:prefix}, end, usage, finish];
    const body = JSON.parse((await wire(chunks, false)).data);
    assert.equal(body.choices[0].message.tool_calls[0].function.arguments, tc.arguments);
    assert.equal(body.usage.total_tokens, 9);
    for (const options of [{}, {toolChoice:'required'}, {parallelToolCalls:false}]) {
      const reply = frames(await wire(chunks, true, options));
      const deltas = reply.flatMap(item => item.choices[0].delta.tool_calls ?? []);
      assert.deepEqual(deltas.map(item => item.id).filter(Boolean), [tc.id]);
      assert.equal(deltas.map(item => item.function.arguments).join(''), tc.arguments);
      assert.equal(reply.at(-1).choices[0].finish_reason, 'tool_calls');
    }
  }
});

test('truncated or inconsistent tool streams never end as a successful call', async () => {
  for (const chunks of [[start, finish], [start, end], [start, end, {type:'finish', reason:{kind:'max-tokens'}}],
    [start, {...start, argumentsDelta:'{"wrong":'}, end, finish]]) {
    assert.equal((await wire(chunks, false)).status, 502);
    assert.ok(frames(await wire(chunks, true)).at(-1).error);
  }
});

test('provider history preserves tool arguments, separate reasoning, and matching ids', async () => {
  const result = await convertRequest({ provider:'deepseek-official', model:'deepseek-flash',
    messages:[{role:'assistant', content:null, reasoning_content:'fixture', tool_calls:[
      {id:'c', function:{name:'read', arguments:{file_path:'a'}}}]}, {role:'tool',tool_call_id:'c',content:'ok'}] }, {});
  assert.equal(result.messages[0].content[0].type, 'reasoning');
  assert.equal(result.messages[0].content[1].arguments, '{"file_path":"a"}');
  assert.equal(result.messages[1].toolCallId, 'c');
});

test('upstream #6108 removes empty assistant blocks only on the wire and keeps empty tool replies', async () => {
  const messages = [
    {role:'user',content:'request'}, {role:'assistant',content:''},
    {role:'assistant',content:[{type:'text',text:''}], tool_calls:[{id:'a',function:{name:'lookup',arguments:'{}'}}]},
    {role:'tool',tool_call_id:'a',content:''}, {role:'assistant',content:' '},
  ];
  const before = structuredClone(messages);
  const converted = await convertRequest({messages}, {});
  assert.deepEqual(converted.messages.map(message => message.role), ['user','assistant','tool','assistant']);
  assert.deepEqual(converted.messages[1].content.map(block => block.type), ['tool-call']);
  assert.equal(converted.messages[2].toolCallId, 'a');
  assert.equal(converted.messages[3].content[0].text, ' ');
  assert.deepEqual(messages, before);
});

test('upstream #9397 gives invalid arguments a safe error without hiding a token cutoff', async () => {
  const bad = {...end, block:{...tc,arguments:'["private-tool-input"]'}};
  const failed = {type:'finish',reason:{kind:'error', failure:{code:'MALFORMED_RESPONSE'}}};
  const chunks = await Array.fromAsync(checkedDeepSeekStream([start,bad,failed]));
  assert.equal(chunks.at(-1).reason.failure.code, 'INVALID_TOOL_ARGUMENTS');
  assert.doesNotMatch(JSON.stringify(chunks.at(-1)), /private-tool-input/);
  for (const kind of ['max-tokens','aborted']) {
    const interrupted = await Array.fromAsync(checkedDeepSeekStream([start,bad,{type:'finish',reason:{kind}}]));
    assert.equal(interrupted.at(-1).reason.kind,kind);
  }
  assert.deepEqual(await Array.fromAsync(checkedDeepSeekStream([start,end,finish])),[start,end,finish]);
});

test('native DeepSeek effort labels differ from the pi-ai adapter', () => {
  const effort = (provider, reasoning_effort) => harnessReasoning({provider, resolved_model:{reasoning_effort}});
  for (const provider of ['deepseek-official', 'deepseek-account']) {
    assert.equal(effort(provider, 'max'), 'max');
    assert.equal(effort(provider, 'none'), 'off');
  }
  assert.equal(effort('deepsteam-custom', 'max'), 'xhigh');
  assert.equal(effort('deepsteam-custom', 'none'), undefined);
  assert.deepEqual(reasoningDeclaration({resolved_model:{reasoning_effort:'none'}}), {reasoningEfforts:false});
});

const request = {owner:'fixture', workspace_id:'work', text:'Test', source:'chat', task_key:'one',
  conversation_id:'chat-1', surface:'chat', interaction:{surface:'chat', tools:[], context_ref:'first'}};
async function fixture(t, overrides = {}) {
  let tasks;
  const profile = await temp(t, () => tasks?.close());
  const events = [];
  let turns = 0, cancels = 0, status = 'idle';
  const finishTurn = (outcome = 'completed') => {
    events.push({seq:events.length,type:'turn/end',run_id:String(turns),outcome});
    status = 'idle';
  };
  const workspaces = {
    async createSession() {return {session:{id:'session'}};},
    async events() {return {session:{status}, events:[...events], next_seq:events.length-1};},
    async turn() {status = 'running'; return {run_id:String(++turns)};},
    async cancel() {cancels++; finishTurn('aborted');},
    ...overrides.workspaces,
  };
  tasks = await createExecutionTasks({profile,workspaces,interactions:overrides.interactions,pollMs:5});
  const wait = (id, state) => until(async () => {
    const task = (await tasks.list('fixture')).tasks.find(item => item.id === id);
    return task?.status === state && task;
  });
  const admit = async input => {
    const {task} = await tasks.create(input);
    return wait(task.id, 'running');
  };
  return {tasks, wait, admit, events, finishTurn, cancels:() => cancels};
}

test('stop, duplicate stop and continuation cannot cancel a newer turn', async t => {
  const f = await fixture(t);
  const first = await f.admit(request);
  await Promise.all([f.tasks.cancel(first.id,'fixture'), f.tasks.cancel(first.id,'fixture')]);
  const second = await f.admit({...request,task_key:'two'});
  await f.tasks.cancel(first.id,'fixture');
  await assert.rejects(f.tasks.create({...request, task_key:'other', conversation_id:'other', continuation_task_id:first.id}),
    {code:'execution_conversation_busy'});
  assert.equal(f.cancels(),1);
  f.finishTurn();
  await f.wait(second.id,'completed');
});

test('a poll racing completion cannot drop the final event or return another run’s result', async t => {
  const entered = Promise.withResolvers(), release = Promise.withResolvers();
  const f = await fixture(t, {interactions:{ async state() {
    entered.resolve(); await release.promise; return {pending_questions:[{id:'later-turn'}]};
  } }});
  const first = await f.admit(request);
  const poll = f.tasks.get(first.id,'fixture');
  await entered.promise;
  f.events.push({seq:0,run_id:'foreign',type:'assistant/message',text:'wrong'});
  f.events.push({seq:1,run_id:'1',type:'assistant/message',text:'correct'});
  f.finishTurn();
  const settled = await f.wait(first.id,'completed');
  release.resolve();
  const raced = await poll;
  assert.equal(raced.task.status,'running');
  assert.equal(raced.capabilities,null);
  assert.equal(settled.result,'correct');
  const last = await f.tasks.get(first.id,'fixture');
  assert.deepEqual(last.events.map(e => e.seq),[1,2]);
});

test('a failed run cannot resume over a new message or silently change user controls', async t => {
  const f = await fixture(t);
  const first = await f.admit(request);
  await assert.rejects(f.tasks.rebind(first.id, 'fixture', {...request.interaction, disabled_tools:['web_search']}),
    {code:'execution_tool_catalog_changed'});
  f.finishTurn('max-tokens');
  const failed = await f.wait(first.id,'failed');
  assert.equal(failed.error.code,'MODEL_OUTPUT_LIMIT');
  const next = await f.admit({...request,task_key:'two'});
  await assert.rejects(f.tasks.resume(first.id,'fixture',request.interaction), {code:'execution_conversation_busy'});
  f.finishTurn();
  await f.wait(next.id, 'completed');
});

const checkpoint = ['## Primary Request and Intent', '- fixture data'].map(text => ({type:'text',text}));
const checkpointText = checkpoint.map(block => block.text).join('\n');
test('partial and complete checkpoint echoes stay private without swallowing ordinary replies', async () => {
  const { visibleAssistantText } = await import('../integration/harness/workspaces.mjs');
  for (const raw of [checkpointText, checkpointText.replace('\n',''), '<compacted-summary>\n'+checkpointText+'\n</compacted-summary>']) {
    for (let i = 1; i <= raw.length; i++) assert.equal(visibleAssistantText(raw.slice(0,i),checkpoint),'');
    assert.equal(visibleAssistantText(' '+raw+'\r\n\nanswer',checkpoint),'answer');
  }
  assert.equal(visibleAssistantText('## Primary example',checkpoint),'## Primary example');
  assert.equal(visibleAssistantText(checkpointText,undefined),checkpointText);
});

function scriptedSse(content, stop_reason = 'end_turn') {
  const events = [{type:'message_start',message:{usage:{input_tokens:17}}}, ...content.flatMap((block,index) => [
    {type:'content_block_start',index,content_block:block}, {type:'content_block_stop',index}]),
    {type:'message_delta',delta:{stop_reason},usage:{output_tokens:5}}, {type:'message_stop'}];
  return new Response(events.map(event => 'event: ' + event.type + '\ndata: ' + JSON.stringify(event) + '\n\n').join(''),
    {headers:{'content-type':'text/event-stream'}});
}

test('official agent loop uses a single frozen direct route, current tools, context and usage', async t => {
  let host;
  const dir = await temp(t, () => host?.ctx.fiber.dispose());
  const profile = join(dir,'profile'), folder = join(dir,'workspace');
  await mkdir(profile); await mkdir(folder);
  const originalHome = process.env.DSH_HOME;
  process.env.DSH_HOME = profile;
  t.after(() => { if (originalHome === undefined) delete process.env.DSH_HOME; else process.env.DSH_HOME = originalHome; });
  const requests = [], selections = [];
  const signoutStarted = Promise.withResolvers();
  let probes = 0;
  t.mock.method(globalThis,'fetch', async (url, options) => {
    if (String(url).endsWith('/files')) return new Response('fixture: inline only',{status:503});
    assert.match(String(url), /\/messages$/);
    if (requests.length >= 3) {
      assert.equal(options.headers['x-dsh-auth-token'], 'fixture-account');
      assert.equal(options.headers['x-api-key'], undefined);
    } else {
      assert.equal(options.headers['x-api-key'], 'fixture-key');
      assert.equal(options.headers['x-dsh-auth-token'], undefined);
    }
    const body = JSON.parse(options.body);
    if (JSON.stringify(body.messages).includes('synthetic-compaction')) {
      return scriptedSse([{type:'text',text:checkpointText}]);
    }
    requests.push(body);
    if (requests.length === 8) {
      signoutStarted.resolve();
      return new Promise((_resolve,reject) => options.signal.addEventListener('abort', () => reject(options.signal.reason), {once:true}));
    }
    if (requests.length === 1) return scriptedSse([{type:'tool_use',id:'scripted',name:'surface_tools',input:{}}], 'tool_use');
    if (requests.length === 3) return scriptedSse([{type:'text',text:checkpointText+'\n\nfixture-answer'}]);
    if (requests.length === 5) return scriptedSse([{type:'tool_use',id:'question-call',name:'ask_user_question',
      input:{questions:[{id:'q1',question:'Fixture?'}]}}], 'tool_use');
    if (requests.length === 6) return scriptedSse([{type:'tool_use',id:'stale',name:'ask_user_question',
      input:{questions:[{id:'q2',question:'This must be blocked'}]}}], 'tool_use');
    return scriptedSse([{type:'text',text:'fixture-answer'}]);
  });
  const { createHost } = await import('../integration/harness/host.mjs');
  const { requestCredential } = await import('../integration/harness/credentials.mjs');
  host = await createHost({
    profile, sessions:join(profile,'sessions'), port:0, python:join(root,'runtime','python','python.exe'),
    credentialHelper:join(root,'integration','harness','credential_store.py'),
    async resolveWorkspaceSearchStatus() { probes++; return {eligible:false}; },
    async resolveWorkspaceRoute(selection) {
      selections.push(selection);
      return {provider:selections.length >= 3 ? 'deepseek-account' : 'deepseek-official',model:'deepseek-flash',route_id:'dsroute_fixture',vision_supported:true,
        resolved_model:{model:'deepseek-flash',configuration_revision:'fixed',reasoning_effort:selection.reasoning_effort},
        llm_selection:selection,runWithCredentials:fn => requestCredential.run({apiKey:'fixture-key'},fn)};
    },
  });
  t.mock.method(host.ctx.deepseekAccount, 'resolveToken', async () => 'fixture-account');
  const {workspace} = await host.workspaces.register({path:folder});
  const run = async (key, effort, disabled_tools, images = []) => {
    const {task} = await host.tasks.create({...request, task_key:key, workspace_id:workspace.id,
      llm_selection:{model_id:'dsroute_fixture',profile_id:'fixture',reasoning_effort:effort},
      interaction:{...request.interaction, runtime_context:'[read-only fixture]', output_dir:folder, disabled_tools, images}});
    const result = await until(async () => {
      const value = await host.tasks.get(task.id,'fixture');
      return ['completed','failed','cancelled'].includes(value.task.status) && value;
    });
    assert.equal(result.task.status,'completed',JSON.stringify(result.task.error));
    assert.equal(result.task.result,'fixture-answer');
    assert.equal(result.events.find(e => e.type === 'user/message').text,'Test');
    assert.equal(result.events.find(e => e.type === 'assistant/message').usage.inputTokens,17);
    return result.task.session_id;
  };
  const first = await run('first','max',['web_search']);
  assert.equal(requests.length,2);
  assert.equal(selections.length,1);
  assert.equal(requests[0].output_config.effort,'max');
  assert.equal(requests[0].model,'deepseek-flash');
  // The code runs beside its output, not in the directory named as the current one.
  assert.match(requests[0].tools.find(tool => tool.name === 'exec').description,/starts in the output folder of this turn, not in the current working directory/);
  assert.ok(!requests[0].tools.some(tool => tool.name === 'web_search'));
  assert.match(JSON.stringify(requests[0].messages),/read-only fixture/);
  assert.match(JSON.stringify(requests[0].messages),/Task starting directory/);
  const originalSession = host.ctx.agents.get(first).session;
  const prior = originalSession.snapshotEvents().find(event => event.type === 'user/message').seq;
  const checkpointEvent = originalSession.append('compaction/summary', {compactionId:'fixture',summary:checkpoint,
    shadowedRange:{start:prior,end:prior},shadowedSeqs:[prior],shadowedTokenCount:100,
    provider:'deepseek-official',model:'deepseek-flash'});
  assert.equal(await run('second','none',[]),first);
  const projected = await host.workspaces.events(first, {after_seq:checkpointEvent.seq});
  assert.equal(projected.live_response.text,'fixture-answer');
  assert.equal(projected.events.find(e => e.type === 'assistant/message').compaction_echo,true);
  assert.doesNotMatch(JSON.stringify(projected), /Primary Request and Intent|fixture data/);
  assert.equal(requests[2].thinking.type,'disabled');
  assert.ok(requests[2].tools.some(tool => tool.name === 'web_search'));
  assert.equal(await run('third','low',['exec','web_search']),first);
  assert.equal(requests[3].output_config.effort,'low');
  assert.ok(!requests[3].tools.some(tool => ['exec','web_search'].includes(tool.name)));
  const {task:asking} = await host.tasks.create({...request,task_key:'fourth',workspace_id:workspace.id,
    llm_selection:{model_id:'dsroute_fixture',profile_id:'fixture',reasoning_effort:'high'},
    interaction:{...request.interaction,output_dir:folder}});
  const question = await until(async () => {
    const value = await host.tasks.get(asking.id,'fixture');
    if (['failed','completed'].includes(value.task.status)) assert.fail(JSON.stringify(value.task));
    return value.capabilities?.pending_questions?.[0];
  });
  const beforeCompaction = (await host.workspaces.events(first)).live_response.id;
  const compacted = await Array.fromAsync(host.ctx.llm.stream({provider:'deepseek-account',model:'deepseek-flash',
    messages:[{role:'user',content:[{type:'text',text:'synthetic-compaction'}]}],purpose:'compaction',sessionId:first}));
  assert.match(JSON.stringify(compacted),/Primary Request and Intent/);
  assert.equal((await host.workspaces.events(first)).live_response.id,beforeCompaction);
  await host.tasks.cancel(asking.id,'fixture');
  await assert.rejects(host.interactions.answer(first,question.id,{cancel:true}), {code:'QUESTION_STALE'});
  const image = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=';
  assert.equal(await run('after-cancel','high',['ask_user_question'],[image]),first);
  assert.equal(requests.length,7);
  assert.ok(requests[5].messages.flatMap(message => message.content).some(block => block.type === 'image'));
  assert.match(JSON.stringify(requests[6].messages), /disabled for the current interaction/);
  assert.equal(probes,0);
  const savedStates = async () => JSON.stringify([...(await openStateJournal(join(profile,'workspace-model-selections.jsonl'))).entries]);
  const saved = await savedStates();
  assert.doesNotMatch(saved,/fixture-key|fixture-account/);
  const bad = {text:'Invalid',access_level:'workspace',llm_selection:{profile_id:'fixture',model_id:'dsroute_fixture',reasoning_effort:'low'}};
  await assert.rejects(host.workspaces.turn(first, {...bad,task_context:{expected_model:{configuration_revision:'other'}}}),
    {code:'workspace_model_configuration_changed'});
  await assert.rejects(host.workspaces.turn(first, {...bad,task_context:{interaction:{surface:'unexpected'}}}),
    /Invalid interaction surface/);
  assert.equal(await savedStates(),saved);
  assert.equal(requests.length,7);
  // A gateway call has no Agent instance. The account event must still end
  // the live request without affecting an API-key call or a later login.
  const caller = new AbortController();
  const signal = host.requestSignal('account',caller.signal);
  const keySignal = host.requestSignal('apikey',caller.signal);
  const live = Array.fromAsync(host.ctx.llm.stream({provider:'deepseek-account', model:'deepseek-flash',
    messages:[{role:'user',content:[{type:'text',text:'fixture'}]}],signal}));
  await Promise.race([signoutStarted.promise,live.then(() => assert.fail('Account request did not reach scripted transport'))]);
  host.ctx.emit('deepseek-account/signed-out');
  assert.equal((await live).at(-1).reason.failure.code, 'ACCOUNT_SIGN_IN_REQUIRED');
  assert.equal(keySignal.aborted,false);
  assert.equal(host.requestSignal('account',caller.signal).aborted,false);
});

test('any model but DeepSeek searches with the service of the learner settings', async t => {
  let host;
  const dir = await temp(t, () => host?.ctx.fiber.dispose());
  const originalHome = process.env.DSH_HOME;
  process.env.DSH_HOME = dir;
  t.after(() => { if (originalHome === undefined) delete process.env.DSH_HOME; else process.env.DSH_HOME = originalHome; });
  const { createHost } = await import('../integration/harness/host.mjs');
  const { requestCredential } = await import('../integration/harness/credentials.mjs');
  const asked = [];
  let answer = async () => ({provider:'duckduckgo',sources:[{url:'https://example.org/a',title:'A',snippet:'found'}]});
  host = await createHost({
    profile:dir, sessions:join(dir,'sessions'), port:0, python:join(root,'runtime','python','python.exe'),
    credentialHelper:join(root,'integration','harness','credential_store.py'),
    async searchWeb(query) { asked.push(query); return answer(); },
  });
  const search = route => requestCredential.run({apiKey:'no-key',searchRoute:route}, () => host.ctx.web.search({query:'mitochondria'}));
  for (const route of [undefined, {eligible:false,kind:'none'}]) {
    const found = await search(route);
    assert.deepEqual(found.sources.map(source => [source.url,source.snippet]), [['https://example.org/a','found']]);
  }
  assert.deepEqual(asked, ['mitochondria','mitochondria']);
  // Nothing that was not looked up may read like an empty result.
  answer = async () => { throw Object.assign(new Error('The search service duckduckgo failed: timeout'), {code:'web_search_failed'}); };
  await assert.rejects(search(undefined), error => /duckduckgo failed: timeout/.test(error.message) && error.code === 'WEB_PROVIDER_ERROR');
  answer = async () => { throw Object.assign(new Error('Web search is switched off'), {code:'web_search_off'}); };
  await assert.rejects(search(undefined), {code:'WEB_PROVIDER_UNAVAILABLE'});
  // A DeepSeek connection keeps the official search.
  t.mock.method(globalThis,'fetch', async () => new Response('fixture',{status:401}));
  await assert.rejects(search({eligible:true,kind:'apikey',api_key:'fixture-key',model:'deepseek-flash'}));
  assert.equal(asked.length, 4);
});
