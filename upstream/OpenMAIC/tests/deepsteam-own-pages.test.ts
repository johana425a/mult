import { readFileSync } from 'node:fs';
import { NextRequest } from 'next/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { middleware } from '@/middleware';
import { asksFromAWebsite } from '@/render-service/src/websites';

const HOST = '127.0.0.1:3793';
const asked = (headers: Record<string, string>, method = 'POST') =>
  new NextRequest(`http://${HOST}/api/generate-classroom`, {
    method,
    headers: { host: HOST, ...headers },
  });

/** The browser on the learner's computer hands every website's requests to this server. */
describe('a classroom without a sign-in', () => {
  beforeEach(() => vi.stubEnv('DEEPSTEAM_HARNESS_CORE', '1'));
  afterEach(() => vi.unstubAllEnvs());

  it.each([
    ['a website', { origin: 'https://evil.example.com' }],
    ['a page without a name, such as a frame of a website', { origin: 'null' }],
    ['another program on this computer that shows pages', { origin: 'http://127.0.0.1:8080' }],
    ['a website whose name points here', { host: 'evil.example.com:3793' }],
  ])('refuses %s', async (_who, headers) => {
    for (const method of ['GET', 'POST', 'DELETE']) {
      const answer = await middleware(asked(headers, method));
      expect(answer.status).toBe(403);
      expect(await answer.json()).toMatchObject({ success: false });
    }
  });

  it.each([
    ['its own page', { origin: 'http://127.0.0.1:3793' }],
    [
      'its own page under the other name',
      { origin: 'http://localhost:3793', host: 'localhost:3793' },
    ],
    ['the learning pages that show it', { origin: 'http://127.0.0.1:3792' }],
    ['the portal', { origin: 'http://127.0.0.1:3791' }],
    ['a program of the app, which names no page', {}],
  ])('answers %s', async (_who, headers) => {
    expect((await middleware(asked(headers))).status).toBe(200);
  });

  it('leaves a classroom on a server of its own as it was', async () => {
    vi.stubEnv('DEEPSTEAM_HARNESS_CORE', '');
    const answer = await middleware(
      asked({ host: 'lessons.example.com', origin: 'https://lessons.example.com' }),
    );
    expect(answer.status).toBe(200);
  });
});

describe('the renderer of films and previews', () => {
  const headers = (more: Record<string, string>) =>
    new Headers({ host: '127.0.0.1:3794', ...more });

  it('answers the classroom server and no page at all', () => {
    expect(asksFromAWebsite(headers({}))).toBe(false);
    expect(asksFromAWebsite(headers({ origin: 'https://evil.example.com' }))).toBe(true);
    expect(asksFromAWebsite(headers({ origin: 'null' }))).toBe(true);
    expect(asksFromAWebsite(headers({ host: 'evil.example.com:3794' }))).toBe(true);
  });

  it('looks before any of its routes', () => {
    const main = readFileSync('render-service/src/main.ts', 'utf8');
    const look = main.indexOf('asksFromAWebsite(c.req.raw.headers)');
    expect(look).toBeGreaterThan(main.indexOf('const app = new Hono()'));
    expect(look).toBeLessThan(main.search(/\n {2}app\.(?:get|post|delete)\(/));
  });
});
