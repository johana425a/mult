/** 2026-12-21 offline integration checks. Run using the bundled Node 24.
 * No app, web server, native driver, real provider, shell or browser is started.
 * Synthetic responses test both denied and accepted consent without a native driver.
 */
import assert from 'node:assert/strict';
import {registerHooks, syncBuiltinESMExports} from 'node:module';
import {join, resolve, dirname, basename} from 'node:path';
import {pathToFileURL, fileURLToPath} from 'node:url';
import {tmpdir} from 'node:os';
import {mkdtemp, mkdir, realpath, rm} from 'node:fs/promises';
import {readFileSync} from 'node:fs';
import {setTimeout as delay} from 'node:timers/promises';
import cp from 'node:child_process';
import net from 'node:net';
const root = dirname(import.meta.dirname);
const mode = process.argv.includes('--runtime') ? 'runtime' : 'integration';
const base = pathToFileURL(join(root, mode, 'harness') + '/').href;
const deps = pathToFileURL(join(root, 'runtime', 'harness') + '/').href;
const parent = await realpath(tmpdir());
const tmp = await mkdtemp(join(parent,'deepsteam-agent-audit-'));
const profile = join(tmp,'profile'), folder = join(tmp,'course');
const disallow = () => {throw new Error('Offline fixture forbids real connections, servers and subprocesses');};
for (const key of ['spawn','spawnSync','exec','execSync','execFile','execFileSync','fork']) cp[key]=disallow;
net.Server.prototype.listen=net.Socket.prototype.connect=disallow;
syncBuiltinESMExports();
process.env.DSH_HOME=profile;
process.env.USERPROFILE=process.env.HOME=tmp;
let driverOpened=0, driverClosed=0, blockedCalls=0;
const simulatedCalls=[];
const dummy='cua_driver_native__get_window_state';
// Distinct one-pixel PNGs for the student's material and the fake window.
const courseImage='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNIeZYMAANfAa7xiBzxAAAAAElFTkSuQmCC';
const windowImage='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgeJYMAAIzAUpaHU+UAAAAAElFTkSuQmCC';
const newerWindow='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4/ywZAAUwAkmIBSQuAAAAAElFTkSuQmCC';
const syntheticArgs={pid:87654017,window_id:87654018,element:'SYNTHETIC_ELEMENT_17'};
globalThis.auditDriver = {
  create() {
    driverOpened++;
    let windowReads=0;
    return {
      async listToolsJson(){return JSON.stringify({tools:[{name:'get_window_state',description:'Only in-memory test metadata.',inputSchema:{type:'object',properties:{pid:{type:'integer'},window_id:{type:'integer'},element:{type:'string'}}}}]});},
      async callTool(name,input,{signal}){
        if(name!=='get_window_state'||input!==JSON.stringify({...syntheticArgs,tree_format:'both'})||signal.aborted){
          blockedCalls++; throw new Error('Only the synthetic fixture is allowed.');
        }
        simulatedCalls.push(name);
        return {rawJson:JSON.stringify({structuredContent:{...syntheticArgs,snapshot_id:'s1a2b3c4d'},
          content:[{type:'text',text:'SIMULATED_WINDOW_17'},
          {type:'image',mimeType:'image/png',data:++windowReads===1?windowImage:newerWindow}]})};
      },
      async shutdown(){driverClosed++;}, uniffiDestroy(){}
    };
  }
};
registerHooks({
  resolve(id,ctx,next){
    if (id==='@trycua/cua-driver') return {url:'data:text/javascript,export const CuaDriver=globalThis.auditDriver',shortCircuit:true};
    if (id.includes('@trycua') || id.endsWith('.node') && id.includes('cua')) throw new Error('Native driver forbidden');
    if (ctx.parentURL?.startsWith(base) && !id.startsWith('.') && !id.startsWith('node:') && !id.startsWith('file:'))
      return next(id,{...ctx,parentURL:ctx.parentURL.replace(base,deps)});
    return next(id,ctx);
  },
  load(url,ctx,next) {
    if (!url.startsWith(base) || !url.endsWith('.mjs') || url.includes('node_modules/')) return next(url,ctx);
    const path = fileURLToPath(url), name = basename(path);
    let src = readFileSync(path,'utf8');
    if (name==='host.mjs') {
      // Disable the account, web server and their hooks. The API-key adapter uses a fixture value.
      src=src.replace(/^  await ctx\.plugin\((WebServer|AccountPlatform|AccountLlm),.*$/gm,'');
      // Lower the real adapter's limit to exercise overflow with three tiny PNGs.
      src=src.replace('ctx.plugin(ApiKeyLlm, {','ctx.plugin(ApiKeyLlm, { maxImagesPerRequest:2, imageOffloadCountQuantum:1,');
    }
    if (name==='workspaces.mjs') {
      src=src.replace('installExtensionTools(ctx,{profile:',"installExtensionTools(ctx,{extensionsRoot:join(options.profile,'extensions'),profile:");
    }
    if (name==='capabilities.mjs') {
      src=src.replaceAll("join(import.meta.dirname, '../../extensions/skills')","join(options.profile, 'empty-skills')")
             .replaceAll("join(import.meta.dirname, '../../runtime/deeptutor-packages/deeptutor/skills/builtin')","join(options.profile, 'empty-bundled')");
    }
    return {format:'module',source:src,shortCircuit:true};
  }
});
const tool=(name,input,id='call_0')=>({type:'tool_use',id,name,input});
const done={type:'text',text:'fixture finished'};
const computer=tool('load_harness_tools',{capability:'computer'});
const list=tool('learning_records',{action:'list'});
const add=tool('learning_records',{action:'save_summary',content:'fixture note'});
const read=key=>tool('invoke_surface_tool',{name:'read_source',arguments:{key}});
const schema={name:'read_source',description:'Read one synthetic teaching source',parameters:{type:'object',required:['key'],properties:{key:{type:'string'}}}};
const calls=[], observations=[], entries=[], controls=new Map(), requests=[];
function stream(block) {
  const records = [
    {type:'message_start',message:{usage:{input_tokens:10}}},
    {type:'content_block_start',index:0,content_block:block},
    {type:'content_block_stop',index:0},
    {type:'message_delta',delta:{stop_reason:block.type==='tool_use'?'tool_use':'end_turn'},usage:{output_tokens:3}},
    {type:'message_stop'},
  ];
  return new Response(records.map(r=>'event: '+r.type+'\ndata: '+JSON.stringify(r)+'\n\n').join(''),{headers:{'content-type':'text/event-stream'}});
}
globalThis.fetch=async(url,init)=>{
  if (String(url).endsWith('/files')) return new Response('Offline fixture', {status:503});
  assert.match(String(url),/\/messages$/);
  const req=JSON.parse(init.body);
  const text=JSON.stringify(req.messages);
  const id=[...controls.keys()].reverse().find(key=>text.includes(key));
  const ctl=controls.get(id);
  assert.ok(ctl?.queue.length,'unexpected model request');
  const names=(req.tools??[]).map(t=>t.name);
  const data={id,desktop:names.includes(dummy),guidance:JSON.stringify(req.system).includes('Cua Driver native'),teaching:names.includes('invoke_surface_tool'),exec:names.includes('exec'),terminal:names.includes('pwsh')};
  data.toolGuidance=text.includes('Take a fresh window snapshot before acting.');
  data.windowText=text.includes('SIMULATED_WINDOW_17');
  data.windowArgs=text.includes(syntheticArgs.element);
  data.windowHint=text.includes('Current native window snapshot:');
  data.snapshotId=text.includes('s1a2b3c4d');
  data.courseImage=text.includes(courseImage);
  data.windowImage=text.includes(windowImage);
  data.newerWindow=text.includes(newerWindow);
  data.images=(text.match(/"type":"image"/g)||[]).length;
  data.priorUser=text.includes('fixture_mixed_950');
  data.priorTeaching=text.includes('read chapter-c');
  requests.push(data);
  const block=ctl.queue.shift();
  return stream(typeof block==='function'?await block():block);
};
let host;
try {
  await mkdir(profile); await mkdir(folder);
  const {createHost}=await import(base+'host.mjs');
  const {requestCredential}=await import(base+'credentials.mjs');
  const startHost=()=>createHost({profile,sessions:join(profile,'sessions'),python:'offline-only',
    async resolveWorkspaceRoute(){return {provider:'deepseek-official',model:'deepseek-flash',route_id:'fixture',
      vision_supported:true,resolved_model:{model:'deepseek-flash'},runWithCredentials:fn=>requestCredential.run({apiKey:'offline-only'},fn)};},
    async invokeSurfaceTool(body){
      calls.push(body);
      if (body.name==='read_source') return {content:'read '+body.arguments.key,sources:[]};
      if (body.arguments.action==='list') {
        observations.push(entries.length); return {records:[...entries]};
      }
      entries.push(body.arguments.content); return {updated:true};
    }
  });
  host=await startHost();
  let ws=host.workspaces;
  assert.equal(ws.access().default_access,'workspace');
  const order=await Promise.all(['full','workspace','full','workspace'].map(default_access=>ws.setAccess({default_access})));
  assert.deepEqual(order.map(s=>s.default_access),['full','workspace','full','workspace']);
  assert.equal(ws.access().default_access,'workspace');
  assert.equal(JSON.parse(readFileSync(join(profile,'workspace-access.json'),'utf8')).default_access,'workspace');
  await ws.setAccess({default_access:'full'});
  const {workspace}=await ws.register({path:folder});
  const newSession=async()=>(await ws.createSession({workspace_id:workspace.id})).session.id;
  const a=await newSession(), b=await newSession();
  const decisions=[];
  const run=async(session,id,queue,disabled=[],access='full',cancel=false,choice='accept',images=[])=>{
    controls.set(id,{queue:[...queue]});
    const start=await ws.turn(session,{text:id,access_level:access,task_context:{owner:'fixture',native_workspace_id:'offline-course',
      task_id:id,conversation_id:session,source:'chat',interaction:{surface:'chat',context_ref:id,history:'[]',disabled_tools:disabled,tools:[schema],images}}});
    assert.equal(start.status,'running');
    for(let i=0;i<600;i++){
      const snap=await ws.events(session);
      const state=await host.interactions.state(session,{task_poll:true});
      for (const item of state.pending_questions) {
        const q=item.questions[0];
        assert.equal(q.id,'desktop_permission');
        assert.equal(driverOpened,driverClosed,'A driver must not be mounted before consent.');
        decisions.push({id,choice});
        const allow=q.options[1].label;
        assert.ok(['Allow this task','允许本次任务'].includes(allow));
        const ans=choice==='custom'?{selected:[],custom:allow}:{selected:[q.options[choice==='accept'?1:0].label]};
        await host.interactions.answer(session,item.id,choice==='cancel'?{cancel:true}:{answers:[{id:q.id,...ans}],nonce:item.answer_nonce});
      }
      if(snap.session.status==='idle'){
        const tail=snap.events.findLast(e=>e.type==='turn/end');
        if (!cancel) assert.equal(tail?.outcome,'completed',JSON.stringify(snap.events.slice(-2)).slice(-800));
        assert.equal(controls.get(id).queue.length,0);
        const results=snap.events.filter(e=>e.type==='tool/result');
        const mine=requests.filter(r=>r.id===id);
        return {first:mine[0],last:mine.at(-1),results};
      }
      await delay(15);
    }
    throw new Error('Timeout '+id);
  };
  for(const choice of ['reject','custom','cancel']){
    const declined=await run(await newSession(),'fixture_decline_'+choice,[computer,computer,done],[],'full',false,choice);
    assert.equal(declined.last.desktop,false);
    assert.equal(decisions.filter(d=>d.choice===choice).length,1,'Repeated loading after a refusal must not keep asking.');
    assert.equal(driverOpened,0);
  }
  const ready=Promise.withResolvers(), release=Promise.withResolvers();
  const holding=run(a,'fixture_a_100',[computer,async()=>{ready.resolve(); await release.promise;return done;}]);
  const timeout=AbortSignal.timeout(15000);
  await Promise.race([ready.promise,holding.then(()=>{throw new Error('A did not load the tool');}),new Promise((_,reject)=>timeout.addEventListener('abort',()=>reject(new Error('A timeout'))))]);
  let other, concurrent;
  try {
    other=await run(b,'fixture_b_200',[read('chapter-a'),read('chapter-b'),done],['pwsh','exec'],'workspace');
    concurrent=await run(await newSession(),'fixture_concurrent_250',[computer,done]);
  }
  finally {release.resolve();}
  const owner=await holding;
  assert.equal(driverOpened,driverClosed);
  const after=await run(await newSession(),'fixture_c_300',[done]);
  const notes=await run(await newSession(),'fixture_notes_400',[list,add,list,add,done]);
  const again=await run(a,'fixture_next_500',[done]);
  const restricted=await run(await newSession(),'fixture_restricted_600',[computer,done],['exec','pwsh'],'workspace');
  const second=await newSession();
  const reclaimed=await run(second,'fixture_owner_700',[computer,done]);
  const loadResult=r=>JSON.parse(r.results.at(-1).text).status;
  const cancelled=await newSession();
  await run(cancelled,'fixture_cancel_800',[computer,async()=>{
    await ws.cancel(cancelled,{task_id:'fixture_cancel_800'});return done;
  }],[],'full',true);
  const recovered=await run(await newSession(),'fixture_recovery_900',[computer,done]);
  const mixedSession=await newSession();
  const mixed=await run(mixedSession,'fixture_mixed_950',[
    computer,tool(dummy,syntheticArgs,'call_0'),read('chapter-c'),list,done],[],'full',false,'accept',['data:image/png;base64,'+courseImage]);
  const following=await run(mixedSession,'fixture_after_window_960',[done],[],'workspace');
  console.log(JSON.stringify({authorized:mixed.last,following:following.first}));
  assert.ok(mixed.last.windowText && mixed.last.windowArgs && mixed.last.windowHint && mixed.last.snapshotId);
  assert.ok(mixed.last.windowImage && mixed.last.courseImage);
  assert.equal(mixed.last.images,2);
  assert.ok(following.first.priorUser && following.first.priorTeaching);
  assert.equal(following.first.windowText,false);
  assert.equal(following.first.windowArgs,false);
  assert.equal(following.first.toolGuidance,false);
  assert.ok(!following.first.windowHint && !following.first.snapshotId && !following.first.windowImage);
  assert.ok(following.first.courseImage);
  assert.equal(following.first.images,1);
  assert.ok(mixed.results.some(r=>r.text?.includes('SIMULATED_WINDOW_17')));
  assert.ok(mixed.results.some(r=>r.text?.includes('read chapter-c')));
  assert.deepEqual(simulatedCalls,['get_window_state']);
  // Use the direct workspace-agent entry, which has no teaching task context.
  const standalone=await newSession(), questionKey='fixture_workspace_1000';
  controls.set(questionKey,{queue:[tool('ask_user_question',{questions:[{id:'q1',question:'Which synthetic course?'}]}),done]});
  await ws.turn(standalone,{text:questionKey,access_level:'workspace'});
  const waitFor=async predicate=>{
    for(let n=0;n<300;n++){const result=await predicate();if(result)return result;await delay(20);}
    throw new Error('Standalone question timeout');
  };
  const question=await waitFor(async()=>(await host.interactions.state(standalone,{task_poll:true})).pending_questions[0]);
  const poll=await ws.events(standalone);
  const direct={status:poll.session.status,approvals:poll.pending_approvals.length,
    pendingInEvents:poll.pending_questions?.length??0,pendingInCapabilities:1};
  assert.equal(question.questions[0].id,'q1');
  // A scripted answer tests only the missing transport step, never user input.
  await host.interactions.answer(standalone,question.id,{answers:[{id:'q1',selected:[],custom:'synthetic course'}]});
  await waitFor(async()=>(await ws.events(standalone)).session.status==='idle');
  direct.afterAnswer=(await ws.events(standalone)).events.findLast(e=>e.type==='turn/end')?.outcome;
  assert.equal(direct.afterAnswer,'completed');
  const readKeys=calls.filter(c=>c.name==='read_source').map(c=>c.arguments.key);
  const view={mode,decisions,simulatedCalls,driverOpened,driverClosed,blockedCalls,owner:owner.last,other:other.first,after:after.first,
    simultaneous:loadResult(concurrent),inNextTurn:again.first.desktop,workspaceOnly:loadResult(restricted),
    reacquired:reclaimed.last.desktop,afterCancel:recovered.last.desktop,
    direct,readKeys,recordCounts:observations,notesSaved:entries.length,recordResults:notes.results.map(r=>r.text?.slice(0,120))};
  console.log(JSON.stringify(view,null,2));
  assert.ok(driverOpened>0);
  assert.equal(blockedCalls,0);
  assert.equal(owner.last.desktop,true);
  assert.ok(other.first.teaching && !other.first.exec && !other.first.terminal);
  {
    assert.equal(owner.last.toolGuidance,true);
    assert.equal(other.first.toolGuidance,false);
    assert.equal(other.first.desktop,false); assert.equal(after.first.desktop,false);
    assert.equal(other.first.guidance,false); assert.equal(after.first.guidance,false);
    assert.equal(loadResult(concurrent),'busy');
    assert.equal(again.first.desktop,false);
    assert.equal(loadResult(restricted),'unavailable');
    assert.equal(reclaimed.last.desktop,true);
    assert.equal(recovered.last.desktop,true);
    assert.equal(decisions.filter(d=>d.choice==='accept').length,5);
    assert.equal(driverOpened,5); assert.equal(driverClosed,driverOpened);
    assert.deepEqual(observations,[0,1,1]); assert.equal(entries.length,1);
    assert.deepEqual(readKeys,['chapter-a','chapter-b','chapter-c']);
  }
  await host.ctx.fiber.dispose();
  host=await startHost();
  ws=host.workspaces;
  const restored=await run(mixedSession,'fixture_restored_1100',[done]);
  assert.deepEqual({...restored.first,id:following.first.id},following.first);
  // The course attachment precedes both native results. Offloading in simple
  // chronological order would lose the student's image, not the stale window.
  const budgetSession=await newSession();
  const budget=await run(budgetSession,'fixture_budget_1200',[
    computer,tool(dummy,syntheticArgs,'first'),tool(dummy,syntheticArgs,'second'),done],
    [],'full',false,'accept',['data:image/png;base64,'+courseImage]);
  console.log(JSON.stringify({budget:budget.last}));
  assert.equal(budget.last.images,2);
  assert.ok(budget.last.courseImage && budget.last.newerWindow && !budget.last.windowImage);
  assert.deepEqual(simulatedCalls,['get_window_state','get_window_state','get_window_state']);
  await host.ctx.fiber.dispose();
  host=await startHost();
  ws=host.workspaces;
  const replay=await run(budgetSession,'fixture_restored_budget_1300',[done],[],'workspace');
  assert.equal(replay.first.images,1);
  assert.ok(replay.first.courseImage && !replay.first.newerWindow && !replay.first.windowImage);
  assert.ok(!replay.first.snapshotId && !replay.first.windowText && !replay.first.windowArgs);
  assert.equal(driverOpened,6);
  assert.equal(driverOpened,driverClosed);
  assert.equal(blockedCalls,0);
} finally {
  await host?.ctx.fiber.dispose();
  const actual=await realpath(tmp);
  assert.equal(actual,tmp);assert.equal(dirname(actual),parent);assert.match(basename(actual),/^deepsteam-agent-audit-[A-Za-z0-9_-]+$/);
  await rm(actual,{recursive:true,force:true});
}
