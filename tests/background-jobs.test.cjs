'use strict';

// The installed React runtime and Modal run against a synthetic DOM. All
// timing and portal responses are controlled, without live browser input.
const assert = require('node:assert/strict');
const test = require('node:test');
const {readFileSync,readdirSync} = require('node:fs');
const {createRequire} = require('node:module');
const {resolve} = require('node:path');
const {runInNewContext} = require('node:vm');
const {setImmediate:tick} = require('node:timers/promises');
const root = resolve(__dirname,'..');
const build = resolve(root,require('../runtime/native-frontend.json').root);
const local = createRequire(resolve(build,'server.js'));
const {JSDOM} = local('jsdom');
const dom = new JSDOM('<!DOCTYPE html><html lang="en"><body></body></html>', {pretendToBeVisual:true});
globalThis.window = dom.window;
globalThis.document = window.document;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const React = local('react'), jsx = local('react/jsx-runtime');
const {createRoot} = local('react-dom/client');
const source = readFileSync(resolve(root,'integration/frontend/background_jobs.js'),'utf8');
const factory = Function('setTimeout','clearTimeout',source+'\nreturn createBackgroundJobs;');
test.after(()=>window.close());

// Resolve only the dialog module, with inert icon and styling shims. Do not
// run the application entry point or read its application state.
const dir = resolve(build,'.next-contest/static/chunks/app/(workspace)/workspace-agent');
const page = readFileSync(resolve(dir,readdirSync(dir).find(name=>/^page-.*\.js$/.test(name))),'utf8');
const self = {};
runInNewContext(page, {self,document,window,requestAnimationFrame:()=>1,cancelAnimationFrame(){}});
const modules = self.webpackChunk_N_E[0][1], dialog={};
const dependencies = id => ({
  95155:jsx, 12115:React, 33210:{A:()=>null}, 51235:{cn:(...items)=>items.filter(Boolean).join(' ')},
  54546:{K:props=>React.createElement('button',{type:'button',onClick:props.onClick},props.label)},
})[id];
dependencies.d=(exports,entries)=>{for(const [key,get] of Object.entries(entries)) Object.defineProperty(exports,key,{get});};
modules[87349]({},dialog,dependencies);
const act = fn=>React.act(async()=>{fn();await tick();});
const click = element=>act(()=>element.click());
function row(id='job-A',session_id='workspace-first',status='running',extra={}) {
  return {id,job_id:'pwsh-'+id.slice(-1),label:'PowerShell',session_id,status,
    run_id:'run-1',can_cancel:status==='running',started_at:1000,preview:'35%',output_bytes:420,...extra};
}
async function fixture(t, config={}) {
  const timers = new Map(), gets = [], posts = [];
  let hidden = !!config.hidden;
  Object.defineProperty(document,'hidden',{get:()=>hidden,configurable:true});
  document.documentElement.lang = config.lang || 'en';
  const container=document.createElement('form');
  document.body.append(container);
  let submits = 0;
  container.addEventListener('submit',e=>{e.preventDefault();submits++;});
  const root = createRoot(container);
  const data = {jobs:config.jobs || []};
  const api = {
    RL:body=>({method:'POST',body:JSON.stringify(body)}),
    async O1(path,{signal,method,body}) {
      if (method==='POST') {
        const request={path,body:JSON.parse(body),signal};
        posts.push(request);
        if (!config.stop) throw Error('Unexpected stop');
        return config.stop(request,data);
      }
      gets.push({path,signal});
      return config.get?config.get(gets.length,data):structuredClone(data);
    }
  };
  const monitor = factory((fn,ms)=>{timers.set(fn,ms);return fn;},fn=>timers.delete(fn));
  const Jobs = monitor(React,jsx,api,config.tr || (en=>en),dialog.l);
  const render = (props={})=>act(()=>root.render(jsx.jsx(Jobs,props)));
  const find = selector=>container.querySelector(selector);
  const all = selector=>Array.from(container.querySelectorAll(selector));
  function button(text) {
    const control = all('button').find(btn=>btn.textContent===text);
    assert(control,'No button "'+text+'" in '+container.textContent);
    return control;
  }
  async function advance(ms) {
    assert.equal(timers.size,1,'Expected only one scheduled poll');
    const [[run,wait]]=timers;
    assert.equal(wait,ms);
    timers.delete(run);
    await act(run);
  }
  const visibility = value=>act(()=>{
    hidden = value;
    document.dispatchEvent(new window.Event('visibilitychange'));
  });
  t.after(async()=>{
    await React.act(async()=>root.unmount());
    container.remove();
    assert.equal(submits,0);
    assert.equal(timers.size,0);
    assert(gets.every(r=>r.path==='/harness/jobs'));
  });
  await render(config.props);
  return {container,data,posts,gets,timers,render,advance,find,all,button,visibility,
    open:()=>click(find('[data-deepsteam-jobs="toggle"]'))};
}

