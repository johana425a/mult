'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { applicationOrigin, serviceUrl, publicUrl, forwardRequest, socketUrl, websocketHeaders, sessionFetcher, verifyRetainedCookies, allowApplicationRequest, applicationHeaders } = require('./transport.cjs');

test('application destinations are fixed exact service authorities', () => {
  assert.equal(serviceUrl('deepsteam://app/chat?a=1').href, 'http://127.0.0.1:3792/chat?a=1');
  assert.equal(serviceUrl('deepsteam://classroom/lesson').port, '3793');
  for (const value of ['deepsteam://app:9999/', 'deepsteam://user@app/', 'deepsteam://app.evil.test/', 'deepsteam://app//example.org/x', 'deepsteam://portal//127.0.0.1:3796/api', 'deepsteam://classroom/\\example.org/x', 'http://127.0.0.1:3796/', 'file:///D:/secret']) assert.equal(serviceUrl(value), null);
  assert.equal(publicUrl('http://localhost:3791/open/learning'), 'deepsteam://portal/open/learning');
  assert.equal(publicUrl('/chat', 'http://127.0.0.1:3792/'), 'deepsteam://app/chat');
  assert.equal(applicationOrigin('deepsteam://app/connect'), 'deepsteam://app');
});

test('post upload body, range and application Origin/Referer reach only their exact service', async () => {
  const request = new Request('deepsteam://portal/api/materials', { method: 'POST', body: 'fixture upload', headers: { Origin: 'deepsteam://app', Referer: 'deepsteam://app/connect', Range: 'bytes=2-4' } });
  let called = false;
  const response = await forwardRequest(request, async (target, init) => {
    called = true;
    assert.equal(target, 'http://127.0.0.1:3791/api/materials');
    assert.equal(init.headers.get('origin'), 'http://127.0.0.1:3792');
    assert.equal(init.headers.get('referer'), 'http://127.0.0.1:3792/connect');
    assert.equal(init.headers.get('range'), 'bytes=2-4');
    assert.equal(await new Response(init.body).text(), 'fixture upload');
    assert.equal(init.signal, request.signal);
    assert.equal(init.redirect, 'manual');
    return new Response('nge', { status: 206, headers: { 'Content-Range': 'bytes 2-4/10', 'Content-Length': '3', 'access-control-allow-origin': 'http://127.0.0.1:3792', 'access-control-allow-credentials': 'true' } });
  });
  assert.equal(called, true); assert.equal(response.status, 206);
  assert.equal(response.headers.get('content-range'), 'bytes 2-4/10');
  assert.equal(response.headers.get('access-control-allow-origin'), 'deepsteam://app');
  assert.equal(response.headers.get('access-control-allow-credentials'), 'true');
  assert.equal(await response.text(), 'nge');
});

test('a part of a film says how long it is, so that the player can jump inside it', async () => {
  const ask = (status, headers) => forwardRequest(new Request('deepsteam://app/api/reading/materials/a/raw', { headers: { Range: 'bytes=0-' } }),
    async () => new Response('0123456789', { status, headers }));
  const part = await ask(206, { 'content-type': 'video/mp4', 'accept-ranges': 'bytes', 'content-range': 'bytes 0-9/10' });
  assert.equal(part.headers.get('content-length'), '10');
  assert.equal(await part.text(), '0123456789');
  // The body of any other answer may have been unpacked on the way: its old length would be wrong.
  assert.equal((await ask(200, { 'content-length': '4', 'content-encoding': 'gzip' })).headers.get('content-length'), null);
});

test('untrusted Origin and referrer never reach a service', async () => {
  for (const headers of [{ Origin: 'https://evil.test' }, { Origin: 'null' }, { Origin: 'deepsteam://app/extra' }, { Referer: 'https://evil.test/' }]) {
    const response = await forwardRequest(new Request('deepsteam://portal/api/test', { headers }), () => { throw new Error('must not run'); });
    assert.equal(response.status, 403);
  }
});

test('redirects and exact CSP origins become application links, external redirects rejected', async () => {
  const response = await forwardRequest(new Request('deepsteam://portal/'), async () => new Response(null, { status: 302, headers: { Location: 'http://127.0.0.1:3792/chat', 'Content-Security-Policy': "frame-ancestors 'self' http://127.0.0.1:3791 http://localhost:3792; img-src https://127.0.0.1.evil.test/" } }));
  assert.equal(response.headers.get('location'), 'deepsteam://app/chat');
  assert.equal(response.headers.get('content-security-policy'), "frame-ancestors 'self' deepsteam://portal deepsteam://app; img-src https://127.0.0.1.evil.test/");
  const rejected = await forwardRequest(new Request('deepsteam://portal/'), async () => new Response(null, { status: 302, headers: { Location: 'https://evil.test/' } }));
  assert.equal(rejected.status, 502);
});

