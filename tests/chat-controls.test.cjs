'use strict';

// Exercise the shipped webpack provider, reducer and v2 WebSocket transport.
// In-memory React hooks, timers, storage and sockets keep this test offline.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');

const root = path.resolve(__dirname, '..');
const manifest = JSON.parse(fs.readFileSync(path.join(root, 'runtime/native-frontend.json'), 'utf8'));
const chunks = path.resolve(root, manifest.root, '.next-contest/static/chunks');
const source = [
  '210-8a6e97f41f4a2b5a.js',
  '5454-1b9f39c8688a7c9c.js',
  '1790-2267f8e199909983.js',
].map(file => fs.readFileSync(path.join(chunks, file), 'utf8'));

function fixture({uuid=true,storage=new Map(),workspace='ws1'}={}) {
  const sockets = [], timers = new Map(), notifications = [], requests = [], saves = [], reader = [];
  const hooks = [], modules = {}, cache = {};
  let slot = 0, id = 0, reducerState;
  function schedule(fn, delay) {
    timers.set(++id, {fn, delay});
    return id;
  }
  function tick(delay) {
    for (const [key, timer] of [...timers]) {
      if (timer.delay !== delay || !timers.delete(key)) continue;
      timer.fn();
    }
  }
  class Socket {
    readyState = 0;
    events = {};
    frames = [];
    constructor() { sockets.push(this); }
    addEventListener(name, fn) { this.events[name] = fn; }
    open() { this.readyState = 1; this.events.open(); }
    close() { this.readyState = 3; this.events.close(); }
    send(data) { assert.equal(this.readyState, 1); this.frames.push(JSON.parse(data)); }
    receive(data) { this.events.message({data:JSON.stringify({protocol_version:'2.0', ...data})}); }
    stream(type, seq, extra = {}, turn = 'turn1', session = 'chat1') {
      this.receive({type, seq, turn_id:turn, session_id:session, timestamp:123, ...extra});
    }
    ack(accepted = true) {
      const {command_id, type, turn_id} = this.frames.at(-1);
      assert.ok(command_id);
      this.receive({type:'command_ack', command_id, command_type:type, accepted, turn_id});
    }
  }
  const browser = {
    self:{}, WebSocket:Socket, TextEncoder, AbortController, console, setTimeout:schedule,
    clearTimeout:id=>timers.delete(id), crypto:uuid?{
      randomUUID:()=>`00000000-0000-4000-8000-${String(++id).padStart(12,'0')}`,
    }:{},
    CustomEvent:class {}, window:{setTimeout:schedule, dispatchEvent(){}},
  };
  vm.createContext(browser);
  for (const code of source) vm.runInContext(code, browser);
  for (const [, factories] of browser.self.webpackChunk_N_E) Object.assign(modules, factories);

  const sessions = {Ht:async session_id => ({session_id, messages:[], preferences:{}})};
  const models = {VG:()=>null, fT:async (...args)=>{saves.push(args);}};
  const language = {Z7:()=> 'en', _W:()=>false, _7:()=>90};
  const stubs = {
    12115:{
      useRef:value=>hooks[slot++] ??= {current:value},
      useReducer:(reduce, initial)=>{
        reducerState ??= initial;
        return [reducerState, action=>{
          requests.push(action);
          reducerState = reduce(reducerState, action);
        }];
      },
      useCallback:fn=>fn, useMemo:fn=>fn(), useEffect(){}, useLayoutEffect:fn=>fn(),
      createContext:()=>({Provider:{}}),memo:fn=>fn,
    },
    95155:{jsx:(_, props)=>props},
    55672:{jZ:()=> workspace, Iy:p=>p},
    15469:{b:()=> 'submission-'+(++id)},
    90006:{gr:{
      listRaw:(scope,prefix)=>[...storage.entries()]
        .filter(([key])=>key.startsWith(scope+prefix))
        .map(([key,value])=>[key.slice(scope.length),value]),
      readRaw:(scope,key)=>storage.get(scope+key),
      writeRaw:(scope,key,value)=>!!storage.set(scope+key,value),
      removeRaw:(scope,key)=>storage.delete(scope+key),
    }},
    98864:language,
    28492:{yq:p=>p},
    27177:{I:Error},
    67035:{M:value=>String(value??'')},
    43766:{uz:s=>s,vb:s=>s,Us:(s,delta)=>s+delta,Y9:s=>s},
    137:{},40816:{m0:()=>null},24404:{},64233:{Oy:()=>true},
    24452:{wq:()=>false,FF:e=>e.type==='content',rg:()=>new Set()},
    26880:models,
    73228:{VS:()=>({}),w5:()=>null,YV:()=>null},
    40015:{oo:m=>m??null},
    50931:{default:{t:s=>s,language:'en'}},
    50719:{lH:()=>false,yp:()=>null},
    17653:{fS:event=>reader.push(event)},
    69640:{notify:message=>notifications.push(message)},
    3981:sessions,
  };
  function load(moduleId) {
    if (stubs[moduleId]) return stubs[moduleId];
    if (cache[moduleId]) return cache[moduleId];
    const exports = cache[moduleId] = {};
    modules[moduleId]?.({},exports,load);
    return exports;
  }
  load.d = (target, defs)=>{
    for (const [name,get] of Object.entries(defs)) Object.defineProperty(target,name,{get});
  };
  const {Mi:Provider} = load(6773);
  function render() {
    slot = 0;
    return Provider({}).value;
  }
  function start(text = 'question') {
    const result = render().sendMessage(text);
    const socket = sockets.at(-1);
    socket.open();
    tick(200);
    assert.equal(socket.frames.at(-1).type,'start_turn');
    return {socket, result};
  }
  function completed() {
    const {socket} = start();
    socket.stream('session',1);
    socket.stream('content',2,{content:'answer'});
    socket.stream('done',3,{metadata:{status:'completed',user_message_id:10,assistant_message_id:11}});
    return socket;
  }
  render().newSession();
  return {render, start, completed, sockets, tick, requests, notifications, sessions, models, saves, reader, browser,
    path:load(76226).a,cardModule:()=>load(45222)};
}

