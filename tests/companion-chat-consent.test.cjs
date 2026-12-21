'use strict';

// Exercise the shipped AskUser parser, renderer, receipt binder and submit hook
// in a blank DOM. No browser, desktop, session store, or server is opened.
const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {createRequire} = require('node:module');
const {resolve} = require('node:path');
const {execFileSync} = require('node:child_process');
const {runInNewContext} = require('node:vm');
const {setImmediate:tick} = require('node:timers/promises');
const root = resolve(__dirname,'..');
const build = resolve(root,require('../runtime/native-frontend.json').root);
const local = createRequire(resolve(build,'server.js'));
const {JSDOM} = local('jsdom');
const dom = new JSDOM('<!DOCTYPE html><html lang="en"><body></body></html>',{pretendToBeVisual:true});
globalThis.window = dom.window;
globalThis.document = window.document;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const React = local('react'), jsx = local('react/jsx-runtime'), {createRoot} = local('react-dom/client');
test.after(()=>window.close());

const source = process.env.DEEPSTEAM_CONSENT_PREVIEW === '1'
  ? execFileSync(resolve(root,'runtime/python/python.exe'),
      ['-B',resolve(root,'scripts/patch_chat_consent.py'),'--preview'],{windowsHide:true,encoding:'utf8'})
  : readFileSync(resolve(build,'.next-contest/static/chunks/5454-1b9f39c8688a7c9c.js'),'utf8');
const self = {};
runInNewContext(source,{self,window,document});
const modules = self.webpackChunk_N_E[0][1], cache = {};
const dependencies = {
  95155:jsx,12115:React,79114:{Bd:()=>({t:s=>s})},
  137:{A:({content})=>jsx.jsx('span',{children:content})},43766:{Y9:s=>s},
  40816:{m0:()=>null},24452:{FF:e=>e.type==='content',rg:()=>new Set()},64233:{Oy:()=>true},
  27177:{M:'Connection lost'},50719:{Y:'Failed'},
  41641:{A:()=>null},21362:{A:()=>null},49387:{A:()=>null},66088:{A:()=>null},
};
function load(id) {
  if (dependencies[id]) return dependencies[id];
  if (cache[id]) return cache[id];
  const exports = cache[id] = {};
  modules[id]({},exports,load);
  return exports;
}
load.d = (target,defs)=>{for (const [name,get] of Object.entries(defs)) Object.defineProperty(target,name,{get});};
const {Vy:AskUser,yJ:card,tZ:segments} = load(45222);
const begin = source.indexOf('q=(0,s.useCallback)(card=>answer=>');
const end = source.indexOf(',M=(0,s.useCallback)(e=>{let t=x?.get(e.questionId)',begin);
assert.ok(begin > -1 && end > begin, 'Missing receipt binder in message renderer');
const useBinder = runInNewContext('(s,o)=>'+source.slice(begin+2,end),{});
function View({data,onSubmit}) {
  const bind = useBinder(React,onSubmit);
  return jsx.jsx(AskUser,{data,onSubmit:bind(data)});
}
const act = fn=>React.act(async()=>{fn();await tick();});
const click = node=>act(()=>node.click());
const command = 'PowerShell\nWorking directory D:\\demo\nBackground execution requested\n\n' +
  'Write-Output "<b>literal</b> ``` \\u0026"\n#'+'x'.repeat(6500)+'\nWrite-Output "last line"';
const detail = '````\n'+command+'\n````';
const terminal = 'terminal_permission_'+'a'.repeat(32);
const desktop = 'desktop_permission_'+'b'.repeat(32);
const body = result=>result.metadata.tool_metadata.ask_user;
function result(id=terminal, {turn='turn-1',version=7,zh=false,background=false}={}) {
  const shell = id.startsWith('terminal_'), pc = id.startsWith('desktop_');
  const labels = shell ? (zh ? ['不允许','仅允许这次'] : ['Deny','Allow once']) :
    pc ? (zh ? ['不允许','允许本次任务'] : ['Keep desktop off','Allow this task']) : ['A','B'];
  if (background) labels.push(zh ? '仅允许后台窗口操作' : 'Background window actions only');
  const ask_user = {questions:[{id,header:shell?'Terminal':pc?'Desktop':'Quiz',
    prompt:zh?'是否允许？':'Continue?',options:labels.map(label=>({label})),
    multi_select:false,allow_free_text:!pc && !shell}]};
  if (shell) ask_user.permission_review={question_id:id,detail};
  return {type:'tool_result',turn_id:turn,metadata:{tool_call_id:'question-'+version+':0',
    waiting_version:version,tool_metadata:{ask_user}}};
}
async function render(t,data,submit=()=>true) {
  const element = document.body.appendChild(document.createElement('div'));
  const root = createRoot(element), replies = [];
  t.after(async()=>{await act(()=>root.unmount());element.remove();});
  const onSubmit = value=>{replies.push(JSON.parse(JSON.stringify(value)));return submit(value);};
  const show = value=>act(()=>root.render(jsx.jsx(View,{data:value,onSubmit})));
  await show(data);
  const button = label=>{
    const elementButton = [...element.querySelectorAll('button')].find(b=>b.textContent===label);
    assert.ok(elementButton,'Missing button '+label);
    return elementButton;
  };
  return {element,replies,show,button};
}
async function key(value) {
  const event = new window.KeyboardEvent('keydown',{key:value,bubbles:true,cancelable:true});
  await act(()=>window.dispatchEvent(event));
  return event;
}
function expected(questionId,text,waiting_version=7,waiting_turn_id='turn-1') {
  return {text,answers:[{questionId,text}],waiting_version,waiting_turn_id};
}