test('stream response stays unbuffered and cancellation reaches its body', async () => {
  let emit; let cancelled = false;
  const stream = new ReadableStream({ start(controller) { emit = controller; }, cancel() { cancelled = true; } });
  const response = await forwardRequest(new Request('deepsteam://portal/events'), async () => new Response(stream, { headers: { 'content-type': 'text/event-stream' } }));
  const reader = response.body.getReader();
  emit.enqueue(new TextEncoder().encode('data: one\n\n'));
  assert.equal(new TextDecoder().decode((await reader.read()).value), 'data: one\n\n');
  await reader.cancel(); assert.equal(cancelled, true);
});

test('request abort remains an abort and service errors expose no internal endpoint', async () => {
  const controller = new AbortController(); controller.abort();
  const request = new Request('deepsteam://app/api/test', { signal: controller.signal });
  await assert.rejects(forwardRequest(request, async () => { throw new Error('private'); }));
  const response = await forwardRequest(new Request('deepsteam://app/api/test'), async () => { throw new Error('connect http://127.0.0.1:3792 secret'); });
  assert.equal(response.status, 503); assert.doesNotMatch(await response.text(), /127\.0\.0\.1|secret|3792/);
});

test('a page opened while its service restarts says so in the learner\'s language and finds its own way back', async () => {
  const offline = async () => { throw new Error('connect ECONNREFUSED 127.0.0.1:3792'); };
  const ask = (accept, method = 'GET') => forwardRequest(
    new Request('deepsteam://app/chat', { method, headers: { accept } }), offline, { language: () => 'zh' });
  const page = await ask('text/html,application/xhtml+xml,*/*;q=0.8');
  const html = await page.text();
  // 503 is what the page itself waits to see gone.
  assert.equal(page.status, 503); assert.match(page.headers.get('content-type'), /^text\/html/);
  assert.match(html, /<html lang="zh" dir="ltr">/); assert.match(html, /正在重新连接/);
  assert.match(html, /location\.reload\(\)/); assert.doesNotMatch(html, /ECONNREFUSED|127\.0\.0\.1/);
  // A script, a request for data and the page's own question get no page.
  for (const answer of [await ask('*/*'), await ask('text/html', 'HEAD')]) {
    assert.equal(answer.status, 503); assert.match(answer.headers.get('content-type'), /^text\/plain/);
  }
});

test('socket capability accepts scoped native socket paths only', () => {
  for (const pathname of ['/ws', '/ws/chat?dt_workspace=fixture', '/api/ws/test']) assert.ok(socketUrl(pathname)?.startsWith('ws://127.0.0.1:3792/'));
  for (const value of ['//evil.test/ws', 'https://evil.test/ws', '/api/keys', '/ws/../../api', '/ws/#secret', '/ws/\\evil', null]) assert.equal(socketUrl(value), null);
});

test('WebSocket bridge requires owned window, mainframe, origin and native route', () => {
  const mainFrame = { url: 'deepsteam://app/chat' };
  const owner = { id: 7, mainFrame, isDestroyed: () => false, getURL: () => 'deepsteam://app/chat' };
  const details = { url: 'ws://127.0.0.1:3792/ws?dt_workspace=fixture', webContentsId: 7, frame: mainFrame, requestHeaders: { Origin: 'deepsteam://app', Cookie: 'synthetic=fixture' } };
  assert.equal(websocketHeaders(details, owner).requestHeaders.origin, 'http://127.0.0.1:3792');
  for (const patch of [{ webContentsId: 8 }, { frame: {} }, { frame: undefined }, { requestHeaders: { Origin: 'deepsteam://classroom' } }, { url: 'ws://127.0.0.1:3796/ws' }, { url: 'wss://127.0.0.1:3792/ws' }]) assert.equal(websocketHeaders({ ...details, ...patch }, owner).cancel, true);
});