test('workspace access is frozen before connection, never widened on retry, and sent on regeneration', async ()=>{
  const f=fixture(), levels=f.browser.__deepSteamAccessViews=new Map([[1,'workspace']]);
  const pending=f.render().sendMessage('one');
  levels.set(1,'full');
  const socket=f.sockets.at(-1);
  socket.open(); f.tick(200); await pending;
  assert.equal(socket.frames[0].workspace_access,'workspace');
  socket.receive({type:'protocol_error',error_code:'start_turn_rejected',message:'reject',retryable:true});
  await f.render().resendLastMessage();
  const next=f.sockets.at(-1);
  next.open(); f.tick(200);
  assert.equal(next.frames[0].workspace_access,'workspace');
  const g=fixture();
  g.browser.__deepSteamAccessViews=levels;
  assert.equal(g.completed().frames[0].workspace_access,'full');
  levels.set(2,null);
  g.render().regenerateLastMessage();
  const last=g.sockets.at(-1);
  last.open(); g.tick(200);
  assert.equal(last.frames[0].overrides.workspace_access,'workspace');
});

function rejectStart(socket) {
  socket.receive({type:'protocol_error',error_code:'start_turn_rejected',message:'reject',retryable:true});
}
async function retryDraft(f,level) {
  f.browser.__deepSteamAccessViews=new Map([[1,level]]);
  await f.render().resendLastMessage();
  const socket=f.sockets.at(-1);
  assert.ok(socket);
  socket.open(); f.tick(200);
  assert.equal(socket.frames.length,1);
  return socket;
}

test('failed drafts keep the tightest access through reload and manual retries', async ()=>{
  for(const [initial,second] of [['workspace','full'],['full','workspace'],['full','full']]) {
    const storage=new Map(), first=fixture({storage});
    first.browser.__deepSteamAccessViews=new Map([[1,initial]]);
    const {socket}=first.start('draft');
    rejectStart(socket);
    const next=fixture({storage}), oldTab=fixture({storage});
    const expected=initial==='full'&&second==='full'?'full':'workspace';
    assert.equal(next.render().state.messages[0].requestSnapshot.workspaceAccess,initial);
    const retried=await retryDraft(next,second);
    assert.equal(retried.frames[0].workspace_access,expected);
    assert.equal(retried.frames[0].client_submission_id,socket.frames[0].client_submission_id);
    rejectStart(retried);
    for (const page of [oldTab,fixture({storage})]) {
      const last=await retryDraft(page,'full');
      assert.equal(last.frames[0].workspace_access,expected);
      rejectStart(last);
    }
  }
});

test('draft records without an access receipt never acquire full on restore', async ()=>{
  const storage=new Map(), f=fixture({storage});
  f.browser.__deepSteamAccessViews=new Map([[1,'full']]);
  rejectStart(f.start().socket);
  const [key,value]=[...storage.entries()].find(([key])=>key.includes('failedSubmissions.record.'));
  const row=JSON.parse(value);
  delete row.requestSnapshot.workspaceAccess;
  storage.set(key,JSON.stringify(row));
  const socket=await retryDraft(fixture({storage}),'full');
  assert.equal(socket.frames[0].workspace_access,'workspace');
});

test('pending starts narrow before first send and on reconnect, without widening again', async ()=>{
  for(const beforeFirst of [true,false]) {
    const storage=new Map(),f=fixture({storage});
    const views=f.browser.__deepSteamAccessViews=new Map([[1,'full']]);
    const pending=f.render().sendMessage('draft');
    const s=f.sockets.at(-1);
    if(beforeFirst) views.set(1,'workspace');
    s.open(); f.tick(200); await pending;
    assert.equal(s.frames[0].workspace_access,beforeFirst?'workspace':'full');
    views.set(1,'workspace');
    const next=reconnect(f,s);
    assert.deepEqual(next.frames,[{...s.frames[0],workspace_access:'workspace'}]);
    views.set(1,'full');
    const last=reconnect(f,next);
    assert.deepEqual(last.frames,next.frames);
    rejectStart(last);
    assert.equal((await retryDraft(fixture({storage}),'full')).frames[0].workspace_access,'workspace');
  }
});

