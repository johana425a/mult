// Module resolution for loading the DeepTutor web app's pure TypeScript
// modules under `node --test` (Node 22 strips the types itself). Maps the
// `@/` alias to upstream/DeepTutor/web and resolves extensionless relative
// imports to `.ts` / `/index.ts`, the way the Next.js bundler does.
// Use: `register(new URL('./web-ts-hooks.mjs', import.meta.url))`.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)),
  '../upstream/DeepTutor/web');

function candidate(base) {
  for (const suffix of ['', '.ts', '.tsx', '/index.ts']) {
    const file = base + suffix;
    if (fs.existsSync(file) && fs.statSync(file).isFile()) return file;
  }
  return null;
}

export async function resolve(specifier, context, nextResolve) {
  let base = null;
  if (specifier.startsWith('@/')) base = path.join(webRoot, specifier.slice(2));
  else if ((specifier.startsWith('./') || specifier.startsWith('../')) &&
      context.parentURL?.startsWith('file:') && !path.extname(specifier)) {
    base = path.resolve(path.dirname(fileURLToPath(context.parentURL)), specifier);
  }
  if (base) {
    const file = candidate(base);
    if (file) return nextResolve(pathToFileURL(file).href, context);
  }
  return nextResolve(specifier, context);
}
