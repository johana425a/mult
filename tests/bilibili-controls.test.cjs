'use strict';

// Load the deployed player through its real webpack export. Only the desktop
// boundary, React hooks, the clock and the reader context are fixtures.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');

const root = path.resolve(__dirname,'..');
const manifest = JSON.parse(fs.readFileSync(path.join(root,'runtime/native-frontend.json'),'utf8'));
const chunk = path.join(root,manifest.root,'.next-contest/static/chunks/4389.7a182d92a1133388.js');
const source = fs.readFileSync(chunk,'utf8');
const first = 'a'.repeat(16), second = 'b'.repeat(16), workspace = 'ws_'+'1'.repeat(32);
const signedOut = {status:'signed_out',loginOpen:false};
const signedIn = {status:'signed_in',loginOpen:false,profile:{displayName:'Example'}};
const flush = ()=>new Promise(resolve=>setImmediate(resolve));
function deferred() {
  let resolve;
  const promise = new Promise(done=>{resolve=done;});
  return {promise,resolve};
}

async function fixture(initial = signedOut, language = 'en') {
  const calls = {logins:0,logouts:0,checks:0,imports:[],opened:[],reloads:0};
  const behavior = {
    status:()=>initial, login:()=>({status:'opened'}), logout:()=>signedOut,
    refresh:()=>({status:'ready'}), open:()=>true,
  };
  const focus = new Set(), changes = new Set(), timers = new Map();
  let now = 1000, next = 0, scope = workspace, material = first;
  function schedule(callback,delay,repeat) {
    timers.set(++next,{callback,when:now+delay,repeat});
    return next;
  }
  function advance(ms) {
    now+=ms;
    for (const [key,timer] of [...timers]) {
      if (timer.when>now || !timers.has(key)) continue;
      if (timer.repeat) timer.when=now+timer.repeat;
      else timers.delete(key);
      timer.callback();
    }
  }
  const desktop = {
    onBilibiliSessionChanged(fn) { changes.add(fn); return ()=>changes.delete(fn); },
    bilibiliSessionStatus() { calls.checks++; return behavior.status(); },
    openBilibiliLogin() { calls.logins++; return behavior.login(); },
    signOutBilibili() { calls.logouts++; return behavior.logout(); },
    importBilibiliSubtitles(params) { calls.imports.push({...params}); return behavior.refresh(); },
  };
  const browser = {
    self:{}, URL, URLSearchParams, AbortController, Date:{now:()=>now},
    window:{
      deepsteamDesktop:desktop, location:{reload(){calls.reloads++;}},
      addEventListener(type,fn){assert.equal(type,'focus');focus.add(fn);},
      removeEventListener(type,fn){assert.equal(type,'focus');focus.delete(fn);},
    },
    setTimeout:(fn,ms)=>schedule(fn,ms,0), clearTimeout:key=>timers.delete(key),
    setInterval:(fn,ms)=>schedule(fn,ms,ms), clearInterval:key=>timers.delete(key),
  };

  let slot = 0, parent = false, effects = [];
  const hooks = [];
  const react = {
    useState(value) {
      if (parent) return [value,()=>{}];
      const state = hooks[slot++] ??= {value};
      return [state.value,next=>{state.value=typeof next==='function'?next(state.value):next;}];
    },
    useRef(value) { return parent?{current:value}:hooks[slot++] ??= {current:value}; },
    useCallback:fn=>fn, useMemo:fn=>fn(),
    useEffect(fn,deps) {
      if (parent) return;
      const effect = hooks[slot++] ??= {};
      if (effect.deps && deps.every((value,i)=>Object.is(value,effect.deps[i]))) return;
      effects.push(()=>{effect.cleanup?.();effect.deps=deps;effect.cleanup=fn();});
    },
  };
  const jsx = (type,props)=>({type,props});
  const openMaterial = async (id,options)=>{calls.opened.push(id);return behavior.open(id,options);};
  const modules = {
    95155:{jsx,jsxs:jsx},12115:react,78340:{A:()=>null},
    79114:{Bd:()=>({t:s=>s,i18n:{language}})},55672:{jZ:()=>scope},
    15163:{c:()=>({annotations:[],openMaterial})},
    70165:{s:()=>0,X:String},
  };
  function load(id) {return modules[id]??{};}
  load.d=(target,items)=>{
    for (const [name,get] of Object.entries(items)) Object.defineProperty(target,name,{get});
  };
  load.r=()=>{};
  vm.runInNewContext(source,browser,{filename:path.basename(chunk)});
  const stage = {};
  browser.self.webpackChunk_N_E[0][1][84389]({},stage,load);

  function walk(tree) {
    if (Array.isArray(tree)) return tree.flatMap(walk);
    return tree?.props?[tree,...walk(tree.props.children)]:[tree];
  }
  function render() {
    parent=true;
    const player=stage.MediaReadingStage({
      material:{source_kind:'bilibili',material_id:material,source_url:'https://www.bilibili.com/video/BV1234567890'},
      title:'Example',refs:[],transcript:[],activeLocator:1,
    });
    parent=false;
    const component=walk(player).find(node=>node?.props?.materialId===material);
    assert.equal(component?.props.openMaterial,openMaterial);
    slot=0;
    effects=[];
    const tree=component.type(component.props);
    for (const run of effects) run();
    return walk(tree);
  }
  function button(name) {
    const item=render().find(node=>node?.props?.['data-testid']==='bilibili-'+name);
    assert.ok(item,'Missing '+name);
    return item.props;
  }
  function click(name) {
    const props=button(name);
    assert.equal(props.disabled,false,name+' is disabled');
    props.onClick();
  }
  function text() {return render().filter(x=>typeof x==='string').join(' ');}
  function unmount() {for (const hook of hooks) hook.cleanup?.();}
  function listeners() {return [focus.size,changes.size,timers.size];}
  render();
  await flush();
  return {
    calls,behavior,advance,button,click,text,unmount,listeners,
    notify:()=>changes.forEach(fn=>fn()),focus:()=>focus.forEach(fn=>fn()),
    switchTo(id,workspaceId=scope){material=id;scope=workspaceId;render();},
  };
}

