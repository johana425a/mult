'use strict';

// Run the deployed ReadingProvider and its real HTTP adapter with a fake
// network that deliberately returns late results even after cancellation.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname,'..');
const manifest = JSON.parse(fs.readFileSync(path.join(root,'runtime/native-frontend.json'),'utf8'));
const chunk = path.join(root,manifest.root,'.next-contest/static/chunks/6549-af8b82254ba0c0b9.js');
const scope = {self:{}};
vm.runInNewContext(fs.readFileSync(chunk,'utf8'),scope,{filename:path.basename(chunk)});
const factories = scope.self.webpackChunk_N_E[0][1];
const first = 'a'.repeat(16), next = 'b'.repeat(16);
const flush = () => new Promise(resolve => setImmediate(resolve));

async function fixture() {
  let slot = 0;
  const hooks = [], requests = [];
  const http = {
    y0: url => url,
    nr: async (url,opts) => {
      requests.push({url,signal:opts.signal});
      return {ok:true,json:()=>http.data(url,opts)};
    },
    data: url => url.endsWith('/annotations') ? ['saved'] :
      {material_id:url.split('/').at(-1),revision:1},
  };
  const modules = {
    95155:{jsx:(_component,props)=>props.value}, 73228:{jA(){}}, 22356:http,
    12115:{
      createContext:()=>({Provider:{}}), useEffect(){}, useMemo:fn=>fn(),
      useState(initial) {
        const state = hooks[slot++] ??= {value:initial};
        return [state.value, value=>{state.value=typeof value==='function'?value(state.value):value;}];
      },
      useCallback(fn,deps) {return deps.length?fn:(hooks[slot++] ??= fn);},
      useRef(initial) {return hooks[slot++] ??= {current:initial};},
    },
  };
  function load(id) {
    if (!modules[id]) {
      modules[id]={};
      factories[id]({},modules[id],load);
    }
    return modules[id];
  }
  load.d=(out,items)=>{
    for(const [key,get] of Object.entries(items)) Object.defineProperty(out,key,{get});
  };
  function render() {
    slot=0;
    return load(15163).ReadingProvider({});
  }
  assert.equal(await render().openMaterial(first),true);
  const provider=render();
  assert.equal(provider.material.material_id,first);
  requests.length=0;
  const controller=new AbortController();
  const opts={refreshSignal:controller.signal,isCurrent:()=>true};
  return {render,http,requests,controller,opts,refresh:()=>provider.openMaterial(first,opts)};
}

test('refresh updates the current reading material without a navigation',async()=>{
  const f=await fixture();
  f.http.data=url=>url.endsWith('/annotations')?['new']:{material_id:first,revision:2};
  const request=f.refresh();
  assert.equal(f.render().loading,false);
  assert.equal(await request,true);
  assert.equal(f.render().material.revision,2);
  assert.deepEqual(f.render().annotations,['new']);
  assert.equal(f.requests.length,2);
  assert.ok(f.requests.every(req=>req.signal===f.controller.signal));
});

test('a response arriving after timeout cannot update the provider or trigger another fetch',async()=>{
  const f=await fixture(), stalled=Promise.withResolvers();
  f.http.data=()=>stalled.promise;
  const request=f.refresh();
  await flush();
  f.controller.abort();
  stalled.resolve({material_id:first,revision:2});
  assert.equal(await request,false);
  assert.equal(f.requests.length,1);
  assert.equal(f.render().material.revision,1);
  assert.equal(f.render().loading,false);
});

test('late annotation responses lose to workspace changes and normal navigation',async()=>{
  for (const change of ['workspace','navigation','timeout']) {
    const f=await fixture(), stalled=Promise.withResolvers();
    const original=f.http.data;
    f.http.data=url=>url.endsWith('/annotations')?stalled.promise:{material_id:first,revision:2};
    const request=f.refresh();
    await flush();
    assert.equal(f.requests.length,2);
    if(change==='workspace') f.opts.isCurrent=()=>false;
    if(change==='timeout') f.controller.abort();
    if(change==='navigation'){
      f.http.data=original;
      assert.equal(await f.render().openMaterial(next),true);
    }
    stalled.resolve(['obsolete']);
    assert.equal(await request,false);
    assert.equal(f.render().material.material_id,change==='navigation'?next:first);
    assert.equal(f.render().material.revision,1);
    assert.deepEqual(f.render().annotations,['saved']);
    assert.equal(f.render().loading,false);
  }
});

