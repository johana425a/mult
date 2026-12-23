import { afterEach, describe, expect, it, vi } from 'vitest';
import { postProcessInteractiveHtml } from '@openmaic/generation';
import { patchHtmlForIframe } from '@/lib/utils/iframe';

const written = () =>
  postProcessInteractiveHtml('<!doctype html><html><head></head><body>$K_m$</body></html>');
const addresses = (html: string) =>
  [...html.matchAll(/(?:src|href)="([^"]+)"/g)].map((match) => match[1]);

describe('formulas of an interactive lesson page', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('come from the app on the desktop, also for a lesson that is already saved', () => {
    vi.stubGlobal('location', { protocol: 'deepsteam:' });
    expect(addresses(patchHtmlForIframe(written()))).toEqual([
      'deepsteam://app/figure-kit/katex.min.css',
      'deepsteam://app/figure-kit/katex.min.js',
      'deepsteam://app/figure-kit/mhchem.min.js',
      'deepsteam://app/figure-kit/auto-render.min.js',
    ]);
  });

  it('keep the public address in a browser, which cannot open the app', () => {
    vi.stubGlobal('location', { protocol: 'https:' });
    expect(addresses(patchHtmlForIframe(written())).every((url) => url.startsWith('https://cdn.jsdelivr.net/npm/katex@'))).toBe(true);
  });

  it('do not report a page as broken when their files cannot be loaded', () => {
    const page = patchHtmlForIframe(written());
    const shim = page.indexOf('data-iframe-formula-shim');
    expect(shim).toBeGreaterThan(0);
    // The real function replaces this one, so it has to load after it.
    expect(page.indexOf('auto-render.min.js')).toBeGreaterThan(shim);
    expect(patchHtmlForIframe('<html><head></head><body></body></html>')).not.toContain('formula-shim');
  });
});
