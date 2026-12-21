// Mount the active native build in memory. Only the network, shell, unrelated
// UI providers and timers are replaced. No model, server, or desktop is started.
'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync,readdirSync}=require('node:fs');
const {resolve,join}=require('node:path');
const {createRequire}=require('node:module');
const {setImmediate:tick}=require('node:timers/promises');
const {runInNewContext}=require('node:vm');
const install=resolve(__dirname,'..');
const native=resolve(install,require('../runtime/native-frontend.json').root);
const frontend=createRequire(join(native,'package.json'));
const {JSDOM}=frontend('jsdom');
const dom=new JSDOM('<!doctype html><html lang="en"><body></body></html>',{
  url:'https://workspace.invalid/',pretendToBeVisual:true
});
globalThis.window=dom.window;
globalThis.document=window.document;
globalThis.IS_REACT_ACT_ENVIRONMENT=true;
const React=frontend('react');
const jsx=frontend('react/jsx-runtime');
const {createRoot}=frontend('react-dom/client');
const h=React.createElement;
test.after(()=>dom.window.close());

const chunks=join(native,'.next-contest','static','chunks');
function chunk(dir,pattern) {
  const files=readdirSync(dir).filter(f=>pattern.test(f));
  assert.equal(files.length,1,'Expected one active chunk matching '+pattern);
  return readFileSync(join(dir,files[0]),'utf8');
}
const page=chunk(join(chunks,'app','(workspace)','workspace-agent'),/^page-[\da-f]+\.js$/);
const shared=chunk(chunks,/^2516-[\da-f]+\.js$/);
const work={id:'ws',title:'Synthetic workspace',path:'fixture-folder'};
const session={id:'s1',status:'idle',title:'Saved example',workspace_id:work.id,cwd:work.path};
const model={provider_id:'fixture',model:'offline'};
const act=fn=>React.act(async()=>{fn();await tick();});
const click=el=>act(()=>el.click());
function write(el,text){
  return act(()=>{
    Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set.call(el,text);
    el.dispatchEvent(new window.Event('input',{bubbles:true}));
  });
}

