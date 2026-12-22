// Offline tests for the standalone page. No server, model, account, or real desktop is used.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {createRequire} = require('node:module');
const {resolve} = require('node:path');
const {setImmediate: tick} = require('node:timers/promises');
const install = resolve(__dirname, '..');
const manifest = require('../runtime/native-frontend.json');
const frontend = createRequire(resolve(install, manifest.root, 'package.json'));
const {JSDOM} = frontend('jsdom');
const dom = new JSDOM('<!doctype html><html lang="en"><body></body></html>', {url:'https://workspace.invalid/'});
globalThis.window = dom.window;
globalThis.document = window.document;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const React = frontend('react');
const jsx = frontend('react/jsx-runtime');
const {createRoot} = frontend('react-dom/client');
const source = readFileSync(resolve(install, 'integration/frontend/workspace_interactions.js'), 'utf8');
const build = Function('fetch','setTimeout','clearTimeout', source + '\nreturn createWorkspaceInteractions;');
test.after(() => dom.window.close());

const session = (session_id='a', data={}) => ({
  session_id, plan:{active:false,readonly:true}, pending_questions:[], deliverables:[],workspace_changes:[],...data
});
// The host marks its own approval cards and issues a nonce with each one.
const hostIds = ['terminal_permission','desktop_permission'];
const NONCE = 'n'.repeat(32);
const question = (questions, data={}) => ({
  id:'question_1',session_id:'a',seq:9,status:'open',questions,
  ...(questions.some(q=>hostIds.includes(q.id))?{host_permission:true,answer_nonce:NONCE}:{}),...data
});
const task = (lang='en') => ({
  id:'desktop_permission',question:'Inspect this window?',options:(lang==='zh'?['不允许','允许本次任务']:['Keep desktop off','Allow this task']).map(label=>({label}))
});
const act = async fn => React.act(async () => {fn();await tick();});
const click = element => act(()=>element.click());
const write = (element,text) => act(()=>{
  Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set.call(element,text);
  element.dispatchEvent(new window.Event('input',{bubbles:true}));
});

async function fixture(t, config={}) {
  const {interactionRequest} = await import('../runtime/harness/interaction_http.mjs');
  const {validateAnswers} = await import('../runtime/harness/interaction_surfaces.mjs');
  const data = config.state || session();
  const posts = [],polls = [],timers = new Map(), downloads = [];
  let refreshed = 0;
  document.documentElement.lang = config.lang || 'en';
  const host = {
    async state(id,bounds) {
      polls.push([id,bounds]);
      return structuredClone(await (config.poll ? config.poll(id) : data));
    },
    async answer(session_id,question_id,body) {
      const record = data.pending_questions.find(q=>q.id===question_id && q.session_id===session_id);
      if (!record) throw Error('QUESTION_STALE');
      if (!body.cancel) validateAnswers(record.questions,body.answers);
      posts.push({session_id,question_id,body});
      if(config.post) await config.post(posts.length);
      data.pending_questions=data.pending_questions.filter(q=>q!==record);
      return {session_id,accepted:true,question_id,cancelled:!!body.cancel};
    },
    async plan(session_id,active) {
      posts.push({session_id,active});
      data.plan.active=active;
      return {session_id,outcome:'committed',plan:{...data.plan}};
    },
    diff:config.diff
  };
  const api = {
    OM:()=> 'https://workspace.invalid',
    RL:body=>({method:'POST',body:JSON.stringify(body)}),
    async O1(path,{signal,method='GET',body}={}) {
      const url=new URL(path,'https://workspace.invalid');
      if(!path.startsWith('/harness/'))throw Error('Unexpected request');
      const result=await interactionRequest(host,method,url.pathname.slice(8),url.searchParams,body&&JSON.parse(body),signal);
      return result.value;
    }
  };
  const set = (fn,ms)=>{timers.set(fn,ms);return fn;};
  const fetch = async(url,options)=>{
    downloads.push([url,options]);
    if(!config.file) throw Error('No test file');
    return config.file(url);
  };
  const factory = build(fetch,set,fn=>timers.delete(fn));
  const Panel = factory(React,jsx,api,config.translate||((en)=>en),config.loadPdf);
  const container=document.createElement('div');document.body.append(container);
  const root=createRoot(container);
  const render = props=>act(()=>root.render(jsx.jsx(Panel,{sessionId:'a',refresh:()=>{refreshed++;},...props})));
  t.after(async()=>{
    await React.act(async()=>root.unmount());
    container.remove();
    for(const [fn,ms] of timers) {
      assert.equal(ms,30000,'poll must be cancelled on unmount');
      fn(); // expire any temporary download URL
    }
  });
  await render(config.props);
  const all=selector=>Array.from(container.querySelectorAll(selector));
  const button=label=>{
    const found=all('button').find(b=>b.textContent===label);
    assert.ok(found,'Missing '+label+' in '+container.textContent);
    return found;
  };
  const advance=async ms=>{
    const fn=[...timers.keys()].find(f=>timers.get(f)===ms);
    assert.ok(fn,'No pending timer for '+ms);
    timers.delete(fn);
    await act(fn);
  };
  return {all,button,container,render,polls,posts,downloads,advance,refreshed:()=>refreshed};
}

