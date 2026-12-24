/**
 * Test-only module hooks: replace the pinned @deepseek-ai packages with inert
 * stubs, so DeepSteam's own policy wiring runs from a fresh checkout without
 * an installed runtime. Real Harness behavior is not exercised by these stubs.
 * Every name DeepSteam's harness modules import is exported as a callable,
 * constructible placeholder; a few error classes keep their code field.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const STUB = 'deepsteam-test-stub:';
const harness = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const names = new Set();
for (const file of readdirSync(harness).filter(name => name.endsWith('.mjs'))) {
  const text = readFileSync(join(harness, file), 'utf8');
  for (const match of text.matchAll(/import\s+(?:[\w$]+\s*,\s*)?\{([^}]*)\}\s*from\s*['"]@deepseek-ai\/[^'"]+['"]/g))
    for (const part of match[1].split(',')) {
      const name = part.trim().split(/\s+as\s+/)[0].trim();
      if (/^[A-Za-z_$][\w$]*$/.test(name)) names.add(name);
    }
}
const special = new Set(['UserQuestionError', 'WebError', 'LlmError']);
const source = ['export default class{static name="deepsteam-stub";static apply(){}};',
  'function placeholder(){if(new.target)return this;return undefined;}',
  ...[...special].map(name => `export class ${name} extends Error{constructor(m,c){super(m);this.code=c;}}`),
  ...[...names].filter(name => !special.has(name)).map(name =>
    name === 'defineTool' ? 'export const defineTool=spec=>spec;'
      : name === 'proxyRouteFor' ? 'export const proxyRouteFor=()=>({proxied:false});'
      : name === 'createUserMessage' ? 'export const createUserMessage=m=>m;'
      : /^[A-Z0-9_]+$/.test(name) ? `export const ${name}=${JSON.stringify(name)};`
      : `export const ${name}=class extends placeholder{};`)].join('\n');

export async function resolve(specifier, context, next) {
  if (specifier.startsWith('@deepseek-ai/')) return { url: STUB + specifier, shortCircuit: true };
  return next(specifier, context);
}
export async function load(url, context, next) {
  if (url.startsWith(STUB)) return { format: 'module', shortCircuit: true, source };
  return next(url, context);
}