test('Both views use a non-submitting control, scoped list and safe previews', async t=>{
  const f=await fixture(t,{props:{compact:true,sessionId:'workspace-first'},jobs:[
    row(),row('job-B','workspace-second','failed',{is_child:true,exit_code:3}),
  ]});
  assert.match(f.find('button').title,/1 active/);
  await f.open();
  assert.equal(f.all('[data-job-id]').length,2);
  assert.match(f.container.textContent,/35%/);
  assert.match(f.container.textContent,/Exit code 3/);
  assert.match(f.container.textContent,/Subagent/);
  assert(f.all('button').every(button=>button.type==='button'));
  assert.equal(f.all('form').length,0);
  await click(f.button('Current session only'));
  assert.equal(f.all('[data-job-id]').length,1);
  assert(f.find('[data-job-id="job-A"]'));
  await f.render({sessionId:'workspace-second'});
  assert(f.find('[data-job-id="job-B"]'));
  assert.equal(f.all('[data-stop-job]').length,0);
  await f.render({});
  assert.equal(f.all('[data-job-id]').length,2);
  await click(f.button('Close'));
  assert.equal(f.find('[role=dialog]'),null);
});

test('Pause while hidden, ignore stale polls and announce new completions only once', async t=>{
  const late=Promise.withResolvers();
  const f=await fixture(t,{hidden:true,get(n){return n===1?late.promise:{jobs:n===2?[row()]:[row('job-A','workspace-first','completed')]};}});
  assert.equal(f.gets.length,0);
  await f.visibility(false);
  assert.equal(f.gets.length,1);
  await f.visibility(true);
  assert(f.gets[0].signal.aborted);
  assert.equal(f.timers.size,0);
  await f.visibility(false);
  await act(()=>late.resolve({jobs:[]}));
  assert.match(f.find('button').title,/1 active/);
  await f.advance(3500);
  assert(f.find('[data-job-updates="1"]'));
  await f.advance(20000);
  assert(f.find('[data-job-updates="1"]'));
  await f.open();
  assert.equal(f.find('[data-job-updates]'),null);
  assert.match(f.container.textContent,/Completed/);
  await f.advance(6500);
});

test('An older GET and rapid double click cannot redirect or duplicate the stop request', async t=>{
  const late = Promise.withResolvers(), posted = Promise.withResolvers();
  const f = await fixture(t,{
    props:{sessionId:'workspace-first'},jobs:[row(),row('job-B','workspace-second')],
    get(n,data){return n===3?late.promise:structuredClone(data);},
    stop:async(req,data)=>{await posted.promise;data.jobs[1]=row('job-B','workspace-second','killed');return {job:data.jobs[1]};}
  });
  await f.open();
  await f.advance(1600);
  const stop=f.find('[data-stop-job="job-B"]');
  await act(()=>{stop.click();stop.click();});
  assert.equal(f.posts.length,1);
  assert.equal(f.posts[0].path,'/harness/jobs/job-B/cancel');
  assert.deepEqual(f.posts[0].body,{session_id:'workspace-second'});
  assert(f.gets[2].signal.aborted);
  await act(()=>posted.resolve());
  await act(()=>late.resolve({jobs:[]}));
  assert.match(f.find('[data-job-id="job-B"]').textContent,/Stopped/);
  assert(f.find('[data-stop-job="job-A"]'));
  assert.equal(f.find('[data-stop-job="job-B"]'),null);
});

test('A mismatched stop reply is never presented as success. Localized UI refreshes and recovers.', async t=>{
  const f=await fixture(t,{lang:'zh-CN',jobs:[row()],
    stop:async()=>({job:row('wrong','workspace-other','killed')}),
    get(n,data){if(n===3)throw Error('private error details');return structuredClone(data);}
  });
  assert.match(f.find('button').title,/后台任务/);
  await f.open();
  await click(f.find('[data-stop-job]'));
  assert.match(f.container.textContent,/没有收到停止确认/);
  assert.match(f.container.textContent,/暂时无法刷新/);
  assert.doesNotMatch(f.container.textContent,/private|已停止/);
  assert.equal(f.find('[data-stop-job]').disabled,true);
  await click(f.button('刷新'));
  assert.equal(f.find('[role=alert]'),null);
  assert.equal(f.find('[data-stop-job]').disabled,false);
});
