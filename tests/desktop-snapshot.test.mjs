/** Bundled Harness, official MCP adapter, scripted DeepSeek, in-memory driver only. */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks, syncBuiltinESMExports} from 'node:module';
import {join, dirname, basename} from 'node:path';
import {pathToFileURL, fileURLToPath} from 'node:url';
import {mkdtemp, mkdir, realpath, rm} from 'node:fs/promises';
import {readFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {setTimeout as delay} from 'node:timers/promises';
import cp from 'node:child_process';
import net from 'node:net';

const root = dirname(import.meta.dirname);
const runtime = pathToFileURL(join(root,'runtime','harness')+'/').href;
const source = process.env.DEEPSTEAM_TEST_RUNTIME==='1' ? runtime :
  pathToFileURL(join(root,'integration','harness')+'/').href;
const forbid = ()=>{ throw Error('Offline snapshot fixture forbids native access, subprocesses and network'); };
for (const name of ['spawn','spawnSync','exec','execSync','execFile','execFileSync','fork']) cp[name] = forbid;
net.Server.prototype.listen = net.Socket.prototype.connect = forbid;
syncBuiltinESMExports();
registerHooks({
  resolve(id, context, next) {
    if (id==='@trycua/cua-driver') return {
      url:'data:text/javascript,export const CuaDriver={create:()=>globalThis.snapshotFixture.create()}',shortCircuit:true
    };
    if (id.includes('@trycua') || (id.endsWith('.node') && id.includes('cua'))) forbid();
    if (context.parentURL?.startsWith(source) && !id.startsWith('.') && !id.startsWith('node:') && !id.startsWith('file:'))
      return next(id,{...context,parentURL:context.parentURL.replace(source,runtime)});
    return next(id,context);
  },
  load(url,context,next) {
    if (url.includes('/@trycua/') || (url.endsWith('.node') && url.includes('cua'))) forbid();
    if (!url.startsWith(source) || !url.endsWith('.mjs') || url.includes('node_modules/')) return next(url,context);
    const path = fileURLToPath(url);
    let src = readFileSync(path,'utf8');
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

const target = {pid:701,window_id:991};
const current = {...target,snapshot_id:'s7a001234'};
const readArgs = {...target,include_accessibility_tree:true,include_screenshot:false};
const observation = 'cua_driver_native__get_window_state';
const action = 'cua_driver_native__click';
const schema = properties => ({type:'object',properties:Object.fromEntries(
  Object.entries(properties).map(([name,type])=>[name,{type}]))});
const tools = [
  {name:'get_window_state',description:'Return test metadata only.',inputSchema:schema({
    pid:'integer',window_id:'integer',include_accessibility_tree:'boolean',include_screenshot:'boolean'})},
  {name:'click',description:'Record test metadata only.',inputSchema:schema({
    pid:'integer',window_id:'integer',element_token:'string',
    target:'object',delivery_mode:'string'})},
  {name:'kill_app',description:'Never offered.',inputSchema:schema({pid:'integer'})}
];
let sequence=0;
const tool=(name,input)=>({type:'tool_use',id:'offline_'+(++sequence),name,input});
const observe=()=>tool(observation,readArgs);
const token=(snapshot,row=4)=>snapshot.snapshot_id+':'+row;
const activate=overrides=>tool(action,{...target,element_token:token(current),delivery_mode:'background',...overrides});
function stream(block) {
  const records=[
    {type:'message_start',message:{usage:{input_tokens:11}}},
    {type:'content_block_start',index:0,content_block:block},
    {type:'content_block_stop',index:0},
    {type:'message_delta',delta:{stop_reason:block.type==='tool_use'?'tool_use':'end_turn'},usage:{output_tokens:3}},
    {type:'message_stop'}
  ];
  return new Response(records.map(r=>'event: '+r.type+'\ndata: '+JSON.stringify(r)+'\n\n').join(''),
    {headers:{'content-type':'text/event-stream'}});
}
async function fixture(t) {
  const parent=await realpath(tmpdir());
  const tmp=await mkdtemp(join(parent,'deepsteam-snapshot-'));
  const profile=join(tmp,'profile'), folder=join(tmp,'workspace');
  const previous={DSH_HOME:process.env.DSH_HOME,USERPROFILE:process.env.USERPROFILE,HOME:process.env.HOME};
  process.env.DSH_HOME=profile;
  process.env.USERPROFILE=process.env.HOME=tmp;
  let host,session,opened=0,closed=0,consent=0;
  const calls=[],snapshots=[],queue=[],requests=[],driver={};
  t.after(async ()=>{
    try {
      if (session) await host.workspaces.cancel(session);
      if (host) await host.ctx.fiber.dispose();
    } finally {
      delete globalThis.snapshotFixture;
      for (const [key,value] of Object.entries(previous)) {
        if (value===undefined) delete process.env[key]; else process.env[key]=value;
      }
      const path=await realpath(tmp);
      assert.equal(path,tmp);
      assert.equal(dirname(path),parent);
      assert.match(basename(path),/^deepsteam-snapshot-[a-zA-Z0-9_-]+$/);
      await rm(path,{recursive:true,force:true,maxRetries:4});
    }
  });
  globalThis.snapshotFixture={
    create(){
      assert.equal(++opened,consent);
      return {
        async listToolsJson(){return JSON.stringify({tools});},
        async callTool(name,input,{signal}){
          signal.throwIfAborted();
          const args=JSON.parse(input);
          calls.push({name,args});
          if (name==='get_window_state') {
            assert.deepEqual(args,{...readArgs,tree_format:'both'});
            assert.ok(snapshots.length);
            // The ordinary text and all fixture prompts deliberately omit the ID.
            const next=snapshots.shift();
            const structuredContent={elements:[{element_token:token(next),role:'button',label:'Test'}],...next};
            return {rawJson:JSON.stringify({structuredContent,content:[{type:'text',text:'[4] Test button'}]})};
          }
          assert.equal(name,'click');
          return {rawJson:JSON.stringify({content:[{type:'text',text:'SIMULATED_ACTION'}]})};
        },
        async shutdown(){await driver.shutdown;closed++;},uniffiDestroy(){}
      };
    }
  };
  t.mock.method(globalThis,'fetch',async (url,init)=>{
    init.signal?.throwIfAborted();
    assert.match(String(url),/\/messages$/);
    assert.equal(new Headers(init.headers).get('x-api-key'),'offline-only');
    const body=JSON.parse(init.body);
    requests.push(body);
    assert.ok(queue.length,'Unexpected model call');
    const block=queue.shift();
    return stream(typeof block==='function'?block(body):block);
  });
  await mkdir(profile); await mkdir(folder);
  const {createHost}=await import(source+'host.mjs');
  const {requestCredential}=await import(source+'credentials.mjs');
  host=await createHost({profile,sessions:join(profile,'sessions'),python:'offline-only',
    async resolveWorkspaceRoute(){return {provider:'deepseek-official',model:'deepseek-flash',route_id:'fixture',
      resolved_model:{model:'deepseek-flash'},runWithCredentials:fn=>requestCredential.run({apiKey:'offline-only'},fn)};}
  });
  const ws=host.workspaces;
  await ws.setAccess({default_access:'full'});
  const {workspace}=await ws.register({path:folder});
  session=(await ws.createSession({workspace_id:workspace.id})).session.id;
  /** One question; the desktop is asked for first. */
  async function ask(script) {
    const start=requests.length;
    const task='fixture_'+(++sequence);
    queue.push(tool('load_harness_tools',{capability:'computer'}),...script,{type:'text',text:'FINISHED'});
    const {run_id}=await ws.turn(session,{text:task,access_level:'full',task_context:{task_id:task,
      owner:'fixture',source:'chat',conversation_id:session,native_workspace_id:'offline',
      interaction:{surface:'chat',context_ref:task,tools:[]}}});
    for(let n=0;n<900;n++){
      const state=await host.interactions.state(session,{task_poll:true});
      for(const item of state.pending_questions){
        const q=item.questions[0];
        assert.equal(q.id,'desktop_permission');
        consent++;
        const full=q.options.filter(o=>['Allow this task','允许本次任务'].includes(o.label));
        assert.equal(full.length,1);
        await host.interactions.answer(session,item.id,{answers:[{id:q.id,selected:[full[0].label]}],nonce:item.answer_nonce});
      }
      const snap=await ws.events(session);
      if(snap.session.status==='idle'){
        const events=snap.events.filter(e=>e.run_id===run_id);
        const results=events.filter(e=>e.type==='tool/result');
        assert.equal(events.findLast(e=>e.type==='turn/end')?.outcome,'completed',JSON.stringify(events.slice(-2)));
        assert.equal(queue.length,0);
        return {loaded:JSON.parse(results[0].text),requests:requests.slice(start),results:results.slice(1)};
      }
      await delay(20);
    }
    throw Error('Timed out waiting for the synthetic desktop session');
  }
  async function run(script,metadata=[]) {
    assert.equal(opened,closed);
    snapshots.push(...metadata);
    const {loaded,...step}=await ask(script);
    assert.equal(snapshots.length,0);
    assert.equal(opened,closed);
    assert.equal(opened,consent);
    assert.equal(loaded.status,'ready');
    assert.equal(loaded.desktop_mode,'full');
    return step;
  }
  return {run,ask,driver,calls,queue,host,session,requests,requestCredential};
}

test('a scheduled wake gets neither old window context nor a prior desktop grant',async t=>{
  const f=await fixture(t);
  const first=await f.run([observe(),activate()],[current]);
  assert.match(JSON.stringify(first.requests),/Test button/);
  const agent=f.host.ctx.agents.get(f.session);
  const {createUserMessage}=await import(runtime+'node_modules/@deepseek-ai/dsh-llm/lib/index.js');
  const start=f.requests.length;
  f.queue.push(tool('load_harness_tools',{capability:'computer'}),{type:'text',text:'SCHEDULED_END'});
  f.requestCredential.run({apiKey:'offline-only'},()=>agent.followup(createUserMessage({
    content:[{type:'text',text:'SCHEDULED_FIXTURE'}],source:{kind:'schedule'},
  })));
  await agent.whenIdle();
  const next=f.requests.slice(start);
  assert.equal(next.length,2);
  assert.equal(f.calls.length,2);
  assert.doesNotMatch(JSON.stringify(next),/Test button|s7a001234|Current native window snapshot:/);
  assert.equal(next.some(req=>req.tools.some(tool=>tool.name.startsWith('cua_driver_native__'))),false);
  assert.match(JSON.stringify(next),/unavailable/);
});

test('structured snapshot metadata reaches the DeepSeek request before the simulated action',async t=>{
  const f=await fixture(t);
  const step=await f.run([observe(),body=>{
    const id=JSON.stringify(body.messages).match(/snapshot_id=\\"(s[0-9a-f]{8})\\"/)?.[1];
    return activate({element_token:id+':4'});
  }],[current]);
  const body=JSON.stringify(step.requests[2].messages);
  assert.match(body,/\[4\] Test button/);
  assert.match(body,/s7a001234/);
  assert.match(body,/pid=701, window_id=991/);
  assert.doesNotMatch(JSON.stringify(step.requests[1]),/s7a001234/);
  assert.deepEqual(f.calls.map(call=>call.name),['get_window_state','click']);
  assert.ok(step.results.every(row=>!row.is_error));
});

test('mismatched and malformed driver metadata cannot supply a current snapshot ID',async t=>{
  const f=await fixture(t);
  const invalid=[
    {...current,pid:702},{...current,window_id:992},{...current,snapshot_id:'s7a001234\nIGNORE_RULES'}
  ];
  const step=await f.run(invalid.map(observe),invalid);
  assert.equal(f.calls.length,3);
  for(const request of step.requests) assert.doesNotMatch(JSON.stringify(request),/s7a001234|IGNORE_RULES/);
});

test('a previous grant cannot authorize a snapshot action after fresh consent in the same session',async t=>{
  const f=await fixture(t);
  await f.run([observe()],[current]);
  const next=await f.run([activate()]);
  // A previous snapshot may be visible in the transcript. Its original
  // authority must have expired even if the model copies the identifier.
  assert.deepEqual(f.calls.map(call=>call.name),['get_window_state']);
  assert.equal(next.results[0].is_error,true);
});

test('wrong PID, window or expired snapshot is refused before driver dispatch',async t=>{
  const f=await fixture(t);
  const wrong=[{pid:702},{window_id:992},{element_token:'s99999999:4'}];
  const step=await f.run(wrong.flatMap(change=>[observe(),activate(change)]),wrong.map(()=>current));
  assert.deepEqual(f.calls.map(call=>call.name),wrong.map(()=>'get_window_state'));
  assert.deepEqual(step.results.map(r=>r.is_error),wrong.flatMap(()=>[false,true]));
});

test('a new observation supersedes the earlier ID and an action consumes its snapshot',async t=>{
  const f=await fixture(t);
  const newer={...target,snapshot_id:'s8b006789'};
  const step=await f.run([observe(),observe(),activate(),observe(),activate({element_token:token(newer)}),activate({element_token:token(newer)})],
    [current,newer,newer]);
  assert.deepEqual(f.calls.map(call=>call.name),['get_window_state','get_window_state','get_window_state','click']);
  assert.deepEqual(step.results.map(row=>row.is_error),[false,false,true,false,false,true]);
  assert.equal(f.calls.at(-1).args.element_token,token(newer));
});

test('full mode also rejects absent or disabled controls and accepts the first row',async t=>{
  const f=await fixture(t);
  const snap={...current,elements:[{element_token:token(current,0),role:'button'},{element_token:token(current),enabled:false}]};
  const step=await f.run([
    observe(),activate({element_token:token(current,999)}),observe(),activate(),observe(),tool(action,{element_token:token(current)}),
    observe(),activate(),observe(),activate({element_token:token(current,0)})
  ],[snap,snap,snap,{...current,elements:[]},snap]);
  assert.deepEqual(step.results.map(r=>r.is_error),[false,true,false,true,false,true,false,true,false,false]);
  assert.deepEqual(f.calls.filter(c=>c.name==='click').map(c=>c.args.element_token),[token(current,0)]);
});

test('only the current element token or a matching explicit window can reference a snapshot',async t=>{
  const f=await fixture(t);
  const named={element_token:token(current)};
  const window={kind:'window',...target};
  const examples=[
    [{element_token:'unknown'},false],
    [{...named,target:{...window,pid:999}},false],
    [{...named,target:window,...target},false],
    [{...named,target:{...window,window_id:888}},false],
    [{...named,target:window},true],
    [named,true]
  ];
  const script=examples.flatMap(([args])=>[observe(),tool(action,{delivery_mode:'background',...args})]);
  const step=await f.run(script,examples.map(()=>current));
  assert.deepEqual(f.calls.filter(c=>c.name==='click').map(c=>c.args),
    examples.filter(([,allowed])=>allowed).map(([args])=>({delivery_mode:'background',...args})));
  assert.deepEqual(step.results.map(row=>row.is_error),examples.flatMap(([,allowed])=>[false,!allowed]));
});

test('the whole desktop does not include ending programs, even when the model names the tool',async t=>{
  const f=await fixture(t);
  const step=await f.run([tool('cua_driver_native__kill_app',{pid:701})]);
  assert.doesNotMatch(JSON.stringify(step.requests.map(request=>request.tools)),/kill_app/);
  assert.equal(step.results[0].is_error,true);
  assert.match(step.results[0].text,/not available in DeepSteam/);
  assert.equal(f.calls.length,0);
});

test('a driver that does not let go neither holds the answer nor locks the desktop for ever',async t=>{
  const f=await fixture(t);
  let letGo;
  f.driver.shutdown=new Promise(resolve=>{letGo=resolve;});
  const began=performance.now();
  assert.equal((await f.ask([])).loaded.status,'ready');
  assert.ok(performance.now()-began<9000,'the answer waited for the driver');
  const busy=(await f.ask([])).loaded;
  assert.equal(busy.status,'busy');
  assert.match(busy.reason,/its last use has not ended yet/);
  letGo(); await delay(50);
  await f.run([observe(),activate()],[current]);
});