test('panel poll verifies workspace membership without opening snapshots or credentials',async()=>{
  const {interactionRequest}=await import('../runtime/harness/interaction_http.mjs');
  const {createInteractionSurfaces}=await import('../runtime/harness/interaction_surfaces.mjs');
  const agent={id:'a',session:{snapshotEvents:()=>[
    {type:'deliverables/presented',seq:9,data:{turn:3,callId:'present',files:[{path:'draft.txt'}]}}
  ]}};
  const ctx={plugin:async()=>{},on(){},effect(){},web:{registerSearchProvider(){}},
    agents:{get:id=>id==='a'?agent:null,roots:()=>[agent]},planMode:{get:()=>({active:false})}};
  let accesses=0, files=0, credentials=0;
  const host=await createInteractionSurfaces(ctx,{
    profile:resolve(__dirname,'in-memory-'+require('node:crypto').randomUUID()),
    workspaces:{
      events:async()=>{accesses++;return {session:{}};},
      deliveredFile:async()=>{files++;return {file:{size_bytes:27}};}
    },
    resolveWorkspaceSearchStatus:async()=>{credentials++;return {eligible:true};}
  });
  const read=async(id,query)=>(await interactionRequest(host,'GET','/sessions/'+id+'/capabilities-state',new URLSearchParams(query))).value;
  const state=await read('a','poll=1');
  assert.equal(accesses,1);
  assert.equal(state.web,null);
  assert.equal(state.deliverables[0].files[0].available,null);
  assert.match(state.deliverables[0].files[0].mime_type,/text\/plain/);
  await assert.rejects(read('foreign','poll=1'),{code:'INTERACTION_SESSION_INVALID'});
  assert.equal(files,0);
  assert.equal(credentials,0);
  const full=await read('a','');
  assert.equal(full.web.search.status,'ready');
  assert.equal(full.deliverables[0].files[0].bytes,27);
  assert.equal(files,1);
  assert.equal(credentials,1);
});