async function openLogin(f) {
  f.behavior.status=()=>({...signedOut,loginOpen:true});
  f.click('signin');
  await flush();
  assert.equal(f.button('refresh').disabled,true);
}

test('closing the login window stops polling and permits a second sign-in',async()=>{
  const f=await fixture();
  await openLogin(f);
  f.behavior.status=()=>signedOut;
  f.notify();
  await flush();
  assert.match(f.text(),/window closed/);
  assert.equal(f.button('refresh').disabled,false);
  const checks=f.calls.checks;
  f.advance(300000);
  assert.equal(f.calls.checks,checks);
  assert.deepEqual(f.calls.imports,[]);
  await openLogin(f);
  assert.equal(f.calls.logins,2);
});

test('a login deadline ends automatic import even if a late status confirms sign-in',async()=>{
  const f=await fixture();
  await openLogin(f);
  const check=deferred();
  f.behavior.status=()=>check.promise;
  f.advance(297500);
  f.advance(2500);
  assert.match(f.text(),/timed out/);
  check.resolve(signedIn);
  await flush();
  assert.deepEqual(f.calls.imports,[]);
  assert.equal(f.button('refresh').disabled,false);
});

test('overlapping focus and login events refresh only the current material once',async()=>{
  const f=await fixture();
  await openLogin(f);
  f.behavior.status=()=>signedIn;
  f.notify();
  f.focus();
  f.notify();
  await flush();
  assert.deepEqual(f.calls.imports,[{materialId:first,workspaceId:workspace}]);
  assert.deepEqual(f.calls.opened,[first]);
  assert.equal(f.calls.reloads,0);
  assert.match(f.text(),/Example.*Subtitles updated/);
  f.advance(300000);
  assert.equal(f.calls.imports.length,1);
});

test('manual refresh opens the saved material without reloading or losing the sign-in',async()=>{
  const f=await fixture(signedIn,'zh-CN');
  f.behavior.open=()=>false;
  f.click('refresh');
  await flush();
  assert.match(f.text(),/字幕已保存/);
  assert.deepEqual(f.calls.opened,[first]);
  assert.equal(f.calls.reloads,0);
  f.behavior.refresh=()=>({status:'no_track'});
  f.click('refresh');
  await flush();
  assert.match(f.text(),/Example.*没有可提取的字幕/);
  assert.equal(f.calls.opened.length,1);
});

test('switching material or workspace prevents old imports from reopening the former video',async()=>{
  for (const [id,scope] of [[second,workspace],[first,'ws_'+'2'.repeat(32)]]) {
    const f=await fixture(signedIn), old=deferred();
    f.behavior.refresh=()=>old.promise;
    f.click('refresh');
    f.switchTo(id,scope);
    old.resolve({status:'ready'});
    await flush();
    assert.deepEqual(f.calls.opened,[]);
    assert.deepEqual(f.listeners(),[1,1,1]);
    f.behavior.refresh=()=>({status:'ready'});
    f.click('refresh');
    await flush();
    assert.deepEqual(f.calls.imports.at(-1),{materialId:id,workspaceId:scope});
    assert.deepEqual(f.calls.opened,[id]);
    f.unmount();
    assert.deepEqual(f.listeners(),[0,0,0]);
  }
});