test('draft storage follows the explicit workspace even while the URL still names the old one', async ()=>{
  const storage=new Map(),f=fixture({storage});
  rejectStart(f.start('old').socket);
  f.render().newSession({workspaceId:'ws2'});
  assert.equal(f.render().state.messages.length,0);
  rejectStart(f.start('new').socket);
  for(const [workspace,content] of [['ws1','old'],['ws2','new']]) {
    const next=fixture({storage,workspace});
    assert.deepEqual(Array.from(next.render().state.messages,m=>m.content),[content]);
    const retry=await retryDraft(next,'workspace');
    assert.equal(retry.frames[0].workspace_id,workspace);
    assert.equal(retry.frames[0].content,content);
  }
});

test('old misfiled drafts stay intact and never appear in the wrong workspace', ()=>{
  const storage=new Map(), f=fixture({storage});
  rejectStart(f.start('private draft').socket);
  const [key,value]=[...storage.entries()].find(([key])=>key.includes('failedSubmissions.record.'));
  const row=JSON.parse(value);
  for (const workspaceId of ['ws2',null]) {
    row.requestSnapshot.workspaceId=workspaceId;
    const saved=JSON.stringify(row);
    storage.set(key,saved);
    assert.equal(fixture({storage}).render().state.messages.length,0);
    assert.equal(storage.get(key),saved);
  }
});

test('stop before connection retires its retry even if a new turn starts immediately', async ()=>{
  const f = fixture();
  const sent = f.render().sendMessage('first');
  f.render().cancelStreamingTurn();
  assert.equal(f.render().state.submissionFailed,true);
  const {socket, result} = f.start('second');
  assert.equal(await sent,false);
  assert.equal(await result,true);
  assert.equal(f.sockets[0].readyState,3);
  assert.deepEqual(socket.frames.map(x=>x.content),['second']);
});

test('stop after sending waits for the turn ID and for DONE, including a repeated stop', async ()=>{
  const f = fixture(), {socket} = f.start();
  f.render().cancelStreamingTurn();
  assert.equal(f.render().state.isStreaming,true);
  socket.stream('session',1);
  f.render().cancelStreamingTurn();
  assert.deepEqual(socket.frames.map(x=>x.type),['start_turn','cancel_turn']);
  assert.equal(socket.frames.at(-1).turn_id,'turn1');
  socket.ack();
  assert.equal(await f.render().sendMessage('too soon'),false);
  socket.stream('error',2,{metadata:{turn_terminal:true,status:'cancelled'}});
  assert.equal(f.render().state.isStreaming,true);
  socket.stream('done',3,{metadata:{status:'cancelled',user_message_id:10}});
  assert.equal(f.render().state.isStreaming,false);
  assert.equal(f.render().state.sessionId,'chat1');
});

test('a disconnected cancellation resumes and retries the same command ID', async ()=>{
  const f = fixture(), {socket} = f.start();
  socket.stream('session',1);
  socket.stream('content',2,{content:'partial'});
  socket.close();
  f.render().cancelStreamingTurn();
  const retry = f.sockets.at(-1);
  retry.open();
  const command = retry.frames.at(-1);
  assert.equal(command.type,'cancel_turn');
  assert.equal(retry.frames[0].seq,2);
  retry.close();
  f.render().cancelStreamingTurn();
  for (let ms=200;ms<=300;ms++) f.tick(ms);
  const recovered = f.sockets.at(-1);
  recovered.open();
  assert.deepEqual(recovered.frames.at(-1),command);
  recovered.ack();
  recovered.stream('done',3,{metadata:{status:'cancelled',user_message_id:10}});
  assert.equal(f.render().state.messages.at(-1).content,'partial');
  assert.equal(f.render().state.isStreaming,false);
});

test('lost stop acknowledgement allows another attempt while keeping partial output', async ()=>{
  const f = fixture(), {socket} = f.start();
  socket.stream('session',1);
  f.render().cancelStreamingTurn();
  const id = socket.frames.at(-1).command_id;
  f.tick(30000);
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(f.notifications.at(-1),/not confirmed/);
  f.render().cancelStreamingTurn();
  assert.equal(socket.frames.length,3);
  assert.equal(socket.frames.at(-1).command_id,id);
  socket.ack(false);
  await Promise.resolve();
  assert.equal(socket.frames.at(-1).type,'resume_from');
  socket.stream('done',2,{metadata:{status:'completed',user_message_id:10}});
  assert.equal(f.render().state.isStreaming,false);
});

