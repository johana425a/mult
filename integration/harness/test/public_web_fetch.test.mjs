import assert from 'node:assert/strict';
import test from 'node:test';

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
