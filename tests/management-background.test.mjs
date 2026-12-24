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
      url:'data:text/javascript,export const CuaDriver={create:()=>globalThis.backgroundFixture.create()}',shortCircuit:true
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


const prefix='cua_driver_native__';
const target={pid:701,window_id:991};
const read={...target,include_screenshot:false,include_accessibility_tree:true};
const windowFields={pid:'integer',window_id:'integer'};
const control={...windowFields,element_token:'string'};
const input={...control,delivery_mode:'string',x:'integer',y:'integer',target:'object'};
const catalog={
  list_windows:{pid:'integer',on_screen_only:'boolean'},
  get_window_state:{...windowFields,include_screenshot:'boolean',include_accessibility_tree:'boolean',screenshot_out_file:'string'},
  click:input,type_text:{...input,text:'string'},set_value:{...control,value:'string'},
  clipboard_read:{},clipboard_write:{text:'string'},get_desktop_state:{},press_key:{key:'string'}
};
const tools=Object.entries(catalog).map(([name,fields])=>({
  name,description:'Simulated '+name,inputSchema:{type:'object',properties:Object.fromEntries(
    Object.entries(fields).map(([k,type])=>[k,k==='delivery_mode'?{type,enum:['foreground','background']}:{type}]))}
}));
const modes=['denied','full','background'];
const labels={
  en:['Keep desktop off','Allow this task','Background window actions only'],
  zh:['不允许','允许本次任务','仅允许后台窗口操作']
};
const expectedTools={
  denied:[],full:Object.keys(catalog).sort(),
  background:['click','get_window_state','list_windows','set_value','type_text']
};
const names=tools=>tools.filter(n=>n.startsWith(prefix)).map(n=>n.slice(prefix.length)).sort();
const step=(name,args,allowed=true)=>({name,args,allowed});
const observe=()=>step('get_window_state',read);
const id=i=>'s'+i.toString(16).padStart(8,'0');
const ofRow=(i,row=4)=>({...target,element_token:id(i)+':'+row});
const click=(i,overrides={},allowed=true)=>step('click',{...ofRow(i),delivery_mode:'background',...overrides},allowed);
let sequence=0;
const tool=(name,input)=>({type:'tool_use',id:'offline_'+(++sequence),name,input});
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
  const tmp=await mkdtemp(join(parent,'deepsteam-background-'));
  const profile=join(tmp,'profile'), folder=join(tmp,'workspace');
  const previous={DSH_HOME:process.env.DSH_HOME,USERPROFILE:process.env.USERPROFILE,HOME:process.env.HOME};
  process.env.DSH_HOME=profile;
  process.env.USERPROFILE=process.env.HOME=tmp;
  let host,session,opened=0,closed=0,consent=0;
  const calls=[],queue=[],requests=[];
  let snapshot=0;
  t.after(async ()=>{
    try {
      if (session) await host.workspaces.cancel(session);
      if (host) await host.ctx.fiber.dispose();
    } finally {
      delete globalThis.backgroundFixture;
      for (const [key,value] of Object.entries(previous)) {
        if (value===undefined) delete process.env[key]; else process.env[key]=value;
      }
      const path=await realpath(tmp);
      assert.equal(path,tmp);
      assert.equal(dirname(path),parent);
      assert.match(basename(path),/^deepsteam-background-[a-zA-Z0-9_-]+$/);
      await rm(path,{recursive:true,force:true,maxRetries:4});
    }
  });
  globalThis.backgroundFixture={
    create(){
      assert.equal(++opened,consent);
      return {
        async listToolsJson(){return JSON.stringify({tools});},
        async callTool(name,input,{signal}){
          signal.throwIfAborted();
          const args=JSON.parse(input);
          calls.push({name,args});
          if (name==='get_window_state') {
            assert.deepEqual(args,{...read,tree_format:'both'});
            calls.at(-1).args=read;
            const structuredContent={...target,snapshot_id:id(++snapshot),elements:[
              {element_token:id(snapshot)+':4',role:'button',label:'Test'},{element_token:id(snapshot)+':7',role:'edit'},
              {element_token:id(snapshot)+':8',role:'button',enabled:false}
            ]};
            return {rawJson:JSON.stringify({structuredContent,content:[{type:'text',text:'[4] Test [7] Edit'}]})};
          }
          return {rawJson:JSON.stringify({content:[{type:'text',text:'SIMULATED_ACTION'}]})};
        },
        async shutdown(){closed++;},uniffiDestroy(){}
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
  return async (mode,steps,language='en')=>{
    const start=requests.length,prior=calls.length;
    let asked=0;
    const task='fixture_'+(++sequence);
    queue.push(tool('load_harness_tools',{capability:'computer'}),
      ...steps.map(s=>tool(prefix+s.name,s.args)),{type:'text',text:'FINISHED'});
    const {run_id}=await ws.turn(session,{text:task,access_level:'full',task_context:{task_id:task,
      owner:'fixture',source:'chat',conversation_id:session,native_workspace_id:'offline',
      interaction:{surface:'chat',language,context_ref:task,tools:[]}}});
    for(let n=0;n<500;n++){
      const state=await host.interactions.state(session,{task_poll:true});
      for(const item of state.pending_questions){
        const q=item.questions[0];
        assert.equal(q.id,'desktop_permission');
        assert.equal(opened,closed);
        assert.equal(++asked,1);
        assert.deepEqual(q.options.map(o=>o.label),labels[language]);
        const selection=labels[language][modes.indexOf(mode)];
        if (mode!=='denied') consent++;
        await host.interactions.answer(session,item.id,{answers:[{id:q.id,selected:[selection]}],nonce:item.answer_nonce});
      }
      const snap=await ws.events(session);
      if(snap.session.status==='idle'){
        const events=snap.events.filter(e=>e.run_id===run_id);
        const results=events.filter(e=>e.type==='tool/result');
        assert.equal(events.findLast(e=>e.type==='turn/end')?.outcome,'completed',JSON.stringify(events.slice(-2)));
        assert.equal(queue.length,0);
        assert.equal(opened,closed);
        assert.equal(opened,consent);
        assert.equal(asked,1);
        const loaded=JSON.parse(results[0].text);
        assert.equal(loaded.status,mode==='denied'?'denied':'ready');
        assert.equal(loaded.desktop_mode,mode==='denied'?undefined:mode);
        if (mode==='denied') assert.match(loaded.reason,/did not allow/);
        assert.deepEqual(names(loaded.tools),expectedTools[mode]);
        const turn=requests.slice(start);
        assert.deepEqual(names(turn[0].tools.map(t=>t.name)),[],'new turn must wait for consent');
        for (const body of turn.slice(1))
          assert.deepEqual(names(body.tools.map(t=>t.name)),expectedTools[mode]);
        for (const [i,step] of steps.entries()) if (results[i+1]?.is_error!==!step.allowed)
          t.diagnostic(JSON.stringify({step,result:results[i+1]?.text?.slice(0,300)}));
        assert.deepEqual(calls.slice(prior),steps.filter(s=>s.allowed).map(({name,args})=>({name,args})),
          'only permitted calls may reach the SDK');
        assert.deepEqual(results.slice(1).map(r=>r.is_error),steps.map(s=>!s.allowed));
        return name=>turn[1].tools.find(t=>t.name===prefix+name).input_schema;
      }
      await delay(20);
    }
    throw Error('Timed out waiting for the synthetic desktop session');
  }
}

test('background limits the published tools and the actual SDK calls, with fresh grants every turn',async t=>{
  const run=await fixture(t);
  const schema=await run('background',[
    step('list_windows',{pid:target.pid}),
    step('get_window_state',{...read,include_screenshot:true},false),
    step('get_window_state',{...target},false),
    step('get_window_state',{...read,screenshot_out_file:'not-created.png'},false),
    step('get_desktop_state',{},false),
    step('clipboard_read',{},false),
    step('clipboard_write',{text:'fixture'},false),
    observe(),click(1,{delivery_mode:'foreground'},false),
    observe(),click(2,{x:40,y:55},false),
    observe(),click(3,{element_token:id(3)+':999'},false),
    observe(),click(4,{element_token:id(4)+':8'},false),
    observe(),click(5,{pid:702},false),
    observe(),click(6,{snapshot_id:id(6),element_index:4},false),
    observe(),click(7),click(7,{},false),
    observe(),step('type_text',{...ofRow(8,7),text:'无网络',delivery_mode:'background'}),
    observe(),step('set_value',{...ofRow(9,7),value:'fixture'}),
    observe()
  ]);
  for (const name of ['click','type_text']) {
    const {properties,required,additionalProperties}=schema(name);
    assert.deepEqual(properties.delivery_mode.enum,['background']);
    assert.ok(required.includes('element_token'));
    assert.equal(additionalProperties,false);
    for (const key of ['x','y','target']) assert.ok(!(key in properties));
  }
  assert.deepEqual(schema('get_window_state').properties.include_screenshot.enum,[false]);
  // The previous turn deliberately finished with a fresh, unused snapshot.
  const full=await run('full',[
    click(10,{},false),step('clipboard_read',{}),observe(),click(11,{delivery_mode:'foreground'})
  ]);
  assert.ok(full('click').properties.x);
  assert.deepEqual(full('click').properties.delivery_mode.enum,['foreground','background']);
  await run('denied',[step('clipboard_read',{},false),step('get_window_state',read,false)]);
  await run('background',[
    observe(),step('type_text',{...ofRow(12),text:'button',delivery_mode:'background'},false),
    observe(),step('set_value',{...ofRow(13),value:'button'},false),
    observe(),click(14)
  ],'zh');
});