for (const [id,zh,label,background] of [[terminal,false,'Allow once'],[desktop,true,'允许本次任务'],
    [desktop,false,'Background window actions only',true],[desktop,true,'仅允许后台窗口操作',true],
    [desktop,false,'Allow this task',true],[desktop,true,'不允许',true]]) {
  test(label+' requires explicit selection and a separate submit',async t=>{
    const data = card([result(id,{zh,background})],{streaming:true});
    const {button,element,replies} = await render(t,data);
    assert.equal(element.querySelector('textarea'),null);
    assert.equal(button('Submit').disabled,true);
    assert.equal(element.querySelectorAll('[aria-pressed]').length,background ? 3 : 2);
    for (const number of ['1','2','3','Enter']) assert.equal((await key(number)).defaultPrevented,false);
    assert.equal(element.querySelector('[aria-pressed=true]'),null);
    await click(button('Submit'));
    await click(button(label));
    assert.deepEqual(replies,[]);
    assert.equal(button('Submit').disabled,false);
    await click(button('Submit'));
    assert.equal(button('Submit').disabled,true);
    await click(button('Submit'));
    assert.deepEqual(replies,[expected(id,label)]);
  });
}

test('desktop options must match a complete ordered card before and after parsing',async t=>{
  const current = result(desktop,{background:true});
  const [deny,full,limited] = body(current).questions[0].options;
  const {show,button,replies,element} = await render(t,card([current]));
  await click(button(limited.label));
  assert.equal(button('Submit').disabled,false);
  for (const options of [[deny,limited,full],[full,deny,limited],[deny,limited],[deny,full,full],
      [deny,full,{label:'仅允许后台窗口操作'}],[deny,full,{label:limited.label+' '}],
      [deny,full,limited,{}],[deny,full,limited,{label:'extra'}]]) {
    const invalid = result(desktop);
    body(invalid).questions[0].options=options;
    await show(card([invalid]));
    assert.equal(button('Submit').disabled,true);
    assert.equal(button(deny.label).disabled,false);
    assert.match(element.querySelector('[role=status]').textContent,/could not be verified/);
    for (const b of element.querySelectorAll('[aria-pressed]')) {
      if (b.textContent!==deny.label) assert.equal(b.disabled,true);
    }
  }
  await show(card([result(terminal,{background:true})]));
  assert.equal(button('Allow once').disabled,true);
  assert.equal(element.textContent.includes(limited.label),false);
  assert.deepEqual(replies,[]);
});

test('a draft, skip or changed receipt never transfers background consent',async t=>{
  const event = result(desktop,{background:true});
  const draft = {type:'progress',metadata:{ask_user_draft:body(event),draft_call_id:'question-7:0'}};
  const {show,button,replies} = await render(t,card([draft],{streaming:true}));
  const label = 'Background window actions only';
  assert.equal(button(label).disabled,true);
  await show(card([event]));
  await click(button(label));
  await show(card([result(desktop,{background:true,version:8})]));
  assert.equal(button('Submit').disabled,true);
  await click(button(label));
  await click(button('Skip'));
  assert.deepEqual(replies,[expected(desktop,'',8)]);
});

test('reloaded segments retain the complete literal review without any streamed command',async t=>{
  const data = segments([result(terminal,{zh:true})],'model content',{streaming:false})
    .find(s=>s.kind==='ask_user').data;
  const {element,button,replies} = await render(t,data);
  assert.equal(element.querySelector('pre').textContent,command);
  assert.equal(element.querySelector('pre b'),null);
  assert.equal(element.textContent.includes('model content'),false);
  await click(button('仅允许这次'));
  await click(button('Submit'));
  assert.deepEqual(replies,[expected(terminal,'仅允许这次')]);
});