test('previous socket cannot terminate a later turn, yet title updates remain supported', ()=>{
  const f = fixture(), old = f.completed();
  const {socket} = f.start('another');
  socket.stream('session',1,{},'turn2');
  old.stream('session_meta',4,{metadata:{title:'first topic'}});
  old.stream('done',5,{metadata:{status:'failed'}});
  assert.equal(f.render().state.sessionTitle,'first topic');
  assert.equal(f.render().state.isStreaming,true);
  socket.stream('content',2,{content:'new answer'},'turn2');
  assert.equal(f.render().state.messages.at(-1).content,'new answer');
});

test('rejected start clears the transport and resend preserves submission and original model', async ()=>{
  const f = fixture();
  const first = {profile_id:'p1',model_id:'v1'};
  f.render().setLLMSelection(first);
  const {socket} = f.start();
  socket.receive({type:'protocol_error',error_code:'start_turn_rejected',message:'reject',retryable:true});
  assert.equal(f.render().state.submissionFailed,true);
  assert.equal(socket.readyState,3);
  f.render().setLLMSelection({profile_id:'p2',model_id:'v2'});
  await f.render().resendLastMessage();
  const next = f.sockets.at(-1);
  next.open();
  f.tick(200);
  assert.equal(next.frames.length,1);
  assert.equal(next.frames[0].client_submission_id,socket.frames[0].client_submission_id);
  assert.deepEqual(next.frames[0].llm_selection,first);
});

test('regenerate uses the current selector including null, restoring the original on rejection', ()=>{
  for (const model of [null, {profile_id:'p2',model_id:'v2'}]) {
    const f = fixture();
    f.completed();
    const ui = f.render(), original = JSON.stringify(ui.state.messages);
    ui.setLLMSelection(model);
    ui.regenerateLastMessage();
    ui.regenerateLastMessage();
    const socket = f.sockets.at(-1);
    socket.open();
    f.tick(200);
    assert.equal(socket.frames.length,1);
    const {regeneration_request_id,...overrides}=socket.frames[0].overrides;
    assert.match(regeneration_request_id,/^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/);
    assert.deepEqual(overrides,{language:'en',llm_selection:model,target_assistant_id:11,workspace_access:'workspace'});
    socket.receive({type:'protocol_error',error_code:'regenerate_rejected',message:'reject',retryable:true});
    assert.equal(f.render().state.isStreaming,false);
    assert.equal(JSON.stringify(f.render().state.messages),original);
  }
});

test('regenerating a selected older branch targets only its answer and restores it on rejection', async ()=>{
  for(const reject of [true,false]){
    const f = fixture();
    f.sessions.Ht = async session_id=>({session_id,preferences:{selected_branches:{null:1}},
      messages:[{id:1,role:'user',content:'first'},{id:2,role:'assistant',parent_message_id:1,content:'one'},
        {id:3,role:'user',content:'second'},{id:4,role:'assistant',parent_message_id:3,content:'two'}]});
    await f.render().loadSession('fork');
    const ui = f.render(), original = JSON.stringify(ui.state.messages);
    ui.regenerateLastMessage();
    const socket = f.sockets.at(-1);
    socket.open();
    f.tick(200);
    assert.equal(socket.frames[0].overrides.target_assistant_id,2);
    assert.equal(f.render().state.messages.at(-1).parentMessageId,1);
    assert.equal(f.render().state.messages.find(m=>m.id===4).content,'two');
    if(reject){
      socket.receive({type:'protocol_error',error_code:'regenerate_rejected',message:'reject',retryable:true});
      assert.equal(JSON.stringify(f.render().state.messages),original);
    }else{
      socket.stream('session',1,{},'new','fork');
      socket.stream('content',2,{content:'replacement'},'new','fork');
      socket.stream('done',3,{metadata:{status:'completed',user_message_id:1,assistant_message_id:5}},'new','fork');
      const rows = f.render().state.messages;
      assert.equal(rows.find(m=>m.id===5).parentMessageId,1);
      assert.equal(rows.find(m=>m.id===5).content,'replacement');
      assert.equal(rows.filter(m=>m.role==='user').length,2);
      assert.equal(rows.some(m=>m.id===2),false);
      assert.equal(rows.find(m=>m.id===4).content,'two');
    }
  }
});

test('model changes win over an older refresh and late navigation cannot select an old chat', async ()=>{
  const f = fixture();
  f.completed();
  let finish;
  f.sessions.Ht=()=>new Promise(resolve=>{finish=resolve;});
  const request = f.render().loadSession('chat1',{revalidate:true});
  const model = {profile_id:'p2',model_id:'v2'};
  f.render().setLLMSelection(model);
  await new Promise(resolve=>setImmediate(resolve));
  finish({session_id:'chat1',messages:[],preferences:{llm_selection:null}});
  await request;
  assert.deepEqual(f.render().state.llmSelection,model);
  const slow = f.render().loadSession('chat1');
  const draft = f.render().newSession();
  finish({session_id:'chat1',messages:[]});
  await slow;
  assert.equal(f.render().state.sessionKey,draft);
});

