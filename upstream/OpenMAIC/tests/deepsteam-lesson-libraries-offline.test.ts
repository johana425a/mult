import { readFileSync } from 'node:fs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { postProcessInteractiveHtml } from '@openmaic/generation';
import { inlineHtmlAssets } from '@/lib/export/inline-assets';
import { patchHtmlForIframe } from '@/lib/utils/iframe';
import threeAddons from '@/lib/utils/three-addons.json';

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

describe('a three-dimensional lesson page', () => {
  afterEach(() => vi.unstubAllGlobals());

  const CDN = 'https://unpkg.com/three@0.160.0';
  const KIT = 'deepsteam://app/figure-kit/three';
  const ORBIT = 'three/addons/controls/OrbitControls.js';
  // The import map of the prompt, as it stands in every lesson that is saved.
  const template = readFileSync(
    'packages/@openmaic/generation/templates/visualization3d-content/system.md',
    'utf8',
  ).match(/<script type="importmap">[\s\S]*?<\/script>/)![0];
  const page = (addon: string) =>
    `<html><head>${template}</head><body><script type="module">import * as THREE from 'three'; import { X } from '${addon}'; new THREE.Scene(X);</script></body></html>`;
  const imports = (html: string) =>
    JSON.parse(html.match(/importmap">([\s\S]*?)<\/script>/)![1]).imports;

  it('takes three.js and its add-ons from the app', () => {
    vi.stubGlobal('location', { protocol: 'deepsteam:' });
    expect(imports(patchHtmlForIframe(page(ORBIT)))).toEqual({
      three: `${KIT}/three.module.min.js`,
      'three/addons/': `${CDN}/examples/jsm/`,
      [ORBIT]: `${KIT}/addons/controls/OrbitControls.js`,
    });
  });

  it('still loads an add-on from the CDN when the app does not ship it', () => {
    vi.stubGlobal('location', { protocol: 'deepsteam:' });
    expect(imports(patchHtmlForIframe(page('three/addons/loaders/GLTFLoader.js')))).toEqual({
      three: `${KIT}/three.module.min.js`,
      'three/addons/': `${CDN}/examples/jsm/`,
    });
  });

  it('keeps the public addresses in a browser', () => {
    vi.stubGlobal('location', { protocol: 'https:' });
    expect(patchHtmlForIframe(page(ORBIT))).toContain(template);
  });

  it('is exported with the copies of the app, without a network', async () => {
    vi.stubGlobal('location', { protocol: 'deepsteam:' });
    const asked: string[] = [];
    vi.stubGlobal('fetch', async (url: string) => {
      asked.push(url);
      return new Response('export {};', { headers: { 'content-type': 'text/javascript' } });
    });
    const { report } = await inlineHtmlAssets(page(ORBIT), {
      fetchImpl: () => Promise.reject(new Error('no network')),
    });
    expect(asked.sort()).toEqual([
      `${KIT}/addons/controls/OrbitControls.js`,
      `${KIT}/three.module.min.js`,
    ]);
    expect(report.failed).toEqual([]);
  });

  it('knows the same add-ons as the interface that ships them', () => {
    expect(threeAddons).toEqual(
      JSON.parse(readFileSync('../DeepTutor/web/lib/three-addons.json', 'utf8')),
    );
  });
});