test('owned cookie jar overrides injected Cookie and retains each valid service Set-Cookie privately', async () => {
  const set = [];
  const session = { cookies: { get: async ({url}) => { assert.equal(url, 'http://127.0.0.1:3792/api/login'); return [{ name: 'owned', value: 'fixture' }]; }, set: async value => set.push(value) } };
  const call = sessionFetcher(session, async (_url, init) => {
    assert.equal(init.headers.get('cookie'), 'owned=fixture');
    const headers = new Headers();
    headers.append('set-cookie', 'session=one==; Path=/api; HttpOnly; SameSite=Strict');
    headers.append('set-cookie', 'pref=two; Domain=127.0.0.1; Max-Age=600');
    headers.append('set-cookie', 'foreign=blocked; Domain=evil.test');
    return new Response('fixture', { headers });
  });
  await call('http://127.0.0.1:3792/api/login', { method: 'GET', headers: { cookie: 'injected=wrong' } });
  assert.equal(set.length, 2);
  assert.equal(set[0].name, 'session'); assert.equal(set[0].value, 'one=='); assert.equal(set[0].path, '/api'); assert.equal(set[0].httpOnly, true); assert.equal(set[0].sameSite, 'strict');
  assert.equal(set[1].path, '/api'); assert.equal(set[1].domain, undefined); assert.ok(set[1].expirationDate > Date.now()/1000);
  for (const target of ['http://evil.test:3792/', 'http://127.0.0.1:3796/', 'https://127.0.0.1:3792/', 'http://user@127.0.0.1:3792/']) await assert.rejects(call(target, {headers:{}}));
});

test('migration cookie bridge verifies exact retained cookies including non-root paths', async () => {
  const cookie = { name: 'fixture', value: 'secret-fixture', domain:'127.0.0.1', path:'/api', httpOnly:true };
  const session = { cookies:{ get: async filter => { assert.deepEqual(filter, {domain:'127.0.0.1'});return[cookie]; } } };
  assert.equal(await verifyRetainedCookies({session,from:'http://127.0.0.1:3792',cookies:[cookie]}),1);
  await assert.rejects(verifyRetainedCookies({session,from:'http://127.0.0.1:3792',cookies:[{...cookie,value:'wrong'}]}));
});

test('desktop request authority is pinned to owned contents and trusted initiator, not missing headers', () => {
  const frame = {url:'deepsteam://app/chat'};
  const owner = {id:7,mainFrame:frame,isDestroyed:()=>false};
  const request = {url:'deepsteam://portal/api/test',method:'GET',webContentsId:7,frame,initiatorOrigin:'deepsteam://app',resourceType:'xhr'};
  assert.equal(allowApplicationRequest(request,owner),true);
  for (const patch of [{webContentsId:8},{initiatorOrigin:'null'},{initiatorOrigin:undefined},{initiatorOrigin:'https://evil.test'},{initiatorOrigin:'http://127.0.0.1:3792'}]) assert.equal(allowApplicationRequest({...request,...patch},owner),false);
  assert.equal(allowApplicationRequest({...request,initiatorOrigin:undefined,resourceType:'mainFrame'},owner),true);
  assert.equal(allowApplicationRequest({...request,webContentsId:9,initiatorOrigin:undefined,resourceType:'mainFrame',url:'deepsteam://app/__deepsteam_storage_migration__'},owner,new Set([9])),true);
  assert.equal(allowApplicationRequest({...request,webContentsId:9},owner,new Set([9])),false);
});

test('invalid browser cookie rejection does not replace valid HTTP status',async()=>{
  const call=sessionFetcher({cookies:{get:async()=>[],set:async()=>{throw new Error('fixture invalid cookie');}}},async()=>new Response('ok',{headers:{'set-cookie':'bad=value; SameSite=None'}}));
  assert.equal(await(await call('http://127.0.0.1:3792/api',{headers:{}})).text(),'ok');
});

test('missing custom-scheme Origin is supplied from trusted initiator and spoofed Origin is overwritten', () => {
  const owner={id:7,isDestroyed:()=>false};
  const details={url:'deepsteam://portal/api/harness/workspace-management/catalog',method:'GET',webContentsId:7,initiatorOrigin:'deepsteam://app',resourceType:'xhr',requestHeaders:{Origin:'deepsteam://classroom'}};
  assert.equal(applicationHeaders(details,owner).requestHeaders.origin,'deepsteam://app');
  assert.equal(applicationHeaders({...details,initiatorOrigin:'deepsteam://classroom',requestHeaders:{Origin:'deepsteam://app'}},owner).requestHeaders.origin,'deepsteam://classroom');
  assert.equal(applicationHeaders({...details,initiatorOrigin:'https://evil.test',requestHeaders:{Origin:'deepsteam://app'}},owner).cancel,true);
  assert.equal(applicationHeaders({...details,initiatorOrigin:undefined,requestHeaders:{Origin:'deepsteam://app'}},owner).cancel,true);
  assert.equal(applicationHeaders({...details,webContentsId:8},owner).cancel,true);
});