test('a waiting reply is submitted once and cannot race a stop', async ()=>{
  const f = fixture(), {socket} = f.start();
  socket.stream('session',1);
  socket.stream('wait_for_input',2);
  const answer = f.render().submitUserReply('yes');
  const repeated = f.render().submitUserReply('yes');
  assert.equal(await f.render().submitUserReply('different'), false);
  assert.deepEqual(socket.frames.map(x=>x.type),['start_turn','submit_user_reply']);
  socket.ack();
  assert.equal(await answer,true);
  assert.equal(await repeated,true);
  f.render().cancelStreamingTurn();
  assert.equal(await f.render().submitUserReply('late answer'),false);
  assert.equal(socket.frames.at(-1).type,'cancel_turn');
});

test('the active server turn is resumed even if the session timestamp is old', async ()=>{
  const f = fixture();
  f.sessions.Ht=async session_id=>({
    session_id,status:'running',updated_at:1,active_turns:[{id:'turn1',status:'running'}],
  });
  await f.render().loadSession('chat1');
  assert.equal(f.render().state.isStreaming,true);
  const socket = f.sockets.at(-1);
  socket.open();
  f.tick(200);
  assert.ok(socket.frames.some(x=>x.turn_id==='turn1' && x.type==='subscribe_turn'));
  f.render().cancelStreamingTurn();
  assert.equal(socket.frames.at(-1).turn_id,'turn1');
  assert.equal(socket.frames.at(-1).type,'cancel_turn');
});

test('a hidden stream updates its own chat without navigating the active reader', ()=>{
  const f = fixture(), {socket} = f.start();
  socket.stream('session',1);
  const draft = f.render().newSession();
  f.render();
  socket.stream('tool_result',2,{metadata:{reader_action:'goto',locator:3}});
  socket.stream('content',3,{content:'background answer'});
  socket.stream('done',4,{metadata:{status:'completed',user_message_id:10,assistant_message_id:11}});
  assert.deepEqual(f.reader.map(x=>x.type),['session']);
  assert.equal(f.render().state.sessionKey,draft);
  assert.equal(f.render().showCachedSession('chat1'),true);
  assert.equal(f.render().state.messages.at(-1).content,'background answer');
});

test('a delayed model save never reverts a newer selection on refresh', async ()=>{
  const f = fixture();
  f.completed();
  let completeSave, completeLoad;
  f.models.fT=()=>new Promise(resolve=>{completeSave=resolve;});
  f.sessions.Ht=()=>new Promise(resolve=>{completeLoad=resolve;});
  const next = {profile_id:'profile',model_id:'model'};
  f.render().setLLMSelection(next);
  await Promise.resolve();
  const request = f.render().loadSession('chat1',{revalidate:true});
  await Promise.resolve();
  completeSave();
  await new Promise(resolve=>setImmediate(resolve));
  completeLoad({session_id:'chat1',preferences:{llm_selection:null},messages:[]});
  await request;
  assert.deepEqual(f.render().state.llmSelection,next);
});

test('new chat, configuration and send in one render use only the new draft', async ()=>{
  const f = fixture();
  f.completed();
  const ui = f.render(), model = {profile_id:'profile',model_id:'model'};
  const draft = ui.newSession({workspaceId:'ws2'});
  ui.configureSession({courseId:'course2'},draft);
  ui.setTools(['web_search']);
  ui.setCapability('chat');
  ui.setKBs(['kb2']);
  ui.setPersonaSelection('teacher');
  ui.setResourceSelection({skills:['math'],mcp:['local']});
  ui.setLLMSelection(model);
  const sent = ui.sendMessage('new question');
  const socket = f.sockets.at(-1);
  socket.open();
  f.tick(200);
  assert.equal(await sent,true);
  const frame = socket.frames[0];
  assert.equal(frame.session_id,null);
  assert.equal(frame.workspace_id,'ws2');
  assert.equal(frame.course_id,'course2');
  assert.equal(frame.capability,'chat');
  assert.deepEqual(frame.tools,['web_search']);
  assert.deepEqual(frame.knowledge_bases,['kb2']);
  assert.deepEqual(frame.skills,['math']);
  assert.deepEqual(frame.mcp,['local']);
  assert.equal(frame.persona,'teacher');
  assert.deepEqual(frame.llm_selection,model);
  assert.equal(f.saves.length,0);
  assert.equal(f.render().state.sessionKey,draft);
  assert.equal(f.render().state.messages[0].content,'new question');
  assert.equal(ui.showCachedSession('chat1'),true);
  assert.equal(f.render().state.messages.at(-1).content,'answer');
});

test('an immediate send after cached or async navigation targets the selected conversation', async ()=>{
  for (const cached of [true,false]) {
    const f = fixture();
    f.completed();
    const ui = f.render();
    ui.newSession();
    f.render();
    if (cached) assert.equal(ui.showCachedSession('chat1'),true);
    else await ui.loadSession('chat1');
    ui.setTools(['web_search']);
    const sent = ui.sendMessage('follow-up');
    const socket = f.sockets.at(-1);
    socket.open();
    f.tick(200);
    assert.equal(await sent,true);
    assert.equal(socket.frames[0].session_id,'chat1');
    assert.deepEqual(socket.frames[0].tools,['web_search']);
  }
});