test('duplicate sign-out and a late signed-in check cannot restore the old profile',async()=>{
  const f=await fixture(signedIn), old=deferred(), logout=deferred();
  f.behavior.status=()=>old.promise;
  f.focus();
  f.behavior.logout=()=>logout.promise;
  const click=f.button('signout').onClick;
  click();click();
  f.notify();
  assert.equal(f.calls.logouts,1);
  assert.equal(f.button('refresh').disabled,true);
  f.behavior.status=()=>signedOut;
  logout.resolve(signedOut);
  await flush();
  old.resolve(signedIn);
  await flush();
  assert.doesNotMatch(f.text(),/Example/);
  assert.equal(f.button('signin').disabled,false);
  assert.equal(f.calls.imports.length,0);
});

test('an IPC timeout recovers the button and ignores a late successful import',async()=>{
  const f=await fixture(signedIn), old=deferred();
  f.behavior.refresh=()=>old.promise;
  const click=f.button('refresh').onClick;
  click();click();
  assert.equal(f.calls.imports.length,1);
  assert.equal(f.button('signout').disabled,true);
  f.advance(75000);
  await flush();
  assert.match(f.text(),/Please retry/);
  old.resolve({status:'ready'});
  await flush();
  assert.deepEqual(f.calls.opened,[]);
  assert.equal(f.button('refresh').disabled,false);
});

test('refresh during initial sign-in check requests a fresh status and ignores the late result',async()=>{
  const old=deferred(), f=await fixture(old.promise);
  f.behavior.status=()=>signedIn;
  f.click('refresh');
  await flush();
  old.resolve(signedOut);
  await flush();
  f.advance(300000);
  await flush();
  assert.match(f.text(),/Example/);
  assert.match(f.text(),/Subtitles updated/);
  assert.equal(f.calls.checks,2);
  assert.equal(f.calls.imports.length,1);
});

test('a failed account check offers an explicit retry without inferring a sign-out',async()=>{
  const f=await fixture({status:'request_failed'});
  f.behavior.status=()=>signedIn;
  f.click('retry');
  await flush();
  assert.match(f.text(),/Example/);
  assert.doesNotMatch(f.text(),/Signed out/);
  assert.equal(f.calls.logins,0);
});

test('a slow login launch is bounded and repeated clicks share one request',async()=>{
  const f=await fixture(), launch=deferred();
  f.behavior.login=()=>launch.promise;
  const click=f.button('signin').onClick;
  click();click();
  assert.equal(f.calls.logins,1);
  assert.equal(f.button('signin').disabled,true);
  f.advance(12000);
  await flush();
  assert.match(f.text(),/Please retry/);
  assert.equal(f.button('signin').disabled,false);
  launch.resolve({status:'opened'});
  await flush();
  assert.equal(f.button('refresh').disabled,false);
  assert.equal(f.calls.imports.length,0);
});

test('a pending sign-in check cannot import into a newly selected video',async()=>{
  const f=await fixture(), old=deferred();
  await openLogin(f);
  f.behavior.status=()=>old.promise;
  f.focus();
  f.behavior.status=()=>signedIn;
  f.switchTo(second);
  old.resolve(signedIn);
  await flush();
  assert.match(f.text(),/Example/);
  assert.deepEqual(f.calls.imports,[]);
  assert.deepEqual(f.calls.opened,[]);
  assert.deepEqual(f.listeners(),[1,1,1]);
});

test('a stalled reader releases the controls and keeps the saved caption status',async()=>{
  const f=await fixture(signedIn), open=deferred();
  let signal;
  f.behavior.open=(_,options)=>{signal=options.refreshSignal;return open.promise;};
  f.click('refresh');
  await flush();
  assert.deepEqual(f.calls.opened,[first]);
  assert.equal(signal.aborted,false);
  assert.equal(f.button('signout').disabled,true);
  f.advance(20000);
  await flush();
  assert.equal(signal.aborted,true);
  assert.match(f.text(),/Subtitles saved.*Reopen/);
  assert.equal(f.button('refresh').disabled,false);
  assert.equal(f.button('signout').disabled,false);
  open.resolve(true);
  await flush();
  assert.match(f.text(),/Subtitles saved.*Reopen/);
  assert.equal(f.calls.reloads,0);
});

test('late reader results and callbacks from the previous video do not affect the new video',async()=>{
  for (const [id,scope] of [[second,workspace],[first,'ws_'+'3'.repeat(32)]]) {
    const f=await fixture(signedIn), open=deferred();
    let signal;
    f.behavior.open=(_,options)=>{signal=options.refreshSignal;return open.promise;};
    const oldClick=f.button('refresh').onClick;
    oldClick();
    await flush();
    f.switchTo(id,scope);
    await flush();
    assert.equal(signal.aborted,true);
    oldClick();
    open.resolve(true);
    await flush();
    assert.deepEqual(f.calls.imports,[{materialId:first,workspaceId:workspace}]);
    assert.deepEqual(f.calls.opened,[first]);
    assert.doesNotMatch(f.text(),/Subtitles (updated|saved)/);
    assert.equal(f.button('refresh').disabled,false);
  }
});