test('a figure in a sandboxed frame may load the libraries the app ships, and nothing else', async () => {
  const owner = { id: 7, mainFrame: {}, isDestroyed: () => false };
  const request = { url: 'deepsteam://app/figure-kit/chart.min.js', method: 'GET', webContentsId: 7, frame: {}, initiatorOrigin: 'null',
    resourceType: 'script', requestHeaders: { Accept: '*/*', Cookie: 'injected=wrong', Referer: 'deepsteam://app/chat' } };
  assert.equal(allowApplicationRequest(request, owner), true);
  assert.equal(allowApplicationRequest({ ...request, url: 'deepsteam://app/figure-kit/katex.min.css', resourceType: 'stylesheet' }, owner), true);
  for (const name of ['three/three.module.min.js', 'three/addons/controls/OrbitControls.js', 'three/addons/libs/lil-gui.module.min.js']) {
    assert.equal(allowApplicationRequest({ ...request, url: `deepsteam://app/figure-kit/${name}` }, owner), true, name);
  }
  const refused = [{ webContentsId: 8 }, { method: 'POST' }, { resourceType: 'xhr' }, { resourceType: 'subFrame' },
    ...['deepsteam://portal/figure-kit/chart.min.js', 'deepsteam://app/figure-kit/../api/v1/settings.js', 'deepsteam://app/figure-kit/%2e%2e/api/v1/settings.js',
      'deepsteam://app/figure-kit/a/b.js', 'deepsteam://app/figure-kit/three/addons/a/b/c.js', 'deepsteam://app/figure-kit/three/../../api/v1/settings.js',
      'deepsteam://app/figure-kit/index.html', 'deepsteam://app/api/v1/settings'].map(url => ({ url }))];
  for (const patch of refused) {
    assert.equal(allowApplicationRequest({ ...request, ...patch }, owner), false, JSON.stringify(patch));
    assert.equal(applicationHeaders({ ...request, ...patch }, owner).cancel, true, JSON.stringify(patch));
  }
  // It gains no application authority on the way: no origin, address or cookie.
  const { requestHeaders } = applicationHeaders(request, owner);
  assert.deepEqual(requestHeaders, { accept: '*/*' });
  const response = await forwardRequest(new Request(request.url, { headers: requestHeaders }), async target => new Response(target));
  assert.equal(await response.text(), 'http://127.0.0.1:3792/figure-kit/chart.min.js');
});

test('only the main process adds the per-launch UI value, and only for the portal (ADR-0017)', async () => {
  const token = 'T'.repeat(43);
  const seen = [];
  const fetcher = async (target, init) => { seen.push([target, new Headers(init.headers).get('x-deepsteam-ui-token')]); return new Response('ok'); };
  // A renderer header is never forwarded: it cannot choose or replay a value.
  const forged = { Origin: 'deepsteam://app', 'X-DeepSteam-UI-Token': 'F'.repeat(43) };
  await forwardRequest(new Request('deepsteam://portal/api/harness/workspace-access', { method: 'POST', body: '{}', headers: forged }), fetcher, { uiToken: token });
  await forwardRequest(new Request('deepsteam://app/api/v1/chat', { method: 'POST', body: '{}', headers: forged }), fetcher, { uiToken: token });
  await forwardRequest(new Request('deepsteam://portal/api/status', { headers: forged }), fetcher);
  await forwardRequest(new Request('deepsteam://portal/api/status'), fetcher, { uiToken: () => token });
  assert.deepEqual(seen, [
    ['http://127.0.0.1:3791/api/harness/workspace-access', token],
    ['http://127.0.0.1:3792/api/v1/chat', null],
    ['http://127.0.0.1:3791/api/status', null],
    ['http://127.0.0.1:3791/api/status', token]]);
});

test('the UI value is random per launch and published only in the protected state folder', () => {
  const fs = require('node:fs'); const os = require('node:os'); const path = require('node:path');
  const { createUiToken, publishUiToken, uiTokenPath } = require('./ui-token.cjs');
  const first = createUiToken(), second = createUiToken();
  assert.match(first, /^[A-Za-z0-9_-]{43}$/);
  assert.notEqual(first, second);
  const state = fs.mkdtempSync(path.join(os.tmpdir(), 'ui-token-'));
  const target = publishUiToken(state, first);
  assert.equal(target, uiTokenPath(state));
  assert.equal(target, path.join(state, 'runtime', 'harness-state', 'desktop-ui-token'));
  assert.equal(fs.readFileSync(target, 'utf8'), first);
  publishUiToken(state, second);
  assert.equal(fs.readFileSync(target, 'utf8'), second);
  assert.deepEqual(fs.readdirSync(path.dirname(target)), ['desktop-ui-token']);
  if (process.platform !== 'win32') assert.equal(fs.statSync(target).mode & 0o077, 0);
  assert.throws(() => publishUiToken(state, 'short'), { code: 'UI_TOKEN_INVALID' });
  fs.rmSync(state, { recursive: true, force: true });
});