test('late revalidation merges fresh server data without undoing changed controls', async ()=>{
  const f = fixture();
  f.completed();
  let finish;
  f.sessions.Ht=()=>new Promise(resolve=>{finish=resolve;});
  const ui = f.render();
  const pending = ui.loadSession('chat1',{revalidate:true});
  ui.setTools(['web_search']);
  ui.setKBs(['kb2']);
  ui.setCapability('chat');
  ui.setPersonaSelection('teacher');
  ui.setResourceSelection({skills:['math'],mcp:['local']});
  f.render();
  finish({session_id:'chat1',title:'New title',messages:[],preferences:{
    tools:[],knowledge_bases:['old'],capability:'other',persona:'old',
    skills:[],mcp:[],course_id:'updated',
  }});
  await pending;
  const {state} = f.render();
  assert.equal(state.sessionTitle,'New title');
  assert.equal(state.courseId,'updated');
  assert.deepEqual(state.enabledTools,['web_search']);
  assert.deepEqual(state.knowledgeBases,['kb2']);
  assert.equal(state.activeCapability,'chat');
  assert.equal(state.personaSelection,'teacher');
  assert.deepEqual(state.resourceSelection,{skills:['math'],mcp:['local']});
});

// Exercise the installed chat composer callbacks with the real state adapter.
// Only the async /api/tools loader is stubbed. No HTTP or desktop is needed.
function chatTools(f, read, allowedTools=['exec','web_search']) {
  const text = fs.readFileSync(path.join(chunks,'4471-144e2062475acee8.js'),'utf8');
  const section = (start,end) => {
    const at = text.indexOf(start), stop = text.indexOf(end,at);
    assert.ok(at>=0 && stop>at);
    return text.slice(at,stop);
  };
  const refresh = section('/* DeepSteam optional tool refresh */',';(0,p.useEffect)(()=>{so()},[so])');
  const sync = section('if(null===tQ)return;let e=new Set(ns.allowedTools)','},[ns.allowedTools,U,W.enabledTools,tQ]');
  const select = section('let sc=(0,p.useCallback)(e=>{let t=$.find(t=>t.value===e)',',su=ev.w,sd=(0,p.useCallback)');
  const ui = f.render(), ns = {value:'chat',allowedTools};
  return vm.runInNewContext(`(()=>{
    let tQ=null;
    const tZ=value=>{tQ=value};
    ${refresh};
    ${select};
    return {read:so,switchMode:()=>sc('chat'),send:V,sync:()=>{${sync}}};
  })()`,{
    p:{useCallback:fn=>fn,useRef:current=>({current})},eW:{T:read},ns,$:[ns],
    W:ui.state,U:ui.setTools,G:ui.setCapability,ay(){},al(){},submitOnChatPage:ui.sendMessage,
  });
}

async function toolFrame(f,controls) {
  const sent = controls.send('which tools?');
  const socket = f.sockets.at(-1);
  socket.open();
  f.tick(200);
  assert.equal(await sent,true);
  return socket.frames[0];
}

test('initial settings failure retries, never enabling every tool on a mode switch', async ()=>{
  const f = fixture(), reads = [];
  const controls = chatTools(f,async options=>{reads.push(options.force);throw Error('503');});
  controls.switchMode();
  assert.equal(f.render().state.enabledTools.length,0);
  await controls.read();
  controls.sync();
  assert.deepEqual(reads,[undefined,true]);
  const frame = await toolFrame(f,controls);
  assert.equal(frame.tools,null);
  assert.deepEqual(frame.config._optional_tool_scope,['exec','web_search']);
});

test('failed refresh preserves last choice and sends a restricted backend lookup', async ()=>{
  const f = fixture();
  let available=true;
  const controls = chatTools(f,async ()=>{
    if (!available) throw Error('503');
    return ['web_search','paper_search'];
  });
  await controls.read();
  controls.sync();
  available=false;
  await controls.read({force:true});
  controls.sync();
  assert.deepEqual(f.render().state.enabledTools,['web_search']);
  const frame = await toolFrame(f,controls);
  assert.equal(frame.tools,null);
  assert.deepEqual(frame.config._optional_tool_scope,['web_search']);
});

test('a late older refresh cannot undo explicit OFF even before the next render', async ()=>{
  const f = fixture();
  f.render().setTools(['web_search']);
  let finish;
  const controls = chatTools(f,()=>finish ? Promise.resolve([]) : new Promise(resolve=>{finish=resolve;}));
  const pending = controls.read();
  await controls.read({force:true});
  finish(['web_search']);
  await pending;
  const frame = await toolFrame(f,controls);
  assert.deepEqual(frame.tools,[]);
  assert.equal(frame.config._optional_tool_scope,undefined);
});

test('transient failure recovers on retry and limits enabled tools to this capability', async ()=>{
  const f = fixture();
  let reads=0;
  const controls = chatTools(f,async ()=>{
    if (++reads===1) throw Error('503');
    return ['web_search','paper_search'];
  });
  await controls.read();
  const frame = await toolFrame(f,controls);
  assert.deepEqual(frame.tools,['web_search']);
  assert.equal(frame.config._optional_tool_scope,undefined);
});