test('newer refresh owns both HTTP reads and a lower revision cannot replace it',async()=>{
  for (const delay of ['material','annotations']) {
    const f=await fixture(), stalled=Promise.withResolvers();
    f.http.data=url=>delay==='material'||url.endsWith('/annotations')?
      stalled.promise:{material_id:first,revision:2};
    const older=f.refresh();
    await flush();
    const started=f.requests.length;
    assert.equal(started,delay==='material'?1:2);
    f.http.data=url=>url.endsWith('/annotations')?['new']:{material_id:first,revision:3};
    assert.equal(await f.refresh(),true);
    stalled.resolve(delay==='material'?{material_id:first,revision:2}:['old']);
    assert.equal(await older,false);
    assert.equal(f.requests.length,started+2);
    // No render yet. A stale server read must lose to the committed response.
    f.http.data=url=>url.endsWith('/annotations')?['stale']:{material_id:first,revision:2};
    assert.equal(await f.refresh(),false);
    assert.equal(f.requests.length,started+3);
    assert.equal(f.render().material.revision,3);
    assert.deepEqual(f.render().annotations,['new']);
  }
});

test('a late refresh keeps edits made during either HTTP read',async()=>{
  for (const delay of ['material','annotations']) {
    const f=await fixture(), stalled=Promise.withResolvers();
    f.http.data=url=>url.endsWith('/annotations')?
      (delay==='annotations'?stalled.promise:['stale']):
      (delay==='material'?stalled.promise:{material_id:first,revision:2});
    const request=f.refresh();
    await flush();
    const local={annotation_id:'createdWhileLoading'};
    f.render().mergeMark(local);
    stalled.resolve(delay==='material'?{material_id:first,revision:2}:['stale']);
    assert.equal(await request,true);
    assert.equal(f.render().material.revision,2);
    assert.deepEqual(Array.from(f.render().annotations),['saved',local]);
  }
});

test('refresh preserves pending writes and cannot resurrect a newly removed mark',async()=>{
  for (const editing of ['save','remove']) {
    const f=await fixture(), stalled=Promise.withResolvers();
    const mark={annotation_id:'new'}, confirmed={...mark,title:'confirmed'};
    f.render().mergeMark(mark);
    f.http.data=(url,opts)=>opts.method?stalled.promise:
      url.endsWith('/annotations')?(editing==='save'?['saved']:['saved',mark]):
      {material_id:first,revision:2};
    const request=editing==='save'?f.render().saveMark(mark,mark):f.render().removeMark(mark);
    await flush();
    assert.equal(await f.refresh(),true);
    assert.deepEqual(Array.from(f.render().annotations),editing==='save'?['saved',mark]:['saved']);
    stalled.resolve(confirmed);
    await request;
    assert.deepEqual(Array.from(f.render().annotations),editing==='save'?['saved',confirmed]:['saved']);
    // A later independent refresh must still be able to reconcile with the server.
    f.http.data=url=>url.endsWith('/annotations')?['synced']:{material_id:first,revision:2};
    assert.equal(await f.refresh(),true);
    assert.deepEqual(f.render().annotations,['synced']);
  }
});

test('a failed delete restores only its own mark and never writes into a different material',async()=>{
  for (const navigate of [false,true]) {
    const f=await fixture(), stalled=Promise.withResolvers();
    const removed={annotation_id:'removed'}, other={annotation_id:'other'};
    f.render().mergeMark(removed);
    f.http.data=(url,opts)=>opts.method?stalled.promise:
      url.endsWith('/annotations')?['fresh']:{material_id:next,revision:1};
    const request=f.render().removeMark(removed);
    await flush();
    f.render().mergeMark(other);
    if(navigate) {
      const opening=f.render().openMaterial(next);
      assert.equal(await f.refresh(),false);
      assert.equal(await opening,true);
    }
    stalled.reject(new Error('offline'));
    await request;
    const current=f.render();
    assert.deepEqual(Array.from(current.annotations),navigate?['fresh']:['saved',removed,other]);
    assert.equal(current.error,navigate?null:'That annotation could not be removed.');
  }
});