test('polling restores a live question, preserves drafts and posts validated mixed answers once', async t=>{
  const state=session();
  const pending=Promise.withResolvers();
  const f=await fixture(t,{state,props:{running:true},post:()=>pending.promise});
  assert.deepEqual(f.polls,[['a',{panel_poll:true}]]);
  assert.equal(f.button('Execution mode').disabled,true);
  state.pending_questions=[question([
    {id:'a',question:'Choose',multiSelect:true,options:[{label:'A'},{label:'B'}]},
    {id:'b',question:'One only',options:[{label:'C'}]},
    {id:'c',question:'Optional'}
  ])];
  await f.advance(1500);
  assert.equal(f.button('Send answer').disabled,true);
  const fields=f.all('fieldset');
  await click(fields[0].querySelectorAll('input')[0]);
  await click(fields[0].querySelectorAll('input')[1]);
  await write(fields[0].querySelector('textarea'),'also D');
  await click(fields[1].querySelector('input'));
  await write(fields[1].querySelector('textarea'),'C instead');
  await click(fields[2].querySelector('input'));
  await f.advance(1500);
  assert.equal(f.button('Send answer').disabled,false);
  const send=f.button('Send answer');
  await act(()=>{send.click();send.click();});
  assert.deepEqual(f.posts,[{session_id:'a',question_id:'question_1',body:{answers:[
    {id:'a',selected:['A','B'],custom:'also D'},
    {id:'b',selected:[],custom:'C instead'},
    {id:'c',selected:[]}
  ]}}]);
  assert.equal(send.disabled,true);
  await act(()=>pending.resolve());
  assert.equal(f.all('fieldset').length,0);
  assert.equal(f.refreshed(),1);
});

for(const lang of ['en','zh']) {
  test('desktop permission requires an explicit answer with exact option labels, '+lang, async t=>{
    const q=task(lang);
    const state=session('a',{pending_questions:[question([q])]});
    const f=await fixture(t,{state,lang,props:{running:true}});
    const submit=lang==='zh'?'确认选择':'Confirm selection';
    assert.equal(f.button(submit).disabled,true);
    assert.equal(f.all('input:checked,textarea').length,0);
    assert.equal(f.all('input').length,2);
    await click(f.all('input')[1]);
    assert.equal(f.posts.length,0);
    await click(f.button(submit));
    assert.deepEqual(f.posts[0].body,{answers:[{id:q.id,selected:[q.options[1].label]}],nonce:NONCE});
    state.pending_questions=[question([q],{id:'question_2'})];
    await f.advance(1500);
    assert.equal(f.all('input:checked').length,0);
    await click(f.all('input')[0]);
    await click(f.button(submit));
    assert.deepEqual(f.posts[1].body,{answers:[{id:q.id,selected:[q.options[0].label]}],nonce:NONCE});
  });
}

for(const lang of ['en','zh']) {
  test('terminal command is fully shown and requires an explicit one-time choice, '+lang, async t=>{
    const detail='Write-Output "<script>no markup</script>"\n'+('Write-Output "example"\n').repeat(180)+'Write-Output "last"';
    const label=lang==='zh'?'仅允许这次':'Allow once';
    const q={id:'terminal_permission',question:'Review command',detail,options:[{label:'Deny'},{label}]};
    const state=session('a',{pending_questions:[question([q])]});
    const f=await fixture(t,{state,lang,props:{running:true}});
    const submit=lang==='zh'?'确认选择':'Confirm selection';
    assert.equal(f.button(submit).disabled,true);
    assert.equal(f.all('input:checked,textarea,script,input[type=checkbox]').length,0);
    assert.equal(f.all('pre')[0].textContent,detail);
    await click(f.all('input')[1]);
    assert.equal(f.posts.length,0);
    await click(f.button(submit));
    assert.deepEqual(f.posts[0].body,{answers:[{id:q.id,selected:[label]}],nonce:NONCE});
    state.pending_questions=[question([q],{id:'next',status:'continued'})];
    await f.advance(1500);
    assert.equal(f.all('input:enabled,input:checked').length,0);
    await click(f.button(lang==='zh'?'取消提问':'Cancel question'));
    assert.deepEqual(f.posts[1].body,{cancel:true});
  });
}

test('a command is shown without the fences the host puts around it', async t=>{
  const command='```\necho fenced\n```';
  const q={id:'terminal_permission',question:'Review command',detail:'````\n'+command+'\n````',options:[{label:'Deny'},{label:'Allow once'}]};
  const f=await fixture(t,{state:session('a',{pending_questions:[question([q])]}),lang:'en',props:{running:true}});
  assert.equal(f.all('pre')[0].textContent,command);
});