function reconnect(f,socket) {
  socket.close();
  for(let delay=200;delay<=300;delay++) f.tick(delay);
  const current = f.sockets.at(-1);
  assert.notEqual(current,socket);
  current.open();
  return current;
}

test('a lost regenerate receipt resumes without reissuing the command, even with a pending Stop', async ()=>{
  const f=fixture();
  f.completed();
  f.sessions.Ht=async session_id=>({session_id,active_turns:[{id:'replacement'}]});
  f.render().regenerateLastMessage();
  const socket=f.sockets.at(-1);
  socket.open();
  f.tick(200);
  assert.equal(socket.frames[0].type,'regenerate');
  f.render().cancelStreamingTurn();
  const resumed=reconnect(f,socket);
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(resumed.frames.map(x=>x.type),['resume_from']);
  assert.equal(resumed.frames[0].turn_id,'replacement');
  const requestId=socket.frames[0].overrides.regeneration_request_id;
  assert.ok(requestId);
  resumed.stream('session',1,{metadata:{regenerate:true,regenerated_from_message_id:10,
    regeneration_request_id:requestId}},'replacement');
  assert.deepEqual(resumed.frames.map(x=>x.type),['resume_from','cancel_turn']);
  resumed.ack();
  resumed.stream('done',2,{metadata:{status:'cancelled',user_message_id:10}},'replacement');
  assert.equal(f.render().state.isStreaming,false);
});

test('unrelated turn on reconnect never receives a Stop from the previous card', async ()=>{
  const f=fixture();
  f.completed();
  f.sessions.Ht=async session_id=>({session_id,active_turns:[{id:'other'}]});
  f.render().regenerateLastMessage();
  const socket=f.sockets.at(-1);
  socket.open();
  f.tick(200);
  f.render().cancelStreamingTurn();
  const resumed=reconnect(f,socket);
  await new Promise(resolve=>setImmediate(resolve));
  resumed.stream('session',1,{metadata:{regenerate:true,regenerated_from_message_id:99,
    regeneration_request_id:socket.frames[0].overrides.regeneration_request_id}},'other');
  assert.deepEqual(resumed.frames.map(x=>x.type),['resume_from']);
  assert.equal(f.render().state.messages.at(-1).content,'answer');
  assert.equal(f.render().state.isStreaming,false);
});

test('a queued Stop cannot target another regeneration of the same question or an untagged receipt', async ()=>{
  for (const echo of ['ffffffff-ffff-4fff-8fff-ffffffffffff',undefined]) {
    const f=fixture();
    f.completed();
    f.sessions.Ht=async session_id=>({session_id,active_turns:[{id:'other'}]});
    f.render().regenerateLastMessage();
    const socket=f.sockets.at(-1);
    socket.open();
    f.tick(200);
    f.render().cancelStreamingTurn();
    const resumed=reconnect(f,socket);
    await new Promise(resolve=>setImmediate(resolve));
    resumed.stream('session',1,{metadata:{regenerate:true,regenerated_from_message_id:10,
      regeneration_request_id:echo}},'other');
    assert.deepEqual(resumed.frames.map(x=>x.type),['resume_from']);
    assert.equal(f.render().state.messages.at(-1).content,'answer');
    assert.equal(f.render().state.isStreaming,false);
  }
});

test('without randomUUID a lost receipt never forwards a queued Stop', async ()=>{
  const f=fixture({uuid:false});
  f.completed();
  f.sessions.Ht=async session_id=>({session_id,active_turns:[{id:'other'}]});
  f.render().regenerateLastMessage();
  const socket=f.sockets.at(-1);
  socket.open();
  f.tick(200);
  assert.equal(socket.frames[0].overrides.regeneration_request_id,undefined);
  f.render().cancelStreamingTurn();
  const resumed=reconnect(f,socket);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(resumed.frames.length,0);
  assert.equal(f.render().state.isStreaming,false);
  assert.equal(f.render().state.messages.at(-1).content,'answer');
});

test('reconnecting before SESSION retries a deduplicated start but never replays a mastery submission', ()=>{
  for (const mastery of [true,false]) {
    const f=fixture();
    f.render().sendMessage('same text',null,null,null,null,mastery?{masteryAnswer:{question_id:'one',text:'yes'}}:{});
    const socket=f.sockets.at(-1);
    socket.open();
    f.tick(200);
    const resumed=reconnect(f,socket);
    if(mastery) {
      assert.equal(socket.frames[0].client_submission_id,undefined);
      assert.equal(resumed.frames.length,0);
      assert.equal(f.render().state.isStreaming,false);
    } else {
      assert.ok(socket.frames[0].client_submission_id);
      assert.deepEqual(resumed.frames,socket.frames);
    }
  }
});

