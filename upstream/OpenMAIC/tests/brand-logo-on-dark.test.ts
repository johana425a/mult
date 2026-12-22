import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, expect, it, vi } from 'vitest';

let theme: 'light' | 'dark' = 'dark';
vi.mock('@/lib/hooks/use-theme', () => ({ useResolvedTheme: () => theme }));

import { useBrand } from '@/lib/brand/brand-context';

const Logo = () => createElement('img', { src: useBrand().logoSrc, alt: '' });
const lettering = () => {
  const src = /src="([^"]+)"/.exec(renderToStaticMarkup(createElement(Logo)))![1];
  const svg = readFileSync(join(process.cwd(), 'public', src), 'utf8');
  return /<text[^>]*fill="#(\w\w)/.exec(svg)![1];
};

afterEach(() => {
  theme = 'dark';
});

it('has light lettering on a dark page and dark lettering on a light one', () => {
  expect(parseInt(lettering(), 16)).toBeGreaterThan(200);
  theme = 'light';
  expect(parseInt(lettering(), 16)).toBeLessThan(60);
});
