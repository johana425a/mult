import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { connect } from 'node:net';
import test from 'node:test';

import { followProxy, proxyOf } from '../model_network.mjs';
import { pageEncoding, PublicPinnedHttpFetch } from '../public_web_fetch.mjs';

// "光合作用" in GBK, and the same words in Shift_JIS as a Japanese page would hold them.
const GBK = Buffer.from([0xb9, 0xe2, 0xba, 0xcf, 0xd7, 0xf7, 0xd3, 0xc3]);
const SHIFT_JIS = Buffer.from([0x8c, 0xf5, 0x8d, 0x87, 0x8d, 0xec, 0x97, 0x70]);
const page = (words, head = '') => Buffer.concat([Buffer.from(`<html><head>${head}</head><body>`), words, Buffer.from('</body></html>')]);

async function read(bytes, contentType, limits = {}) {
  const fetcher = new PublicPinnedHttpFetch({ userAgent: 'test', maxResponseBytes: 5_000_000, maxBodyChars: 100_000,
    timeoutMs: 5_000, maxRedirects: 5, ...limits });
  fetcher.requestOnce = async () => ({
    response: new Response(bytes, { headers: contentType ? { 'content-type': contentType } : {} }), close: async () => {} });
  return await fetcher.fetch({ url: 'https://example.com/notice' });
}

test('a page is read in the encoding that it names itself', async () => {
  for (const [bytes, contentType] of [
    [page(GBK, '<meta charset="gb2312">'), 'text/html'],
    [page(GBK, '<meta http-equiv="Content-Type" content="text/html; charset=gbk">'), 'text/html'],
    [page(GBK), 'text/html; charset=GBK'],
    [page(GBK), 'text/html'],
    // The server says UTF-8 for every page, also for the old ones.
    [page(GBK, '<meta charset="gb2312">'), 'text/html; charset=UTF-8'],
    [page(SHIFT_JIS, '<meta charset="Shift_JIS">'), 'text/html'],
    [page(Buffer.from('光合作用')), 'text/html'],
    [page(Buffer.from('光合作用'), '<meta charset="gb2312">'), 'text/html; charset=gb2312'],
    [page(Buffer.from('光合作用')), 'text/html; charset=no-such-name'],
    [Buffer.concat([Buffer.from('<?xml version="1.0" encoding="GBK"?><p>'), GBK, Buffer.from('</p>')]), 'application/xhtml+xml'],
    [Buffer.from('\ufeff光合作用', 'utf16le'), 'text/plain'],
    [Buffer.from('\x1b$B8w9g:nMQ\x1b(B'), 'text/plain; charset=iso-2022-jp'],
  ]) {
    const { body, truncated } = await read(bytes, contentType);
    assert.match(body.content, /光合作用/, contentType);
    assert.equal(truncated, false);
  }
});

test('a page that is cut inside a character keeps its encoding and is said to be cut', async () => {
  const bytes = Buffer.from('光'.repeat(40));
  assert.equal(pageEncoding(bytes.subarray(0, 100)), 'utf-8');
  const { body, truncated } = await read(bytes, 'text/plain', { maxResponseBytes: 100 });
  assert.match(body.content, /^光{33}/);
  assert.equal(truncated, true);
});

test('a picture is still refused', async () => {
  await assert.rejects(read(GBK, 'image/png'), /unsupported content type/);
});

/** A proxy on this computer, and behind it a name service and a page. */
async function behind(t, { answers = { 'page.test': ['93.184.216.34'] }, off = false } = {}) {
  const asked = [], listen = async server => {
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    t.after(() => { server.closeAllConnections(); server.close(); });
    return server.address().port;
  };
  const answer = (req, res) => {
    const url = new URL(req.url, `http://${req.headers.host}`);
    if (url.pathname === '/resolve') return res.end(JSON.stringify({ Status: 0, Answer: [{ type: 5, data: 'elsewhere.test.' },
      ...(answers[url.searchParams.get('name')] ?? []).map(data => ({ type: 1, data }))] }));
    asked.push(`${req.headers.host}${req.url}`);
    res.writeHead(200, { 'content-type': 'text/plain' }); res.end('ATP synthase');
  };
  const inner = await listen(createServer(answer)), proxy = createServer((req, res) => off ? req.destroy() : answer(req, res));
  proxy.on('connect', (req, socket) => {
    asked.push(`CONNECT ${req.url}`);
    if (off) return socket.destroy();
    const way = connect(inner, '127.0.0.1', () => { socket.write('HTTP/1.1 200 OK\r\n\r\n'); way.pipe(socket); socket.pipe(way); });
    for (const end of [way, socket]) end.on('error', () => { way.destroy(); socket.destroy(); });
  });
  return { asked, inner, env: { HTTP_PROXY: `http://127.0.0.1:${await listen(proxy)}`, NO_PROXY: '127.0.0.1,localhost,open.test' } };
}
const LIMITS = { userAgent: 'test', maxResponseBytes: 5_000_000, maxBodyChars: 100_000, timeoutMs: 5_000, maxRedirects: 5 };
const unknown = async name => { throw Object.assign(new Error(`getaddrinfo ENOTFOUND ${name}`), { code: 'ENOTFOUND' }); };