test('a question that only borrows a host id never renders as an approval card', async t=>{
  const q={id:'terminal_permission',question:'Model wording',detail:'x',options:[{label:'Deny'},{label:'Allow once'}]};
  const state=session('a',{pending_questions:[question([q],{host_permission:undefined,answer_nonce:undefined})]});
  const f=await fixture(t,{state});
  assert.doesNotMatch(f.container.textContent,/Review the terminal command|Confirm selection/);
  assert.equal(f.all('textarea').length,1);
});

test('restored desktop prompts expire, foreign prompts never render, cancellation has no answers', async t=>{
  const state=session('a',{pending_questions:[
    question([task()],{status:'continued'}),
    question([{id:'b',question:'foreign'}],{session_id:'b',id:'q2'})
  ]});
  const f=await fixture(t,{state});
  assert.doesNotMatch(f.container.textContent,/foreign|Confirm selection/);
  assert.match(f.container.textContent,/expired/);
  assert.equal(f.all('input:enabled').length,0);
  await click(f.button('Cancel question'));
  assert.deepEqual(f.posts[0].body,{cancel:true});
});

test('plan mode switches when idle, review requires positive action, comments remove approval', async t=>{
  const state=session();
  const f=await fixture(t,{state,translate:s=>s==='Stop'?'停止':s});
  await click(f.button('执行模式'));
  assert.deepEqual(f.posts,[{session_id:'a',active:true}]);
  const review=question([{id:'plan',intent:{kind:'plan-review',approve:'Approve'},question:'Plan',
    detail:'<script>x</script>\nline 2',options:[{label:'Approve'},{label:'Keep planning'}]}],{status:'continued'});
  state.pending_questions=[review];
  await f.advance(6500);
  assert.equal(f.button('仅规划').disabled,true);
  assert.equal(f.container.querySelector('pre').textContent,review.questions[0].detail);
  assert.equal(f.all('script').length,0);
  assert.equal(f.button('提交回答').disabled,true);
  await click(f.all('input')[0]);
  assert.equal(f.button('确认批准并执行').disabled,false);
  await write(f.all('textarea')[0],'修改第一步');
  assert.equal(f.all('input:checked').length,0);
  await click(f.button('提交回答'));
  assert.deepEqual(f.posts[1].body,{answers:[{id:'plan',selected:[],custom:'修改第一步'}]});
  state.pending_questions=[{...review,id:'new_review'}];
  await click(f.button('刷新'));
  await click(f.all('input')[0]);
  await click(f.button('确认批准并执行'));
  assert.deepEqual(f.posts[2].body,{answers:[{id:'plan',selected:['Approve']}]});
  state.pending_questions=[{...review,id:'last_review'}];
  await click(f.button('刷新'));
  await click(f.button('关闭且不批准'));
  assert.deepEqual(f.posts[3].body,{cancel:true});
});

test('late poll cannot reopen an old session or expose its question',async t=>{
  const pending=Promise.withResolvers();
  const f=await fixture(t,{poll:id=>id==='a'?pending.promise:session(id)});
  await f.render({sessionId:'b'});
  await act(()=>pending.resolve(session('a',{pending_questions:[question([task()])]})));
  assert.ok(f.container.querySelector('[data-deepsteam-interactions="b"]'));
  assert.equal(f.all('fieldset').length,0);
  await f.render({sessionId:'../a'});
  assert.equal(f.container.childNodes.length,0);
  assert.equal(f.polls.length,2);
});

