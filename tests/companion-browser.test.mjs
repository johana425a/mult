/** Real, headless Chromium and the installed official Playwright MCP provider.
 * Scripted model chunks, a temporary profile and a teaching page on this computer.
 * Run with runtime/node/node.exe --test tests/companion-browser.test.mjs.
 * DEEPSTEAM_TEST_CHROMIUM names another browser than the installed one.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer } from 'node:http';
import { once } from 'node:events';
import dns from 'node:dns/promises';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { registerHooks, syncBuiltinESMExports } from 'node:module';
import { setTimeout as delay } from 'node:timers/promises';
import childProcess from 'node:child_process';

const root = dirname(import.meta.dirname);
const chromium = process.env.DEEPSTEAM_TEST_CHROMIUM || join(root,'runtime','chromium','chrome-win64','chrome.exe');
// The assistant may open public sites only (ADR-0017), so the page gets the
// name and address of one. The browser finds it on this computer.
const site = 'teaching.example';
const cli = join(root,'runtime','harness','node_modules','@playwright','mcp','cli.js');
const source = new URL('../integration/harness/', import.meta.url).href;
const installed = new URL('../runtime/harness/', import.meta.url).href;
const base = process.env.DEEPSTEAM_TEST_RUNTIME === '1' ? installed : source;
const browser = 'mcp__playwright-mcp__browser_';

async function until(description, check, timeout = 40000) {
  const end = Date.now() + timeout;
  do {
    const value = await check();
    if (value) return value;
    await delay(30);
  } while (Date.now() < end);
  throw new Error('Timed out waiting for ' + description);
}

function pageServer() {
  const visits = [];
  const stalled = new Set();
  const server = createServer((req,res) => {
    const url = new URL(req.url,'http://127.0.0.1/');
    visits.push({path:url.pathname,answer:url.searchParams.get('answer'),cookie:req.headers.cookie});
    if (url.pathname === '/stall') {
      stalled.add(res);
      res.once('close', () => stalled.delete(res));
      return;
    }
    if (url.pathname === '/start') res.setHeader('Set-Cookie','course=one; Path=/; SameSite=Strict');
    if (url.pathname === '/other') res.setHeader('Set-Cookie','course=two; Path=/; SameSite=Strict');
    res.writeHead(200, {'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store',
      'Content-Security-Policy':"default-src 'none'; form-action 'self'"});
    res.end('<!doctype html><title>Local practice</title><h1>Practice card</h1>' +
      (url.pathname === '/submit' ? '<p>Saved answer</p>' :
      '<form action="/submit"><label>Short answer<input name="answer"></label><button>Check answer</button></form>'));
  });
  return {server,visits,stalled};
}

function call(name,args = {}) { return {name,args}; }
const activate = call('load_harness_tools',{capability:'browser'});
const snapshot = call(browser+'snapshot');
function target(text, role) {
  const line = text.split('\n').find(value => value.includes(role) && value.includes('[ref='));
  const ref = line?.match(/\[ref=([^\]]+)\]/)?.[1];
  assert.ok(ref, 'Missing '+role+' on the synthetic page: '+text.slice(-600));
  return ref;
}

test('official browser activation, page interaction, isolation, cancellation and release', {skip:!existsSync(chromium),timeout:150000}, async t => {
  const parent = await realpath(tmpdir());
  const temp = await mkdtemp(join(parent,'deepsteam-browser-'));
  const profile = join(temp,'profile'), folder = join(temp,'course');
  const {server,visits,stalled} = pageServer();
  const children = [];
  const environment = {DSH_HOME:profile,USERPROFILE:temp,HOME:temp,TEMP:temp,TMP:temp,LOCALAPPDATA:temp,APPDATA:temp};
  const original = Object.fromEntries(Object.keys(environment).map(key => [key,process.env[key]]));
  let host;
  const hooks = registerHooks({
    resolve(id, context, next) {
      if (id.includes('@trycua') || id.includes('cua-driver-native')) throw new Error('Desktop drivers forbidden');
      if (context.parentURL?.startsWith(source) && !id.startsWith('.') && !id.startsWith('node:') && !id.startsWith('file:')) {
        return next(id, {...context,parentURL:context.parentURL.replace(source,installed)});
      }
      return next(id,context);
    },
  });
  t.after(async () => {
    try {
      server.closeAllConnections();
      server.close();
      if (host) await host.ctx.fiber.dispose();
    } finally {
      hooks.deregister();
      t.mock.restoreAll();
      syncBuiltinESMExports();
      for (const [key,value] of Object.entries(original)) {
        if (value === undefined) delete process.env[key]; else process.env[key] = value;
      }
      for (const child of children) if (child.exitCode === null && child.signalCode === null) child.kill();
      const actual = await realpath(temp);
      assert.equal(dirname(actual),parent);
      assert.equal(actual,temp);
      await rm(actual,{recursive:true,force:true,maxRetries:8,retryDelay:200});
    }
  });
  await mkdir(profile); await mkdir(folder);
  Object.assign(process.env,environment);
  const browserConfig = join(temp,'browser.json');
  await writeFile(browserConfig,JSON.stringify({browser:{launchOptions:{args:[`--host-resolver-rules=MAP ${site} 127.0.0.1`,'--no-proxy-server']}}}));
  const lookup = dns.lookup;
  t.mock.method(dns,'lookup',(host,...rest) => host === site ? Promise.resolve([{address:'93.184.215.14',family:4}]) : lookup(host,...rest));
  // Reject headed launches at the process boundary, before starting anything.
  const spawn = childProcess.spawn;
  t.mock.method(childProcess,'spawn',(command,args,options) => {
    assert.equal(resolve(command),resolve(process.execPath));
    assert.equal(resolve(args[0]),resolve(cli));
    assert.ok(args.includes('--isolated') && args.includes('--headless'));
    assert.equal(args[args.indexOf('--executable-path')+1],chromium);
    if (process.platform === 'win32') assert.equal(options.windowsHide,true);
    const child = spawn(command,[...args,'--config',browserConfig],options);
    children.push(child);
    return child;
  });
  syncBuiltinESMExports();
  t.mock.method(globalThis,'fetch',async () => { throw new Error('External model/network requests forbidden'); });
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  const origin = `http://${site}:${server.address().port}`;
  const navigate = path => call(browser+'navigate',{url:origin+path});
  const {createHost} = await import(base+'host.mjs');
  const {DeepSteamCredentials} = await import(base+'credentials.mjs');
  t.mock.method(DeepSteamCredentials.prototype,'load',async () => ({}));
  host = await createHost({profile,sessions:join(profile,'sessions'),port:0,chromium,browserHeadless:true,
    python:join(root,'runtime','python','python.exe'),
    async resolveWorkspaceRoute() {
      return {provider:'deepseek-official',model:'deepseek-flash',route_id:'fixture',resolved_model:{model:'deepseek-flash'}};
    }});
  const ws = host.workspaces;
  const {workspace} = await ws.register({path:folder});
  const open = async () => (await ws.createSession({workspace_id:workspace.id})).session.id;
  const scripts = new Map();
  let count = 0;
  // This replaces only the model transport. Tools, agent, MCP and browser run normally.
  host.ctx.on('llm/stream', request => (async function* () {
    const script = scripts.get(request.sessionId);
    let next;
    try {
      const names = request.tools.map(tool => tool.name);
      assert.ok(!names.some(name => name.startsWith('cua_driver_native__')));
      script.catalogues.push(names);
      const last = script.catalogues.length > 1 && request.messages.findLast(item => item.role === 'tool');
      const output = (last?.content ?? []).map(block => block.text ?? '').join('\n');
      assert.ok(!last?.isError, script.stage+' / '+script.previous?.name+': '+output.slice(-900));
      next = script.steps.shift();
      if (typeof next === 'function') next = next(output,names);
      if (next) assert.ok(names.includes(next.name), script.stage+' unavailable tool '+next.name+' after '+output.slice(-900));
      script.previous = next;
    } catch (cause) {
      script.failure = cause;
      next = undefined;
    }
    const block = next ? {type:'tool-call',name:next.name,id:'fixture-'+(++count),arguments:JSON.stringify(next.args)}
      : {type:'text',text:'Finished'};
    yield {type:'block-start',index:0,blockType:block.type};
    yield next ? {type:'tool-call-delta',index:0,id:block.id,name:block.name,argumentsDelta:block.arguments}
      : {type:'text-delta',index:0,text:block.text};
    yield {type:'block-end',index:0,block};
    yield {type:'usage',usage:{inputTokens:15,outputTokens:3,totalTokens:18}};
    yield {type:'finish',reason:{kind:next?'tool-calls':'stop'}};
  })());
  async function run(id,steps,stop = false) {
    const stage = steps.find(step => step?.args?.url)?.args.url.slice(origin.length);
    const script = {stage,steps:[...steps],catalogues:[]};
    scripts.set(id,script);
    const {run_id} = await ws.turn(id,{text:'Use only the local practice fixture.',access_level:'workspace'});
    let cancelled = false;
    await until('test turn '+stage+' to finish',async () => {
      if (stop && !cancelled && stalled.size) {
        assert.equal((await ws.cancel(id,{run_id})).cancelled,true);
        cancelled = true;
      }
      const result = await ws.events(id);
      const events = result.events.filter(event => event.run_id === run_id);
      if (result.session.status !== 'idle') return;
      if (script.failure) throw script.failure;
      const end = events.findLast(e => e.type === 'turn/end');
      assert.equal(cancelled,stop,stage);
      assert.equal(end?.outcome,stop?'aborted':'completed',stage+' '+JSON.stringify(events.slice(-3)).slice(-950));
      if (stop) {
        for (const item of events.filter(event => event.type === 'tool/result')) {
          assert.doesNotMatch(item.text, /\[object Object\]/);
          assert.ok(!JSON.stringify(item.content).includes('[object Object]'));
        }
      }
      assert.equal(script.steps.length,0,stage);
      return true;
    });
    return script.catalogues;
  }
  const first = await open(), second = await open();
  let button;
  const form = await run(first,[activate,navigate('/start'),snapshot,text => {
    assert.match(text,/Practice card/);
    button = target(text,'Check answer');
    return call(browser+'type',{target:target(text,'Short answer'),text:'mitosis'});
  },callAfterFill,snapshot,text => assert.match(text,/Saved answer/)]);
  function callAfterFill() { return call(browser+'click',{target:button}); }
  assert.ok(!form[0].some(name => name.startsWith(browser)));
  assert.ok(form[1].includes(browser+'snapshot'));
  assert.ok(visits.some(item => item.path === '/submit' && item.answer === 'mitosis' && item.cookie === 'course=one'));
  const executable = id => host.ctx.tools.resolveExecution(browser+'snapshot',host.ctx.agents.get(id),false);
  assert.ok(executable(first));
  assert.equal(executable(second),undefined,'Browser execution binding crossed sessions');
  const separate = await run(second,[activate,navigate('/other'),snapshot,text => assert.match(text,/Practice card/)]);
  assert.ok(executable(second));
  assert.notEqual(executable(first),executable(second),'Both sessions bound the same browser tool');
  assert.ok(!separate[0].some(name => name.startsWith(browser)), 'Browser tools leaked to the other session');
  assert.ok(visits.some(item => item.path === '/other' && !item.cookie),'Browser cookies leaked to the other session');
  const liveChildren = () => children.filter(child => child.exitCode === null && child.signalCode === null);
  // SDK negotiation can briefly launch a probe before the connection it keeps.
  await until('two isolated browser providers',() => liveChildren().length === 2,5000);
  await run(first,[navigate('/stall')],true);
  // The agent has already reported an aborted turn. A cancelled navigation
  // must not keep running in the background and fetch this delayed subresource.
  await delay(200);
  const stillNavigating = stalled.size;
  for (const response of stalled) {
    response.writeHead(200, {'Content-Type':'text/html','Content-Security-Policy':"default-src 'none'; img-src 'self'"});
    response.end('<!doctype html><img src="/proof-after-stop">');
  }
  await run(second,[navigate('/still-active'),snapshot,text => assert.match(text,/Practice card/)]);
  assert.ok(visits.some(item => item.path === '/still-active' && item.cookie === 'course=two'),
    'Cancelling the other session lost this session’s browser state');
  assert.ok(!visits.some(item => item.path === '/proof-after-stop'),'Stopped browser loaded a new resource after cancellation');
  assert.equal(stillNavigating,0,'The navigation remained connected after cancellation');
  await run(first,[navigate('/after-cancel'),snapshot,text => assert.match(text,/Practice card/)]);
  assert.ok(visits.some(item => item.path === '/after-cancel'));
  // Exercise a direct SDK wake (no new workspace turn or durable schedule).
  // A stop on this transient run must also end its active navigation.
  const {createUserMessage} = await import(installed+'node_modules/@deepseek-ai/dsh-llm/lib/index.js');
  const awake = host.ctx.agents.get(first);
  const wakeScript = {steps:[navigate('/stall')],catalogues:[]};
  scripts.set(first,wakeScript);
  awake.followup(createUserMessage({content:[{type:'text',text:'Read a local practice page.'}],source:{kind:'user'}}));
  await until('direct browser wake',()=>stalled.size || wakeScript.failure);
  if (wakeScript.failure) throw wakeScript.failure;
  const wakeId = (await ws.events(first)).session.run_id;
  assert.match(wakeId,/^wake-/);
  assert.equal((await ws.cancel(first,{run_id:wakeId})).cancelled,true);
  await awake.whenIdle();
  await until('stopped direct wake to disconnect',()=>!stalled.size,2500);
  await run(first,[navigate('/after-wake'),snapshot,text => assert.match(text,/Practice card/)]);
  await host.ctx.fiber.dispose();
  host = undefined;
  await until('all session MCP children to exit',() => liveChildren().length === 0,5000);
});