test('a proxy program that answers every name itself does not make every page private', async t => {
  const { inner } = await behind(t, { answers: { 'page.test': ['93.184.216.34'], 'trap.test': ['93.184.216.34', '192.168.1.1'] } });
  const signal = AbortSignal.timeout(5_000), found = address => async () => [{ address, family: 4 }];
  const names = ['http://127.0.0.1:9/resolve', `http://127.0.0.1:${inner}/resolve`];
  const clash = new PublicPinnedHttpFetch(LIMITS, { look: found('198.18.0.5'), names, env: {} });
  assert.deepEqual(await clash.resolveAddresses('page.test', signal), [{ address: '93.184.216.34', family: 4 }]);
  await assert.rejects(clash.resolveAddresses('trap.test', signal), { code: 'WEB_BLOCKED_URL' });
  await assert.rejects(clash.resolveAddresses('nobody.test', signal), /no addresses/);
  await assert.rejects(clash.resolveAddresses('198.18.0.5', signal), { code: 'WEB_BLOCKED_URL' });
  const alone = new PublicPinnedHttpFetch(LIMITS, { look: found('198.18.0.5'), names: names.slice(0, 1), env: {} });
  await assert.rejects(alone.resolveAddresses('page.test', signal), /could not be looked up/);
});

test('a page that cannot be reached directly is read through the proxy, at its checked address', async t => {
  const { asked, env } = await behind(t, { answers: { 'page.test': ['93.184.216.34'], 'trap.test': ['192.168.1.1'] } });
  const names = ['http://name.test/resolve'], fetcher = new PublicPinnedHttpFetch(LIMITS, { look: unknown, names, env });
  const { body, url } = await fetcher.fetch({ url: 'http://page.test/atp' });
  assert.deepEqual([body.content, url], ['ATP synthase', 'http://page.test/atp']);
  assert.deepEqual(asked.splice(0), ['CONNECT 93.184.216.34:80', 'page.test/atp']);
  await assert.rejects(fetcher.fetch({ url: 'http://trap.test/' }), { code: 'WEB_BLOCKED_URL' });
  assert.ok(!asked.some(line => line.includes('192.168') || line.startsWith('trap.test')), 'nothing went to a private address');
  asked.length = 0;
  await assert.rejects(fetcher.fetch({ url: 'http://open.test/' }), /ENOTFOUND/);
  assert.deepEqual(asked, [], 'a host that needs no proxy never goes there');
});

test('a private address is refused at once, and a proxy that is off is named', async t => {
  const { asked, env } = await behind(t, { off: true });
  const home = new PublicPinnedHttpFetch(LIMITS, { look: async () => [{ address: '192.168.1.1', family: 4 }], env });
  for (const url of ['http://router.test/', 'http://192.168.1.1/', 'http://127.0.0.1/']) await assert.rejects(home.fetch({ url }), { code: 'WEB_BLOCKED_URL' });
  assert.deepEqual(asked, []);
  await assert.rejects(new PublicPinnedHttpFetch(LIMITS, { look: unknown, names: ['http://name.test/resolve'], env }).fetch({ url: 'http://page.test/' }),
    /"page\.test" could not be reached, neither directly .* nor through the proxy/);
});

test('the proxy of the computer counts for every address that is not left out', () => {
  const env = { HTTPS_PROXY: 'http://127.0.0.1:7890', ALL_PROXY: 'http://127.0.0.1:7891', NO_PROXY: 'localhost, 127.0.0.1,::1,.school.test,*.lab.test,odd.test:8443' };
  const proxy = url => proxyOf(new URL(url), env);
  for (const url of ['https://page.test/', 'https://notschool.test/', 'https://odd.test/']) assert.equal(proxy(url), 'http://127.0.0.1:7890', url);
  assert.equal(proxy('http://page.test/'), 'http://127.0.0.1:7891');
  for (const url of ['http://localhost:3796/', 'https://127.0.0.1/', 'https://www.school.test/', 'https://school.test/', 'https://a.lab.test/', 'https://odd.test:8443/']) assert.equal(proxy(url), null, url);
  assert.equal(proxyOf(new URL('https://page.test/'), { ...env, no_proxy: '*' }), null);
  assert.equal(proxyOf(new URL('https://page.test/'), {}), null);
});

test('a proxy that is switched on or off while the Host runs counts from the next question on', t => {
  t.after(() => followProxy({}));
  const url = new URL('https://page.test/');
  followProxy({ http: 'http://127.0.0.1:7890', https: 'http://127.0.0.1:7890' });
  assert.equal(proxyOf(url), 'http://127.0.0.1:7890');
  assert.equal(process.env.HTTPS_PROXY, 'http://127.0.0.1:7890', 'a program that the model starts');
  followProxy(undefined);
  assert.equal(proxyOf(url), 'http://127.0.0.1:7890', 'a learning service that says nothing changes nothing');
  followProxy({ http: 'socks5://127.0.0.1:1080', https: 'socks5://127.0.0.1:1080' });
  assert.equal(proxyOf(url), 'socks5://127.0.0.1:1080');
  assert.equal(process.env.HTTPS_PROXY || '', '', 'most programs know no SOCKS');
  followProxy({});
  assert.equal(proxyOf(url), null);
});