async function mount(t,{sharedFirst=false,compact=false,migrated=false,question=false,access='workspace',save,run='fixture-run',multiple=false}={}){
  const workspace=migrated?{...work,status:'migrated',read_only:true,migrated_to:'new-folder',migrated_workspace_id:'native-x',archived:migrated==='archived'}:work;
  const available=workspace.archived||multiple?[workspace,{id:'ws2',native_workspace_id:'native-x',title:'New workspace',path:'new-folder'}]:[workspace];
  const alternate={...session,id:'s3',title:'Alternative session'};
  const nextSession={...session,id:'s2',workspace_id:'ws2',cwd:'new-folder'};
  const config={access}, turns=[], requests=[],errors=[], timers=new Map();
  const api={
    OM:()=> 'https://workspace.invalid',
    RL:body=>({method:'POST',body:JSON.stringify(body)}),
    async O1(path,options={}){
      const method=options.method||'GET', body=options.body&&JSON.parse(options.body);
      requests.push([method,path,body]);
      if(path==='/harness/workspace-access'){
        if(config.access===null)throw Error('Access settings unavailable');
        if(method==='POST'){
          if(save)await save();
          config.access=body.default_access;
        }
        return {default_access:config.access,locked:false};
      }
      if(path==='/harness/workspaces'&&method==='GET')return {workspaces:available};
      if(path==='/harness/workspaces/ws/sessions'&&method==='GET')return {sessions:multiple?[session,alternate]:[session]};
      if(path.startsWith('/harness/sessions/s3/events?after_seq='))return {
        events:[],session:alternate,pending_approvals:[],next_seq:0};
      if(path==='/harness/sessions/s3/capabilities-state?poll=1')return {
        session_id:'s3',plan:{active:false,readonly:true},workspace_changes:[],deliverables:[],pending_questions:[]};
      if(path==='/harness/workspaces/ws2/sessions'&&method==='GET')return {sessions:[nextSession]};
      if(path.startsWith('/harness/sessions/s2/events?after_seq='))return {
        events:[{seq:1,type:'user/message',text:'Message in new location'}],session:nextSession,pending_approvals:[],next_seq:1};
      if(path==='/harness/sessions/s2/capabilities-state?poll=1')return {
        session_id:'s2',plan:{active:false,readonly:true},workspace_changes:[],deliverables:[],pending_questions:[]};
      if(path.startsWith('/harness/sessions/s1/events?after_seq='))return {
        events:[{seq:1,type:'user/message',text:'Offline example message'}],session,pending_approvals:[],next_seq:1};
      if(path==='/harness/sessions/s1/capabilities-state?poll=1')return {
        session_id:'s1',plan:{active:false,readonly:true},workspace_changes:[],deliverables:[],
        pending_questions:question?[{id:'question_1',status:'open',session_id:'s1',questions:[
          {id:'q1',question:'Select the export format',options:[{label:'Plain text'},{label:'PDF'}]}
        ]}]:[]};
      if(path==='/harness/jobs'&&method==='GET')return {jobs:[
        {id:'example_job',session_id:'s1',status:'running',label:'Fixture job',can_cancel:false}
      ]};
      if(path==='/harness/sessions/s1/turn'&&method==='POST'){
        turns.push(body);return {status:multiple?'idle':'running',run_id:run,access_level:body.access_level};
      }
      if(path==='/harness/sessions/s1/cancel'&&method==='POST')return {status:'cancelling'};
      if(path==='/harness/sessions/s1/questions/question_1'&&method==='POST'){
        question=false;
        return {session_id:'s1',accepted:true,question_id:'question_1',cancelled:!!body.cancel};
      }
      errors.push([method,path]);throw Error('Unexpected route '+method+' '+path);
    }
  };
  const children=props=>props.children;
  const mocks={
    12115:React,95155:jsx,75927:api,
    12246:{S:()=>{},r:value=>value}, 98500:'a', 33210:{A:()=>null},
    78606:{A:()=>null},9114:{A:()=>null},
    98997:{Gh:children,zY:({action})=>action,K0:name=>name},
    10563:{q0:()=>false,ub:v=>v},3811:{},76242:{z:v=>v},80295:{L:()=>null},
    95621:{l:()=>null},49498:{a:()=>[model,()=>{}]},72547:{C:children},
    87349:{l:({open,title,children,footer})=>open?h('div',{role:'dialog'},title,children,footer):null},
    90823:{},52994:{_:()=>()=>{}}
  };
  const set=(fn,ms)=>{timers.set(fn,ms);return fn;};
  const clear=fn=>timers.delete(fn);
  function blocked(){errors.push('network');throw Error('External fetch disabled');}
  const ctx={self:{},window,document,Error,console,AbortController,AbortSignal,URL,
    fetch:blocked,setTimeout:set,clearTimeout:clear,setInterval:set,clearInterval:clear};
  const factories={},cache={};
  function load(source){
    runInNewContext(source,ctx);
    const bundle=ctx.self.webpackChunk_N_E.at(-1)[1];
    Object.assign(factories,bundle);
    return bundle;
  }
  function req(id){
    if(Object.hasOwn(mocks,id))return mocks[id];
    if(!cache[id]){
      assert.ok(factories[id],'Missing dependency '+id);
      const mod=cache[id]={exports:{}};
      factories[id](mod,mod.exports,req);
    }
    return cache[id].exports;
  }
  req.n=value=>()=>value;
  req.d=(exports,keys)=>{for(const [name,get] of Object.entries(keys))Object.defineProperty(exports,name,{get});};
  const first=load(sharedFirst?shared:page);
  const Access=req(92671).O;
  const transport=req(95836).G;
  const second=load(sharedFirst?page:shared);
  assert.equal(req(92671).O,Access);
  assert.equal(req(95836).G,transport);
  assert.ok(first[95836]&&second[95836]);
  const Page=req(17630).HarnessWorkspaceAgent;
  const container=document.createElement('div');
  document.body.append(container);
  const root=createRoot(container);
  t.after(async()=>{
    await React.act(async()=>root.unmount());
    container.remove();
    assert.deepEqual(errors,[]);
    assert.equal(timers.size,0,'all polling timers should stop on unmount');
    if(compact)assert.equal(ctx.__deepSteamAccessViews.size,0);
  });
  const element=compact?h(Access,{compact:true}):h(Page);
  await act(()=>root.render(element));
  const find=selector=>container.querySelector(selector);
  const button=text=>[...container.querySelectorAll('button')].find(b=>b.textContent===text);
  const input=find('#workspace-agent-prompt');
  const send=()=>act(()=>input.form.dispatchEvent(new window.Event('submit',{bubbles:true,cancelable:true})));
  return {container,find,button,turns,requests,config,input,send,ctx};
}