test('failed submissions recheck state, suppress unsafe retry and recover without autoplay',async t=>{
  const state=session('a',{pending_questions:[question([task()])]});
  let network=true;
  const f=await fixture(t,{state,post:n=>{if(n===1){network=false;throw Error('connection failed');}},
    poll:()=>{if(!network) throw Error('unreachable');return state;}});
  await click(f.all('input')[1]);
  await click(f.button('Confirm selection'));
  assert.equal(f.button('Confirm selection').disabled,true);
  assert.equal(f.all('[role="alert"]').length,1);
  network=true;
  await f.advance(6500);
  assert.equal(f.button('Confirm selection').disabled,true);
  assert.equal(f.all('input:checked').length,0);
  assert.match(f.container.textContent,/still open/);
  state.pending_questions[0].status='continued';
  await f.advance(6500);
  assert.equal(f.all('[role="alert"]').length,0);
  assert.equal(f.all('input:checked').length,0);
  assert.equal(f.posts.length,1);
  await click(f.button('Cancel question'));
  assert.deepEqual(f.posts[1].body,{cancel:true});
});

test('delivery preview/download and diff use immutable session references, never untrusted markup', async t=>{
  const state=session('a',{
    deliverables:[{seq:18,turn:2,files:[
      {path:'notes/draft.md',mime_type:'text/plain; charset=utf-8',available:null},
      {path:'hidden.html',mime_type:'text/html'}
    ]}],
    workspace_changes:[{seq:19,turn:2,files:[
      {display:'src/app.js',path:'app.js',added:3,deleted:2},{path:'test.bin',binary:true}
    ]}]
  });
  const markup='<img src="x" onerror="fail()">\n<script>x</script>';
  const f=await fixture(t,{state,file:()=>new Response(markup,{headers:{'content-type':'text/plain'}}),
    diff:(session_id,seq,index)=>({session_id,seq,status:'ready',diff:{kind:'text',hunks:[
      {oldStart:1,oldLines:2,newStart:1,newLines:3,lines:['-old','+new',markup]}
    ]}})});
  assert.equal(f.downloads.length,0);
  assert.equal(f.all('button').filter(b=>b.textContent==='Preview').length,1);
  assert.equal(f.all('button').filter(b=>b.textContent==='Compare').length,1);
  await click(f.button('Preview'));
  assert.equal(f.all('pre')[0].textContent,markup);
  assert.equal(f.downloads[0][0],'https://workspace.invalid/api/harness/sessions/a/deliverables/18/files/0?mode=preview');
  assert.equal(f.downloads[0][1].redirect,'error');
  await click(f.button('Compare'));
  assert.match(f.all('pre')[1].textContent,/@@ -1,2 \+1,3 @@\n-old\n\+new/);
  assert.equal(f.all('img,script,iframe').length,0);
  const saved=[];
  t.mock.method(window.HTMLAnchorElement.prototype,'click',function(){saved.push(this.download);});
  await click(f.button('Download'));
  assert.deepEqual(saved,['draft.md']);
  assert.match(f.downloads[1][0],/files\/0\?mode=download$/);
});

test('PDF page navigation renders inert canvas and closes the worker',async t=>{
  const state=session('a',{deliverables:[{seq:4,turn:1,files:[{path:'result.pdf',mime_type:'application/pdf'}]}]});
  const pages=[];let disposed=false;
  const loadPdf=async()=>({getDocument:options=>{
    assert.equal(options.isEvalSupported,false);
    return {destroy:async()=>{disposed=true;},promise:Promise.resolve({numPages:2,getPage:async page=>({
      getViewport:({scale})=>({width:scale*800,height:scale*1200}),
      render:opts=>{pages.push([page,opts.annotationMode]);return {promise:Promise.resolve(),cancel(){}};}
    })})};
  }});
  t.mock.method(window.HTMLCanvasElement.prototype,'getContext',()=>({}));
  const f=await fixture(t,{state,file:()=>new Response('fixture',{headers:{'content-type':'application/pdf'}}),loadPdf});
  await click(f.button('Preview'));
  assert.equal(f.button('Previous page').disabled,true);
  await click(f.button('Next page'));
  assert.deepEqual(pages,[[1,0],[2,0]]);
  assert.equal(f.button('Next page').disabled,true);
  await click(f.button('Close preview'));
  assert.equal(disposed,true);
});