test('a shorter selected answer stays visible alongside a deeper sibling through regeneration and rejection', async ()=>{
  for (const reject of [false,true]) {
    const f=fixture(),saved=[];
    f.sessions.s_=async (...args)=>{saved.push(args)};
    f.sessions.Ht=async session_id=>({session_id,preferences:{selected_branches:{1:2}},
      messages:[
        {id:1,role:'user',content:'question'},
        {id:2,role:'assistant',parent_message_id:1,content:'chosen'},
        {id:3,role:'assistant',parent_message_id:1,content:'other'},
        {id:4,role:'user',parent_message_id:3,content:'follow-up'},
        {id:5,role:'assistant',parent_message_id:4,content:'deep answer'},
      ]});
    const tip=()=>{
      const {messages,selectedBranches}=f.render().state;
      return f.path(messages,selectedBranches).messages.at(-1);
    };
    await f.render().loadSession('fork');
    assert.equal(tip().content,'chosen');
    f.render().regenerateLastMessage();
    const socket=f.sockets.at(-1);
    socket.open();
    f.tick(200);
    assert.ok(tip().id<0);
    if (reject) {
      socket.receive({type:'protocol_error',error_code:'regenerate_rejected',message:'reject',retryable:true});
      assert.equal(tip().content,'chosen');
      assert.equal(f.render().state.selectedBranches[1],2);
      assert.equal(saved.length,0);
    } else {
      socket.stream('session',1,{},'new','fork');
      socket.stream('content',2,{content:'replacement'},'new','fork');
      assert.equal(tip().content,'replacement');
      socket.stream('done',3,{metadata:{status:'completed',user_message_id:1,assistant_message_id:6}},'new','fork');
      assert.equal(tip().id,6);
      f.tick(0);
      assert.equal(saved[0][0],'fork');
      assert.equal(saved[0][1][1],6);
    }
    assert.equal(f.render().state.messages.find(x=>x.id===5).content,'deep answer');
  }
});

function waitingCard(version,call='card') {
  return {tool_call_id:call,waiting_version:version,tool_metadata:{ask_user:{
    questions:[{id:'one',prompt:'Continue?'}],
  }}};
}

test('composer text cannot dismiss or approve terminal and desktop permission cards',async ()=>{
  for (const tool of ['terminal','desktop']) {
    const f=fixture(),{socket}=f.start(), metadata=waitingCard(7);
    const id=tool+'_permission_'+'a'.repeat(32);
    metadata.tool_metadata.ask_user.questions=[{id,prompt:'Continue?',allow_free_text:false}];
    socket.stream('session',1);
    socket.stream('tool_result',2,{metadata});
    const ui=f.render(), count=socket.frames.length;
    const typed=ui.submitUserReply({text:'my next question'});
    assert.equal(socket.frames.length,count);
    assert.equal(await typed,false);
    const chosen=ui.submitUserReply({answers:[{questionId:id,text:'Deny'}],waiting_version:7,waiting_turn_id:'turn1'});
    assert.equal(socket.frames.at(-1).answers[0].questionId,id);
    socket.ack();
    assert.equal(await chosen,true);
  }
});

test('rendered card version is preserved by single, segmented and streamed card renderers', ()=>{
  const f=fixture(),api=f.cardModule();
  const result={type:'tool_result',turn_id:'original',metadata:waitingCard(7)};
  const draft={type:'progress',turn_id:'original',metadata:{
    ask_user_draft:result.metadata.tool_metadata.ask_user,draft_call_id:'card',
  }};
  for (const card of [api.yJ([result]),api.tZ([result])[0].data,api.tZ([draft,result],'',{streaming:true})[0].data]) {
    assert.equal(card.waitingVersion,7);
    assert.equal(card.waitingTurn,'original');
  }
});

test('stale rendered question cannot reply to another pause, and retries retain the original version and command ID', async ()=>{
  const f=fixture(),{socket}=f.start();
  socket.stream('session',1);
  socket.stream('tool_result',2,{metadata:waitingCard(7)});
  const old=f.render();
  const first=old.submitUserReply('yes');
  assert.equal(socket.frames.at(-1).waiting_version,7);
  const resumed=reconnect(f,socket);
  assert.deepEqual(resumed.frames.at(-1),socket.frames.at(-1));
  resumed.ack();
  assert.equal(await first,true);
  resumed.stream('progress',3,{metadata:{ask_user_resolved:true}});
  resumed.stream('tool_result',4,{metadata:waitingCard(9,'next')});
  const ui=f.render(), count=resumed.frames.length;
  assert.equal(await old.submitUserReply('yes'),false);
  assert.equal(await ui.submitUserReply({text:'yes',waiting_version:7,waiting_turn_id:'turn1'}),false);
  assert.equal(await ui.submitUserReply({text:'yes',waiting_version:9,waiting_turn_id:'other'}),false);
  assert.equal(resumed.frames.length,count);
  const reply=ui.submitUserReply('yes');
  assert.equal(resumed.frames.at(-1).waiting_version,9);
  assert.notEqual(resumed.frames.at(-1).command_id,socket.frames.at(-1).command_id);
  resumed.ack();
  assert.equal(await reply,true);
});
