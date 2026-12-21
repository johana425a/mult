/**
 * Test-only: load host.mjs with the pinned @deepseek-ai packages stubbed and
 * @deepseek-ai/dsh-llm-retry made unresolvable, as on a runtime where the
 * package is absent. Prints markers for step_retry.test.mjs.
 */
import { register } from 'node:module';

register('./deepseek_stub_hooks.mjs', import.meta.url);
// Registered last, so it runs first: the retry package cannot be found, and
// the few third-party packages the module graph imports (not installed in a
// fresh checkout) load as inert placeholders.
register('data:text/javascript,' + encodeURIComponent(`
const THIRD_PARTY = /^(ajv|ajv-formats|sharp)(\\/|$)/;
export async function resolve(specifier, context, next) {
  if (specifier === '@deepseek-ai/dsh-llm-retry')
    throw Object.assign(new Error("Cannot find package '@deepseek-ai/dsh-llm-retry'"), { code: 'ERR_MODULE_NOT_FOUND' });
  if (THIRD_PARTY.test(specifier)) return { url: 'deepsteam-test-third-party:' + specifier, shortCircuit: true };
  return next(specifier, context);
}
export async function load(url, context, next) {
  if (url.startsWith('deepsteam-test-third-party:'))
    return { format: 'module', shortCircuit: true, source: 'export default function placeholder(){return this;}' };
  return next(url, context);
}`));

const host = await import('../../host.mjs');
if (typeof host.createHost !== 'function') throw new Error('createHost missing');
console.log('HOST_MODULE_LOADED');
const { loadStepRetryPlugin } = await import('../../step_retry.mjs');
const plugin = await loadStepRetryPlugin({ logger: { warn() {} } });
console.log('RETRY_PLUGIN=' + (plugin === null ? 'null' : 'loaded'));
