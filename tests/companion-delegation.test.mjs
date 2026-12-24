/** Exercise the bundled Harness agent loop without a desktop, network, OS jobs or account. */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks, syncBuiltinESMExports} from 'node:module';
import {join, dirname, basename} from 'node:path';
import {pathToFileURL, fileURLToPath} from 'node:url';
import {mkdtemp, mkdir, realpath, rm} from 'node:fs/promises';
import {readFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {setTimeout as delay} from 'node:timers/promises';
import net from 'node:net';
import cp from 'node:child_process';

const root = dirname(import.meta.dirname);
const runtime = pathToFileURL(join(root,'runtime','harness')+'/').href;
const source = process.env.DEEPSTEAM_TEST_RUNTIME === '1' ? runtime :
  pathToFileURL(join(root,'integration','harness')+'/').href;
const forbidden = () => { throw Error('Offline delegation fixture forbids this operation'); };
for (const key of ['spawn','spawnSync','exec','execSync','execFile','execFileSync','fork']) cp[key] = forbidden;
net.Server.prototype.listen = net.Socket.prototype.connect = forbidden;
syncBuiltinESMExports();
registerHooks({
  resolve(id, context, next) {
    if (id.includes('@trycua') || id.includes('cua-driver-native')) forbidden();
    if (context.parentURL?.startsWith(source) && !id.startsWith('.') && !id.startsWith('node:') && !id.startsWith('file:')) {
      return next(id, {...context, parentURL:context.parentURL.replace(source, runtime)});
    }
    return next(id, context);
  },
  load(url, context, next) {
    if (!url.startsWith(source) || !url.endsWith('.mjs') || url.includes('node_modules/')) return next(url,context);
    const path = fileURLToPath(url);
    let src = readFileSync(path,'utf8');
    // Only omit network/account services and point optional extension discovery
    // at empty folders. Leave all task, delegation and policy code untouched.
    if (basename(path)==='host.mjs')
      src = src.replace(/^  await ctx\.plugin\((WebServer|AccountPlatform|AccountLlm),.*$/gm,'');
    if (basename(path)==='workspaces.mjs')
      src = src.replace('installExtensionTools(ctx,{profile:',"installExtensionTools(ctx,{extensionsRoot:join(options.profile,'extensions'),profile:");
    if (basename(path)==='capabilities.mjs')
      src = src.replaceAll("join(import.meta.dirname, '../../extensions/skills')","join(options.profile,'empty-skills')")
               .replaceAll("join(import.meta.dirname, '../../runtime/deeptutor-packages/deeptutor/skills/builtin')","join(options.profile,'empty-bundled')");
    return {format:'module',source:src,shortCircuit:true};
  }
});

let sequence = 0;
const tool = (name,input={}) => ({type:'tool_use',id:'fixture_'+(++sequence),name,input});
const text = text => ({type:'text',text});
const load = capability => tool('load_harness_tools',{capability});
const delegate = label => tool('subagent',{description:'Review synthetic task', prompt:'CHILD_ONLY_'+label});
function stream(block) {
  const events = [
    {type:'message_start',message:{usage:{input_tokens:12}}},
    {type:'content_block_start',index:0,content_block:block},
    {type:'content_block_stop',index:0},
    {type:'message_delta',delta:{stop_reason:block.type==='tool_use'?'tool_use':'end_turn'},usage:{output_tokens:4}},
    {type:'message_stop'}
  ];
  return new Response(events.map(row=>'event: '+row.type+'\ndata: '+JSON.stringify(row)+'\n\n').join(''),
    {headers:{'content-type':'text/event-stream'}});
}
async function until(check, describe) {
  for (let i=0;i<500;i++) {
    const value = await check();
    if (value) return value;
    await delay(20);
  }
  throw Error('Timed out: '+JSON.stringify(describe()));
}
function stalledResponse(signal) {
  signal.throwIfAborted();
  return new Promise((resolve,reject)=>{
    const timer = setTimeout(()=>resolve(text('TIMEOUT_FALLBACK')),8000);
    signal.addEventListener('abort',()=>{ clearTimeout(timer); reject(signal.reason); },{once:true});
  });
}
const outcomes = events => events.filter(e=>e.type==='turn/end').map(e=>e.outcome);

async function fixture(t, respond) {
  const parent = await realpath(tmpdir());
  const dir = await mkdtemp(join(parent,'deepsteam-delegation-'));
  const profile = join(dir,'profile'), folder = join(dir,'study');
  const requests = [], calls = [], selections = [], tasks = [];
  let host;
  const original = {DSH_HOME:process.env.DSH_HOME, USERPROFILE:process.env.USERPROFILE, HOME:process.env.HOME};
  process.env.DSH_HOME = profile;
  process.env.USERPROFILE = process.env.HOME = dir;
  t.after(async () => {
    try {
      if (host) {
        await Promise.allSettled(tasks.map(task => host.tasks.cancel(task.id,task.owner)));
        await host.ctx.fiber.dispose();
      }
    } finally {
      for (const [key,value] of Object.entries(original)) {
        if (value === undefined) delete process.env[key]; else process.env[key] = value;
      }
      const actual = await realpath(dir);
      assert.equal(dirname(actual),parent);
      assert.equal(actual,dir);
      await rm(actual,{recursive:true,force:true,maxRetries:4});
    }
  });
  await mkdir(profile); await mkdir(folder);
  const trace = () => requests.map(({label,role,step,tools,messages}) => ({label,role,step,
    tools:tools.filter(x=>/subagent|send_message|goal|schedule/.test(x)),last:messages.slice(-300)}));
  t.mock.method(globalThis,'fetch',async (url,init) => {
    init.signal?.throwIfAborted();
    assert.match(String(url),/\/messages$/);
    assert.equal(new Headers(init.headers).get('x-api-key'),'offline-only');
    const body = JSON.parse(init.body);
    const messages = JSON.stringify(body.messages);
    const match = [...messages.matchAll(/(ROOT)_ONLY_([A-Z]+)/g)].at(-1) ??
      messages.match(/(CHILD)_ONLY_([A-Z]+)/);
    assert.ok(match, 'Unrecognized scripted message');
    const [,role,label] = match;
    const step = requests.filter(r=>r.role===role && r.label===label).length;
    const row = {role,label,step,messages,latest:body.messages.at(-1),tools:body.tools.map(item=>item.name),
      model:body.model,signal:init.signal};
    requests.push(row);
    if (step>10) throw Error('Unexpected scripted call loop');
    return stream(await respond(row,host,requests));
  });
  const {createHost} = await import(source+'host.mjs');
  const {requestCredential} = await import(source+'credentials.mjs');
  host = await createHost({profile,sessions:join(profile,'sessions'),python:'offline-only',
    async resolveWorkspaceRoute(selection) {
      selections.push(selection);
      return {provider:'deepseek-official', model:'deepseek-flash',route_id:'dsroute_test',
        resolved_model:{model:'deepseek-flash',configuration_revision:'fixture',reasoning_effort:'none'},
        llm_selection:selection,runWithCredentials:fn=>requestCredential.run({apiKey:'offline-only'},fn)};
    },
    async invokeSurfaceTool(body) {
      calls.push(body);
      return {content:'synthetic teaching result',sources:[]};
    }
  });
  const {workspace} = await host.workspaces.register({path:folder});
  async function submit(label,interaction={},family=label) {
    const {task} = await host.tasks.create({owner:'owner_'+family,workspace_id:workspace.id,source:'chat',
      native_workspace_id:'workspace-test',conversation_id:'chat-'+family,task_key:'fixture-'+label,
      workspace_access:'workspace',text:'ROOT_ONLY_'+label,surface:'chat',
      llm_selection:{model_id:'dsroute_test',profile_id:'fixture',reasoning_effort:'none'},
      interaction:{surface:'chat',tools:[],context_ref:'ctx-'+label,output_dir:folder,...interaction}});
    tasks.push(task);
    return task;
  }
  const get = task => host.tasks.get(task.id,task.owner);
  const settled = async task => {
    const value = await until(async () => {
      const result = await get(task);
      return ['completed','failed','cancelled'].includes(result.task.status) && result;
    },trace);
    assert.equal(value.task.status,'completed',JSON.stringify({error:value.task.error,trace:trace()}));
    return value;
  };
  return {host,requests,calls,selections,trace,submit,get,settled};
}

test('a child reports to its parent on the frozen model and respects teaching permissions',async t=>{
  const f = await fixture(t,async ({role,step,messages},host,requests) => {
    if (role==='ROOT') {
      if (step===0) return load('subagents');
      if (step===1) return delegate('REPORT');
      if (messages.includes('CHILD_REPORT_OK')) return text('PARENT_CONFIRMED');
      if (step>=3) return text('MISSING_CHILD_REPORT');
      await until(()=>requests.some(row=>row.role==='CHILD' && row.step===4),()=>({waiting:'report delivery'}));
      return tool('surface_tools');
    }
    if (step===0) return tool('invoke_surface_tool',{name:'mastery_switch',arguments:{course:'not-authorized'}});
    if (step===1) return tool('invoke_surface_tool',{name:'write_note',arguments:{}});
    if (step===2) return tool('invoke_surface_tool',{name:'read_source',arguments:{key:'synthetic'}});
    if (step===3) {
      const child = host.ctx.agents.list().find(agent=>agent.session.header.parentSession);
      return tool('send_message',{agent_id:child.session.header.parentSession,message:'CHILD_REPORT_OK'});
    }
    return text('Child finished.');
  });
  const result = await f.settled(await f.submit('REPORT',{
    disabled_tools:['web_search','write_note','learning_records','computer'],
    tools:['mastery_switch','write_note','read_source'].map(name=>({name,description:'Fixture',parameters:{type:'object',properties:{}}}))
  }));
  assert.equal(result.task.result,'PARENT_CONFIRMED',JSON.stringify(f.trace()));
  const child = f.requests.filter(r=>r.role==='CHILD');
  assert.ok(child.length>=5,JSON.stringify(f.trace()));
  assert.ok(child.every(r=>r.model==='deepseek-flash' && !r.tools.includes('web_search') &&
    !r.tools.includes('learning_records') && !r.tools.some(tool=>tool.startsWith('cua_driver_native__'))));
  assert.ok(child[2].tools.includes('send_message'));
  assert.match(JSON.stringify(child[1].latest),/main tutor|not available|disabled/i);
  assert.match(JSON.stringify(child[2].latest),/not available|disabled/i);
  assert.match(JSON.stringify(child[3].latest),/synthetic teaching result/);
  assert.deepEqual(f.calls.map(({name,owner,context_ref})=>[name,owner,context_ref]),
    [['read_source','owner_REPORT','ctx-REPORT']]);
  assert.equal(f.selections.length,1);
});

test('a late child response wakes its parent without selecting another model',async t=>{
  const f = await fixture(t,async ({role,step,messages},host)=>{
    if (role==='ROOT') {
      if (step===0) return load('subagents');
      if (step===1) return delegate('LATE');
      return text(messages.includes('ASYNC_RESULT') ? 'LATE_CONFIRMED' : 'Waiting for child.');
    }
    if (step===0) {
      const child = host.ctx.agents.list().find(agent=>agent.session.header.parentSession);
      const parentId = child.session.header.parentSession;
      await until(()=>host.ctx.agents.get(parentId).status==='idle',()=>({waiting:'parent idle'}));
      await delay(70);
      return tool('send_message',{agent_id:parentId,message:'ASYNC_RESULT'});
    }
    return text('Child finished.');
  });
  const result = await f.settled(await f.submit('LATE'));
  assert.match(result.task.result,/LATE_CONFIRMED/,JSON.stringify(f.trace()));
  assert.equal(f.selections.length,1, 'One user request should keep its original model route until all children finish');
});

for (const [label,closing,changed] of [
  ['REPEAT','REPORT_DELIVERED',false],['DONE','Done.',false],['UPDATE','CORRECTION_ARRIVED',true]
]) {
  test('a late subagent settlement only restarts inference for a changed report: '+label,async t=>{
    let parentCompleted = false;
    const f = await fixture(t,async ({role,step,messages},host,requests)=>{
      if (role==='ROOT') {
        if (step===0) return load('subagents');
        if (step===1) return delegate(label);
        if (step===2) {
          // Hold the parent open until send_message has actually been executed.
          await until(()=>requests.some(r=>r.role==='CHILD' && r.step===1),()=>({waiting:'send_message'}));
          return tool('surface_tools');
        }
        if (step===3 && messages.includes('REPORT_DELIVERED')) return text('PARENT_COMPLETE');
        if (step===4 && messages.includes('CORRECTION_ARRIVED')) return text('CORRECTION_RECEIVED');
        return text('UNWANTED_RESTART');
      }
      const child = host.ctx.agents.list().find(agent=>agent.session.header.parentSession);
      const parent = host.ctx.agents.get(child.session.header.parentSession);
      if (step===0) return tool('send_message',{agent_id:parent.id,message:'REPORT_DELIVERED'});
      await until(()=>{
        const events = parent.session.snapshotEvents();
        return parent.status==='idle' && events.findLast(e=>e.type==='turn/end')?.data.reason.kind==='completed'
          && events.some(e=>e.type==='assistant/message' && e.data.message.content.some(c=>c.text==='PARENT_COMPLETE'));
      },()=>({waiting:'completed parent response'}));
      parentCompleted = true;
      return text(closing);
    });
    const result = await f.settled(await f.submit(label));
    assert.ok(parentCompleted,'Child final must follow a completed parent response');
    const rootRequests = f.requests.filter(row=>row.role==='ROOT');
    assert.equal(rootRequests.length,changed ? 5 : 4,JSON.stringify(rootRequests.at(-1).latest));
    assert.equal(result.task.result,changed ? 'PARENT_COMPLETE\nCORRECTION_RECEIVED' : 'PARENT_COMPLETE');
    assert.equal(f.selections.length,1);
  });
}

test('a late subagent settlement carrying the only report still wakes the parent',async t=>{
  const f = await fixture(t,async ({role,step,messages},host)=>{
    if (role==='ROOT') {
      if (step===0) return load('subagents');
      if (step===1) return delegate('FINAL');
      return text(messages.includes('FINAL_REPORT_ONLY')?'REPORT_RECEIVED':'Waiting.');
    }
    const parent = host.ctx.agents.list().find(agent=>!agent.session.header.parentSession);
    await until(()=>parent.status==='idle' && parent.session.snapshotEvents().some(e=>e.type==='turn/end'),
      ()=>({waiting:'idle parent'}));
    return text('FINAL_REPORT_ONLY');
  });
  const result = await f.settled(await f.submit('FINAL'));
  assert.match(result.task.result,/REPORT_RECEIVED/);
  assert.equal(f.requests.filter(r=>r.role==='ROOT').length,4);
  assert.equal(f.requests.filter(r=>r.role==='CHILD').length,1);
  assert.equal(f.selections.length,1);
});

test('stale cancellation and another owner cannot interrupt a sibling family',async t=>{
  const restarted = [];
  const f = await fixture(t,async ({role,step,label,signal,messages},host)=>{
    if (role==='ROOT' && step===0) return load('subagents');
    if (role==='ROOT' && step===1) return delegate(label);
    signal.throwIfAborted();
    if (label==='AGAIN') {
      if (role==='ROOT') return text(messages.includes('SECOND_RECEIPT')?'REDELEGATED':'Waiting.');
      if (step===0) {
        const child = host.ctx.agents.list().find(agent=>agent.session.header.parentSession && agent.status!=='idle');
        return tool('send_message',{agent_id:child.session.header.parentSession,message:'SECOND_RECEIPT'});
      }
      return text('Child done.');
    }
    // A cancelled child's automatic notice must never start another provider
    // call. Complete any unexpected call immediately so the test can diagnose
    // this regression instead of hanging while the task driver waits for idle.
    if ((role==='ROOT' && step>2) || (role==='CHILD' && step>0)) {
      restarted.push({role,step,label});
      return text('UNWANTED_RESTART');
    }
    return stalledResponse(signal);
  });
  const a = await f.submit('ONE'), b = await f.submit('TWO');
  const pending = label=>f.requests.filter(r=>r.label===label &&
    (r.role==='CHILD' ? r.step===0 : r.step===2));
  await until(()=>pending('ONE').length===2 && pending('TWO').length===2,f.trace);
  await assert.rejects(f.host.tasks.cancel(a.id,b.owner),{code:'execution_task_missing'});
  const current = (await f.get(a)).task;
  assert.equal((await f.host.workspaces.cancel(current.session_id,{task_id:a.id,run_id:'stale'})).stale,true);
  assert.ok(pending('ONE').every(r=>!r.signal.aborted));
  await f.host.tasks.cancel(a.id,a.owner);
  await until(()=>pending('ONE').every(r=>r.signal.aborted),f.trace);
  assert.equal((await f.get(a)).task.status,'cancelled');
  assert.equal((await f.get(b)).task.status,'running');
  assert.ok(pending('TWO').every(r=>!r.signal.aborted));
  const sibling = (await f.get(b)).task;
  // A direct workspace stop does not set the task journal's cancel flag.
  // Its final normalized event must still represent the cancellation.
  const stop = await f.host.workspaces.cancel(sibling.session_id,{run_id:sibling.run_id});
  assert.equal(stop.cancelled,true);
  await until(()=>pending('TWO').every(r=>r.signal.aborted),f.trace);
  await until(async ()=>['completed','failed','cancelled'].includes((await f.get(b)).task.status),f.trace);
  assert.deepEqual(restarted,[], 'A cancelled child must not reactivate the stopped parent');
  for (const task of [a,b]) {
    const current = await f.get(task);
    const workspace = await f.host.workspaces.events(current.task.session_id);
    assert.equal(current.task.status,'cancelled',JSON.stringify(outcomes(current.events)));
    assert.ok(['aborted','user','cancelled'].includes(outcomes(workspace.events).at(-1)),
      JSON.stringify(outcomes(workspace.events)));
  }
  const next = await f.settled(await f.submit('AGAIN',{},'ONE'));
  assert.equal(next.task.session_id,current.session_id);
  assert.match(next.task.result,/REDELEGATED/,JSON.stringify(f.trace()));
  assert.equal(f.selections.length,3);
});

test('a workspace stop while the parent waits for a child cancels the entire run',async t=>{
  const f = await fixture(t,({role,step,signal})=>{
    if (role==='CHILD') return stalledResponse(signal);
    if (step===0) return load('subagents');
    if (step===1) return delegate('WAITING');
    return text(step===2?'Waiting.':'UNWANTED_RESTART');
  });
  const task = await f.submit('WAITING');
  const sessionId = await until(async ()=>{
    const {session_id:id} = (await f.get(task)).task;
    return id && f.requests.some(row=>row.role==='CHILD') &&
      f.requests.some(row=>row.role==='ROOT' && row.step===2) &&
      f.host.ctx.agents.get(id).status==='idle' && id;
  },f.trace);
  const snapshot = await f.host.workspaces.events(sessionId);
  assert.equal(snapshot.session.status,'running');
  assert.equal(snapshot.active_child_count,1);
  await f.host.workspaces.cancel(sessionId);
  const stopped = await until(async ()=>{
    const result = await f.get(task);
    return ['completed','failed','cancelled'].includes(result.task.status) && result;
  },f.trace);
  assert.ok(f.requests.find(row=>row.role==='CHILD').signal.aborted);
  assert.equal(f.requests.filter(row=>row.role==='ROOT').length,3);
  assert.equal(stopped.task.status,'cancelled',JSON.stringify(outcomes(stopped.events)));
});

test('a scheduler wake keeps its Stop identity while its idle parent waits for a child job',async t=>{
  let release = false, jobId, wakeId;
  const kills = [];
  const f = await fixture(t,async ({role,label,step,signal},host)=>{
    if (role==='ROOT') {
      if (label!=='SCHEDULE') return text('Finished.');
      if (step===0) {
        const parent = host.ctx.agents.list().find(agent=>!agent.session.header.parentSession);
        wakeId = (await host.workspaces.events(parent.id)).session.run_id;
        return load('subagents');
      }
      if (step===1) return delegate('SCHEDULE');
      return text('Waiting for child.');
    }
    // Register only after the parent has returned to idle and another turn
    // has tried to enter this session. No shell or real process is started.
    await until(()=>release || signal.aborted,()=>({waiting:'parent idle'}));
    signal.throwIfAborted();
    const child = host.ctx.agents.list().find(agent=>agent.session.header.parentSession);
    const done = Promise.withResolvers();
    jobId = host.ctx.jobs.start({kind:'pwsh',label:'scheduled child',owner:child.id,run() {
      return {done:done.promise,cancel(){kills.push('child');done.resolve({status:'killed'});}};
    }});
    return stalledResponse(signal);
  });
  const original = (await f.settled(await f.submit('BEFORE'))).task;
  const id = original.session_id, ws = f.host.workspaces;
  const agent = f.host.ctx.agents.get(id);
  const {createUserMessage} = await import(runtime+'node_modules/@deepseek-ai/dsh-llm/lib/index.js');
  const {requestCredential} = await import(source+'credentials.mjs');
  try {
    requestCredential.run({apiKey:'offline-only'},()=>agent.followup(createUserMessage({
      content:[{type:'text',text:'ROOT_ONLY_SCHEDULE'}],source:{kind:'user'},
    })));
    await until(()=>agent.status==='idle' && f.requests.some(row=>row.role==='CHILD'),f.trace);
    assert.match(wakeId,/^wake-/);
    const waiting = await ws.events(id);
    assert.equal(waiting.active_child_count,1);
    assert.equal(waiting.session.status,'running');
    assert.equal(waiting.session.run_id,wakeId);
    await assert.rejects(ws.turn(id,{text:'ROOT_ONLY_OVERLAP'}),/workspace_session_busy/);
    release = true;
    await until(()=>jobId,f.trace);
    const jobs = ws.jobs({session_id:id,run_id:wakeId}).jobs;
    assert.equal(jobs.length,1);
    assert.equal(jobs[0].job_id,jobId);
    assert.equal(jobs[0].task_id,null);
    assert.equal(jobs[0].is_child,true);
    assert.equal((await ws.cancel(id,{task_id:original.id})).stale,true);
    assert.equal((await ws.cancel(id,{run_id:original.run_id})).stale,true);
    assert.deepEqual(kills,[]);
    assert.equal((await ws.cancel(id,{run_id:wakeId})).cancelled,true);
    await until(()=>f.requests.find(row=>row.role==='CHILD').signal.aborted,f.trace);
    assert.deepEqual(kills,['child']);
    await f.host.ctx.subagents.waitForChildren(agent);
    await agent.whenIdle();
    assert.equal(f.requests.filter(row=>row.role==='ROOT' && row.label==='SCHEDULE').length,3,
      'A cancelled child settlement must not start a new automatic wake');
    await until(async ()=> (await ws.events(id)).session.status==='idle',f.trace);
    assert.equal((await ws.cancel(id,{run_id:wakeId})).stale,true);
    const next = await f.settled(await f.submit('AFTER',{},'BEFORE'));
    assert.equal(next.task.session_id,id);
    assert.deepEqual(next.jobs,[]);
  } finally {
    release = true;
    await ws.cancel(id);
  }
});

/** The assistant of the workspace page. No teaching page started its session, so it may set goals (ADR 0041). */
async function assistant(f, label) {
  const ws = f.host.workspaces, {workspaces:[workspace]} = await ws.list();
  const {session} = await ws.createSession({workspace_id:workspace.id});
  await ws.turn(session.id,{text:'ROOT_ONLY_'+label});
  return until(async () => {
    const state = await ws.events(session.id);
    return state.session.status==='idle' && state.events.some(e=>e.type==='turn/end') && state;
  },f.trace);
}

test('goal and schedule tools load and allow read-only inspection of the isolated session',async t=>{
  const f = await fixture(t,({step})=>[
    load('goals'),tool('get_goal'),load('schedule'),tool('schedule_list'),text('CHECKED')
  ][step]);
  const result = await assistant(f,'INSPECT');
  assert.equal(result.events.findLast(e=>e.type==='turn/end').outcome,'completed',JSON.stringify(f.trace()));
  for (const name of ['get_goal','create_goal','update_goal']) assert.ok(f.requests[1].tools.includes(name),name);
  for (const name of ['schedule_list','schedule_create','schedule_update','schedule_delete'])
    assert.ok(f.requests[3].tools.includes(name),name);
  const results = result.events.filter(e=>e.type==='tool/result');
  assert.equal(results.length,4,JSON.stringify(f.trace()));
  assert.ok(results.every(r=>!r.is_error),JSON.stringify(results.map(r=>[r.tool_name,r.text.slice(-200)])));
  assert.match(results[1].text,/null|no goal/i);
  assert.match(results[3].text,/\[\]|no schedules/i);
});

test('a short-lived goal can be created and completed inside the synthetic session', async t=>{
  const f = await fixture(t,({step},host)=>{
    if (step===0) return load('goals');
    if (step===1) return tool('create_goal',{objective:'Read the synthetic goal once',max_goal_rounds:1});
    if (step===2) return tool('get_goal');
    if (step===3) {
      const parent = host.ctx.agents.list().find(agent=>!agent.session.header.parentSession);
      const goal = host.ctx.goals.get(parent);
      return tool('update_goal',{goal_id:goal.id,revision:goal.revision,action:'complete'});
    }
    return text('GOAL_CONFIRMED');
  });
  const result = await assistant(f,'GOAL');
  assert.equal(result.events.findLast(e=>e.type==='turn/end').outcome,'completed',JSON.stringify(f.trace()));
  const results = result.events.filter(e=>e.type==='tool/result');
  assert.deepEqual(results.map(item=>item.tool_name),['load_harness_tools','create_goal','get_goal','update_goal']);
  assert.equal(JSON.parse(results[2].text).goal.phase,'active');
  assert.equal(JSON.parse(results[3].text).goal.phase,'complete');
});