test('model text, stale or incomplete evidence cannot activate Allow once, denial remains usable',async t=>{
  const model = {type:'content',content:detail,turn_id:'turn-1',
    metadata:{call_id:'question-7:terminal_permission',trace_role:'response'}};
  const {element,show,button,replies} = await render(t,card([result()]));
  await click(button('Allow once'));
  for (const proof of [undefined, {question_id:desktop,detail},
      {question_id:terminal,detail:detail.slice(0,-5)}, {question_id:terminal,detail:'```\n\n```'},
      {question_id:terminal,detail:'```\npython\n\n'+'x'.repeat(8100)+'\n```'}]) {
    const event = result();
    body(event).permission_review=proof;
    await show(segments([model,event],detail,{streaming:false}).find(s=>s.kind==='ask_user').data);
    assert.equal(element.querySelector('pre'),null);
    assert.match(element.querySelector('[role=status]').textContent,/could not be verified/);
    assert.equal(button('Allow once').disabled,true);
    await click(button('Allow once'));
    assert.equal(button('Submit').disabled,true);
    assert.equal(button('Deny').disabled,false);
    assert.equal(button('Skip').disabled,false);
  }
  await click(button('Deny'));
  await click(button('Submit'));
  assert.deepEqual(replies,[expected(terminal,'Deny')]);
});

test('skip discards even a previous selection',async t=>{
  const {button,replies} = await render(t,card([result(desktop)]));
  await click(button('Allow this task'));
  await click(button('Skip'));
  assert.deepEqual(replies,[expected(desktop,'')]);
});

test('truncated or reordered options never make approval the unconditional denial action',async t=>{
  const event = result();
  delete body(event).permission_review;
  body(event).questions[0].options.reverse();
  const {show,button,replies} = await render(t,card([event]));
  assert.equal(button('Allow once').disabled,true);
  assert.equal(button('Deny').disabled,false);
  body(event).questions[0].options.pop();
  await show(card([event]));
  assert.equal(button('Allow once').disabled,true);
  await click(button('Skip'));
  assert.deepEqual(replies,[expected(terminal,'')]);
});

test('pending or failed delivery cannot transfer consent to another turn or prompt',async t=>{
  let release;
  const first = new Promise(resolve=>{release=resolve;});
  const {show,button,replies,element} = await render(t,card([result()]),()=>first);
  await click(button('Allow once'));
  await act(()=>{button('Submit').click();button('Submit').click();});
  assert.equal(replies.length,1);
  const changed = result(terminal,{turn:'turn-2',version:8});
  body(changed).permission_review.detail=detail.replace('last line','new command');
  await show(card([changed]));
  assert.equal(button('Allow once').disabled,false);
  assert.equal(button('Submit').disabled,true);
  assert.match(element.querySelector('pre').textContent,/new command/);
  await act(()=>release(false));
  assert.equal(element.querySelector('[role=alert]'),null);
  await click(button('Deny'));
  await click(button('Submit'));
  assert.equal(button('Submit').disabled,true);
  assert.equal(button('Deny').disabled,false);
  assert.ok(element.querySelector('[role=alert]'));
  assert.deepEqual(replies,[expected(terminal,'Allow once'),expected(terminal,'Deny',8,'turn-2')]);
});

test('a draft cannot authorize and a stale selection clears when receipt or review changes',async t=>{
  const ask_user = body(result());
  const draft = {type:'progress',metadata:{ask_user_draft:ask_user,draft_call_id:'question-7:0'}};
  const {show,button,replies} = await render(t,card([draft],{streaming:true}));
  assert.equal(button('Allow once').disabled,true);
  await show(segments([draft,result()],'',{streaming:true}).find(s=>s.kind==='ask_user').data);
  await click(button('Allow once'));
  const replacement = result();
  body(replacement).permission_review.detail=detail.replace('last line','changed');
  await show(card([replacement]));
  assert.equal(button('Submit').disabled,true);
  await click(button('Allow once'));
  replacement.metadata.waiting_version=9;
  await show(card([replacement]));
  assert.equal(button('Submit').disabled,true);
  delete replacement.metadata.waiting_version;
  await show(card([replacement]));
  assert.equal(button('Allow once').disabled,true);
  assert.deepEqual(replies,[]);
});

test('ordinary teaching cards retain number shortcuts and remove their listener when switching',async t=>{
  const {element,show,button,replies} = await render(t,card([result('quiz_1')]));
  assert.equal((await key('2')).defaultPrevented,true);
  assert.match(element.querySelector('[aria-pressed=true]').textContent,/B$/);
  await click(button('Submit'));
  assert.deepEqual(replies,[expected('quiz_1','B')]);
  await show(card([result(desktop)]));
  assert.equal((await key('2')).defaultPrevented,false);
  assert.equal(button('Submit').disabled,true);
});
