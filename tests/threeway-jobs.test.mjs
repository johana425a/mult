/** Real Harness inbox and local job registry. All model replies and producers
 * are synthetic. No account, desktop, shell or network is needed. */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks, syncBuiltinESMExports} from 'node:module';
import {dirname, join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {mkdtemp, mkdir, realpath, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {setTimeout as delay} from 'node:timers/promises';
import net from 'node:net';
import cp from 'node:child_process';

const root = dirname(import.meta.dirname);
const runtime = pathToFileURL(join(root, 'runtime', 'harness') + '/').href;
const source = process.env.DEEPSTEAM_TEST_RUNTIME === '1' ? runtime :
  pathToFileURL(join(root, 'integration', 'harness') + '/').href;
const forbidden = () => { throw Error('Not allowed in the offline job fixture'); };
for (const key of ['spawn','spawnSync','exec','execSync','execFile','execFileSync','fork']) cp[key] = forbidden;
net.Server.prototype.listen = net.Socket.prototype.connect = forbidden;
syncBuiltinESMExports();
registerHooks({
  resolve(id, context, next) {
    if (id.includes('@trycua') || id.includes('cua-driver-native')) forbidden();
    if (context.parentURL?.startsWith(source) && !/^(?:\.|node:|file:)/.test(id))
      return next(id, {...context, parentURL:context.parentURL.replace(source, runtime)});
    return next(id, context);
  },
  load(url, context, next) {
    const loaded = next(url, context);
    if (![source+'host.mjs', source+'workspaces.mjs'].includes(url)) return loaded;
    // Omit server and account plugins. Discover optional extensions in an
    // empty directory. Leave the job, agent and admission code untouched.
    const code = loaded.source.toString()
      .replace(/^  await ctx\.plugin\((WebServer|AccountPlatform|AccountLlm),.*$/gm, '')
      .replace('installExtensionTools(ctx,{profile:', "installExtensionTools(ctx,{extensionsRoot:join(options.profile,'empty'),profile:");
    return {...loaded, source:code};
  },
});

async function until(check) {
  for (let i=0; i<400; i++) {
    const result = await check();
    if (result) return result;
    await delay(20);
  }
  throw Error('Timed out waiting for the synthetic job or task');
}

async function fixture(t, onRequest) {
  const parent = await realpath(tmpdir());
  const dir = await mkdtemp(join(parent, 'deepsteam-jobs-inbox-'));
  const profile = join(dir,'profile'), folder = join(dir,'workspace');
  const previous = {DSH_HOME:process.env.DSH_HOME, HOME:process.env.HOME, USERPROFILE:process.env.USERPROFILE};
  process.env.DSH_HOME = profile;
  process.env.HOME = process.env.USERPROFILE = dir;
  let host;
  t.after(async () => {
    try { await host?.ctx.fiber.dispose(); }
    finally {
      for (const [key, value] of Object.entries(previous)) {
        if (value === undefined) delete process.env[key]; else process.env[key] = value;
      }
      const actual = await realpath(dir);
      assert.equal(dirname(actual), parent);
      assert.equal(actual, dir);
      await rm(actual, {recursive:true, force:true, maxRetries:4});
    }
  });
  await mkdir(profile);
  await mkdir(folder);
  const requests = [];
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    assert.match(String(url), /\/messages$/);
    assert.equal(new Headers(init.headers).get('x-api-key'), 'offline-only');
    requests.push(JSON.stringify(JSON.parse(init.body).messages));
    const agent = host.ctx.agents.list().find(item => item.status === 'running');
    const block = await onRequest({ctx:host.ctx, agent, requests, signal:init.signal})
      ?? {type:'text',text:'Finished.'};
    const events = [
      {type:'message_start',message:{usage:{input_tokens:10}}},
      {type:'content_block_start',index:0,content_block:block},
      {type:'content_block_stop',index:0},
      {type:'message_delta',delta:{stop_reason:block.type === 'tool_use' ? 'tool_use' : 'end_turn'},usage:{output_tokens:3}},
      {type:'message_stop'},
    ];
    return new Response(events.map(e=>'event: '+e.type+'\ndata: '+JSON.stringify(e)+'\n\n').join(''),
      {headers:{'content-type':'text/event-stream'}});
  });
  const {createHost} = await import(source+'host.mjs');
  const {requestCredential} = await import(source+'credentials.mjs');
  const runWithCredentials = fn => requestCredential.run({apiKey:'offline-only'},fn);
  host = await createHost({profile,sessions:join(profile,'sessions'),python:'offline-only',
    async resolveWorkspaceRoute() {
      return {provider:'deepseek-official',model:'deepseek-flash',route_id:'dsroute_test',
        resolved_model:{model:'deepseek-flash'},runWithCredentials};
    },
  });
  const {workspace} = await host.workspaces.register({path:folder});
  async function submit(label,access='workspace',conversation='one-conversation') {
    const {task} = await host.tasks.create({owner:'fixture',workspace_id:workspace.id,source:'chat',
      conversation_id:conversation,task_key:label,text:label,workspace_access:access,
      surface:'chat',interaction:{surface:'chat',tools:[],output_dir:folder,context_ref:label}});
    return until(async () => {
      const poll = await host.tasks.get(task.id, task.owner);
      if (['running','queued'].includes(poll.task.status)) return;
      assert.equal(poll.task.status, 'completed', JSON.stringify(poll.task.error));
      return poll;
    });
  }
  return {host, requests, submit, runWithCredentials, dir};
}

function producer(ctx, agent, label, onCancel = () => {}) {
  const done = Promise.withResolvers();
  const id = ctx.jobs.start({kind:'pwsh',label,owner:agent.id,run() {
    return {done:done.promise, cancel() { onCancel(); done.resolve({status:'killed'}); }};
  }});
  return {id, finish:() => done.resolve({status:'completed',detail:'exit code: 0'})};
}

test('a job that finished between two questions is reported with the next one of its conversation', async t => {
  let job;
  const f = await fixture(t, ({ctx,agent,requests}) => {
    if (requests.length !== 1) return;
    job = producer(ctx, agent, 'OLD_JOB_MARKER');
    agent.ctx.on('agent/status', ({status}) => { if (status === 'idle') job.finish(); });
  });
  const first = await f.submit('FIRST_REQUEST');
  assert.equal(first.jobs[0].status, 'completed');
  assert.equal(first.jobs[0].job_id, job.id);
  assert.equal(f.requests.length, 1);
  const second = await f.submit('SECOND_REQUEST');
  assert.equal(second.task.session_id, first.task.session_id);
  assert.deepEqual(second.jobs, []);
  assert.equal(f.requests.length, 2);
  assert.match(f.requests[1], /SECOND_REQUEST/);
  assert.match(f.requests[1], /OLD_JOB_MARKER/);
  assert.ok(f.requests[1].includes(job.id));
  const other = await f.submit('OTHER_REQUEST','workspace','another-conversation');
  assert.notEqual(other.task.session_id, first.task.session_id);
  assert.doesNotMatch(f.requests[2], /OLD_JOB_MARKER/);
  assert.equal(f.host.workspaces.jobs({session_id:first.task.session_id}).jobs[0].job_id, job.id);
});

test('a completion during the admitted run still reaches the next model step once', async t => {
  let job;
  const f = await fixture(t, async ({ctx,agent,requests}) => {
    if (requests.length !== 1) return;
    job = producer(ctx, agent, 'CURRENT_JOB_MARKER');
    job.finish();
    await until(() => agent.inbox.nextStep.some(message => message.source?.kind === 'tool-jobs'));
  });
  const first = await f.submit('CURRENT_REQUEST');
  assert.equal(first.jobs[0].status, 'completed');
  assert.equal(f.requests.length, 2);
  assert.match(f.requests[1], /CURRENT_JOB_MARKER/);
  assert.ok(f.requests[1].includes(job.id));
});

test('a fresh schedule wake cannot reuse an earlier full grant after access was reduced', async t => {
  const f = await fixture(t, async ({requests}) => {
    if (requests.length===2) {
      // Raising the saved default while the wake is active cannot elevate it.
      await f.host.workspaces.setAccess({default_access:'full'});
      return {type:'tool_use',id:'only-read',name:'read',input:{file_path:outside}};
    }
  });
  const outside=join(f.dir,'sibling.txt');
  await writeFile(outside,'SYNTHETIC_SIBLING_ONLY');
  const ws=f.host.workspaces;
  await ws.setAccess({default_access:'full'});
  const original=await f.submit('FULL_REQUEST','full');
  assert.equal(original.task.workspace_access,'full');
  const agent=f.host.ctx.agents.get(original.task.session_id);
  await ws.setAccess({default_access:'workspace'});
  const {createUserMessage}=await import(runtime+'node_modules/@deepseek-ai/dsh-llm/lib/index.js');
  f.runWithCredentials(()=>agent.followup(createUserMessage({
    content:[{type:'text',text:'FRESH_WAKE'}],source:{kind:'schedule'},
  })));
  await agent.whenIdle();
  assert.equal(f.requests.length,3);
  assert.equal(f.requests[2].includes('SYNTHETIC_SIBLING_ONLY'),false);
  assert.match(f.requests[2],/outside the opened workspace|Workspace access is active/);
});

test('Stop targets the active scheduler wake without granting model access or touching older jobs', async t => {
  const kills = [];
  let current, waiting = false;
  const f = await fixture(t, async ({ctx,agent,requests,signal}) => {
    const start = label => producer(ctx, agent, label, () => kills.push(label));
    const tool = (name,input={}) => ({type:'tool_use',id:'fixture_'+requests.length,name,input});
    switch (requests.length) {
      case 1: start('original'); break;
      case 2: start('earlier'); break;
      case 3: current = start('current'); return tool('job_list');
      case 4: return tool('job_output',{job_id:current.id});
      case 5: return tool('job_kill',{job_id:current.id});
      case 6:
        waiting = true;
        signal.throwIfAborted();
        await new Promise((_, reject) => signal.addEventListener('abort', () => reject(signal.reason), {once:true}));
        break;
    }
  });
  const original = await f.submit('INITIAL_REQUEST');
  const id = original.task.session_id;
  const agent = f.host.ctx.agents.get(id);
  const ws = f.host.workspaces;
  const {createUserMessage} = await import(runtime+'node_modules/@deepseek-ai/dsh-llm/lib/index.js');
  const wake = text => f.runWithCredentials(() => agent.followup(createUserMessage({
    content:[{type:'text',text}],source:{kind:'user'},
  })));
  try {
    wake('FIRST_WAKE');
    await agent.whenIdle();
    const earlier = ws.jobs({session_id:id}).jobs.find(job => job.job_id !== original.jobs[0].job_id);
    assert.match(earlier.run_id, /^wake-/);
    assert.equal(earlier.task_id, null);
    wake('SECOND_WAKE');
    await until(() => waiting);
    const {run_id} = (await ws.events(id)).session;
    assert.match(run_id, /^wake-/);
    assert.notEqual(run_id, earlier.run_id);
    const active = ws.jobs({session_id:id,run_id});
    assert.equal(active.active_count, 1);
    assert.equal(active.jobs[0].task_id, null);
    assert.equal(active.jobs[0].job_id, current.id);
    assert.match(f.requests[3], /no background jobs/);
    assert.match(f.requests[4], /unavailable to this agent/);
    assert.equal(f.requests[5].match(/unavailable to this agent/g)?.length, 2);
    assert.ok((await ws.cancel(id, {run_id:earlier.run_id})).stale);
    assert.ok((await ws.cancel(id, {task_id:original.task.id})).stale);
    assert.deepEqual(kills, []);
    assert.ok((await ws.cancel(id, {run_id})).cancelled);
    await agent.whenIdle();
    assert.deepEqual(kills, ['current']);
    assert.equal(ws.jobs({session_id:id}).active_count, 2);
    assert.ok((await ws.cancel(id, {run_id})).stale);
    wake('THIRD_WAKE');
    await agent.whenIdle();
    assert.match(f.requests.at(-1), /THIRD_WAKE/);
    assert.deepEqual(kills, ['current']);
  } finally {
    await ws.cancel(id, {});
  }
});