for(const sharedFirst of [false,true]){
  const order=sharedFirst?'chat first':'workspace first';
  test('real composer reloads visible workspace access before sending, '+order,async t=>{
    const ui=await mount(t,{sharedFirst});
    assert.match(ui.container.textContent,/Offline example message/);
    assert.equal(ui.find('[role=radio][aria-checked=true]').textContent,'Workspace only');
    assert.equal(ui.input.disabled,false);
    await write(ui.input,'Summarize these files');
    await ui.send();
    assert.deepEqual(ui.turns,[{text:'Summarize these files',access_level:'workspace',llm_selection:model}]);
    assert.equal(ui.input.value,'');
    assert.equal(ui.input.disabled,true);
    assert.ok(ui.requests.filter(([,path])=>path==='/harness/workspace-access').length>=2);
    await click(ui.button('Stop'));
    assert.deepEqual(ui.requests.at(-1),['POST','/harness/sessions/s1/cancel',{run_id:'fixture-run'}]);
  });
  test('changed access and oversized tasks never leave the composer, '+order,async t=>{
    const ui=await mount(t,{sharedFirst});
    ui.config.access='full';
    await write(ui.input,'Keep this draft');
    await ui.send();
    assert.equal(ui.input.value,'Keep this draft');
    assert.equal(ui.turns.length,0);
    assert.match(ui.find('[role=alert]').textContent,/access|setting/i);
    assert.equal(ui.find('[role=radio][aria-checked=true]').textContent,'Full computer');
    const text='a'.repeat(23999)+'😀';
    assert.equal(text.length,24001);
    assert.ok(ui.input.maxLength<0||ui.input.maxLength>=24001);
    await write(ui.input,text);
    assert.ok([...ui.container.querySelectorAll('[role=alert]')].some(item=>/24001.*24,?000/.test(item.textContent)));
    await ui.send();
    assert.equal(ui.turns.length,0);
    assert.equal(ui.input.value,text);
    assert.match(ui.find('[role=alert]').textContent,/24,?000|split the task/i);
  });
  test('real page shows interaction cards and active jobs, '+order,async t=>{
    const ui=await mount(t,{sharedFirst,question:true});
    assert.match(ui.find('[data-deepsteam-interactions=s1]').textContent,/Select the export format/);
    assert.equal(ui.button('Send answer').disabled,true);
    assert.equal(ui.find('input:checked'),null);
    const jobs=ui.find('[data-deepsteam-jobs=toggle]');
    assert.match(jobs.getAttribute('aria-label'),/1 active/);
    assert.ok(ui.requests.every(([method])=>method==='GET'));
    await click(ui.find('input[type=radio]'));
    await click(ui.button('Send answer'));
    assert.deepEqual(ui.requests.filter(([method])=>method==='POST'),[
      ['POST','/harness/sessions/s1/questions/question_1',{answers:[{id:'q1',selected:['Plain text']}]}]
    ]);
    assert.doesNotMatch(ui.container.textContent,/Select the export format/);
    await click(jobs);
    assert.match(ui.find('[role=dialog]').textContent,/Fixture job/);
  });
  test('migrated history is readable and cannot receive a new task, '+order,async t=>{
    const ui=await mount(t,{sharedFirst,migrated:true});
    assert.match(ui.container.textContent,/Offline example message/);
    assert.match(ui.container.textContent,/moved|migrat|read.only/i);
    assert.equal(ui.find('[data-deepsteam-interactions]'),null);
    assert.ok(!ui.input||ui.input.disabled);
    if(ui.input){
      await write(ui.input,'Do not send');
      await ui.send();
    }
    assert.equal(ui.turns.length,0);
    assert.ok(!ui.find('[aria-label="New agent session"]')||ui.find('[aria-label="New agent session"]').disabled);
  });
  test('access load failure blocks dispatch, retry restores draft, missing run cannot be stopped, '+order,async t=>{
    const ui=await mount(t,{sharedFirst,access:null,run:null});
    const text='a'.repeat(24000);
    await write(ui.input,text);
    await ui.send();
    assert.equal(ui.turns.length,0);
    assert.equal(ui.input.value,text);
    ui.config.access='workspace';
    await click(ui.button('Retry access settings'));
    assert.equal(ui.input.value,text);
    await ui.send();
    assert.equal(ui.turns.length,1);
    assert.equal(ui.turns[0].text.length,24000);
    assert.equal(ui.button('Stop').disabled,true);
    assert.ok(ui.requests.every(([,path])=>!path.endsWith('/cancel')));
  });
  test('archived migration opens old transcript read-only then returns to the new folder, '+order,async t=>{
    const ui=await mount(t,{sharedFirst,migrated:'archived'});
    assert.match(ui.container.textContent,/Message in new location/);
    assert.equal(ui.button('Restore workspace'),undefined);
    await click(ui.button('View previous sessions'));
    assert.match(ui.container.textContent,/Offline example message/);
    assert.doesNotMatch(ui.container.textContent,/Message in new location/);
    assert.equal(ui.input.disabled,true);
    assert.equal(ui.find('[data-deepsteam-interactions]'),null);
    await click(ui.button('Open new location'));
    assert.match(ui.container.textContent,/Message in new location/);
    assert.doesNotMatch(ui.container.textContent,/Offline example message/);
    assert.equal(ui.input.disabled,false);
    assert.ok(ui.find('[data-deepsteam-interactions=s2]'));
    assert.ok(ui.requests.every(([method])=>method==='GET'));
  });
  test('unsent drafts stay in their original sessions across workspace switches, '+order,async t=>{
    const ui=await mount(t,{sharedFirst,multiple:true});
    const workspace=label=>[...ui.container.querySelectorAll('button strong')].find(el=>el.textContent===label).closest('button');
    await write(ui.input,'First workspace draft');
    await click(ui.button('Alternative session'));
    assert.ok(ui.find('[data-deepsteam-interactions=s3]'));
    assert.equal(ui.input.value,'');
    await write(ui.input,'Same workspace, another session');
    await click(workspace('New workspace'));
    assert.ok(ui.find('[data-deepsteam-interactions=s2]'));
    assert.equal(ui.input.value,'');
    await write(ui.input,'Second workspace draft');
    await click(workspace('Synthetic workspace'));
    assert.ok(ui.find('[data-deepsteam-interactions=s1]'));
    assert.equal(ui.input.value,'First workspace draft');
    await click(ui.button('Alternative session'));
    assert.equal(ui.input.value,'Same workspace, another session');
    await click(workspace('New workspace'));
    assert.equal(ui.input.value,'Second workspace draft');
    assert.equal(ui.turns.length,0);
    await click(workspace('Synthetic workspace'));
    await ui.send();
    assert.deepEqual(ui.turns,[{text:'First workspace draft',access_level:'workspace',llm_selection:model}]);
    assert.equal(ui.input.value,'');
    await click(ui.button('Alternative session'));
    assert.equal(ui.input.value,'Same workspace, another session');
    await click(workspace('New workspace'));
    assert.equal(ui.input.value,'Second workspace draft');
    await click(workspace('Synthetic workspace'));
    assert.equal(ui.input.value,'');
  });
  test('access change waits for save and carries new confirmed level, '+order,async t=>{
    const gate=Promise.withResolvers();
    const ui=await mount(t,{sharedFirst,save:()=>gate.promise});
    await write(ui.input,'Keep me until confirmed');
    await click(ui.button('Full computer'));
    assert.equal(ui.config.access,'workspace');
    await click(ui.button('Allow full access'));
    await ui.send();
    assert.equal(ui.turns.length,0);
    assert.equal(ui.input.value,'Keep me until confirmed');
    await act(()=>gate.resolve());
    assert.equal(ui.config.access,'full');
    assert.equal(ui.find('[role=radio][aria-checked=true]').textContent,'Full computer');
    await ui.send();
    assert.equal(ui.turns.length,1);
    assert.equal(ui.turns[0].access_level,'full');
  });
  test('compact controls preserve explicit full-access confirmation, '+order,async t=>{
    const ui=await mount(t,{sharedFirst,compact:true});
    assert.match(ui.find('[data-deepsteam-jobs=toggle]').getAttribute('aria-label'),/1 active/);
    assert.deepEqual(Array.from(ui.ctx.__deepSteamAccessViews.values()),['workspace']);
    const compact=ui.find('button[aria-label^="Agent access"]');
    assert.match(compact.textContent,/Workspace only/);
    await click(compact);
    assert.equal(ui.config.access,'workspace');
    assert.ok(ui.button('Keep workspace only').hasAttribute('data-autofocus'));
    assert.ok(!ui.button('Allow full access').hasAttribute('data-autofocus'));
    assert.equal(ui.button('Allow full access').type,'button');
    await click(ui.button('Keep workspace only'));
    assert.equal(ui.config.access,'workspace');
    await click(compact);
    await click(ui.button('Allow full access'));
    assert.equal(ui.config.access,'full');
    assert.match(compact.textContent,/Full computer/);
    assert.deepEqual(Array.from(ui.ctx.__deepSteamAccessViews.values()),['full']);
    assert.equal(ui.turns.length,0);
  });
}
