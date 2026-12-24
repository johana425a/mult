/** The Host retries one failed model step (429, 503, timeout) instead of
 * ending the learner's task. The official plugin needs no network here; this
 * checks the wiring and that the policy passes the plugin's own validation
 * rules (packages/llm/llm/src/retry-policy.ts). */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { STEP_RETRY_POLICY, STEP_RETRY_ROUTES, loadStepRetryPlugin, noStepRetryPolicy, routeRetryPolicy, stepRetryPolicy } from '../step_retry.mjs';

const here = new URL('../', import.meta.url);
const source = await readFile(new URL('host.mjs', here), 'utf8');
const workspaces = await readFile(new URL('workspaces.mjs', here), 'utf8');

test('the official step-retry plugin is mounted optionally and only the DeepSeek routes retry', () => {
  // A static import would stop the Host from starting if the package were absent.
  assert.doesNotMatch(source, /import \* as LlmRetry from '@deepseek-ai\/dsh-llm-retry'/);
  assert.match(source, /const LlmRetry = await loadStepRetryPlugin\(/);
  assert.match(source, /if \(LlmRetry\) \{\s*try \{ await ctx\.plugin\(LlmRetry\); \}/);
  assert.match(source, /ctx\.plugin\(AccountLlm, \{[^}]*retryPolicy: routeRetryPolicy\('deepseek-account'\) \}\)/);
  assert.match(source, /ctx\.plugin\(ApiKeyLlm, \{[^}]*retryPolicy: routeRetryPolicy\('deepseek-official'\) \}\)/);
  // Every pi-ai route added at run time carries an explicit policy.
  assert.match(source, /retryPolicy: routeRetryPolicy\(provider\)/);
  assert.match(workspaces, /retryPolicy: routeRetryPolicy\(provider\)/);
  assert.doesNotMatch(workspaces, /maxRetries: route\.model\.startsWith/);
});

test('a retried attempt is projected with its live stream so the bridge can take its text back', () => {
  assert.match(workspaces, /if \(event\.type === 'assistant\/attempt'\) return \{ \.\.\.base, turn: data\.turn, step: data\.step,\s*stream_id: liveResponses\.get\(sessionId\)\?\.findLast\(item => item\.start_seq <= event\.seq\)\?\.id \};/);
  // Each live record says what it streams; only assistant calls are answers.
  assert.match(workspaces, /purpose: payload\.purpose \?\? 'assistant'/);
});

test('the learner hears until when a step waits', () => {
  assert.match(workspaces, /if \(event\.type === 'llm\/retry'\) return \{ \.\.\.base,\s*wait: \{ code: data\.failure\?\.code, until: new Date\(event\.time\)\.getTime\(\) \+ data\.delayMs \} \};/);
});

test('policy per route: account and API key retry, every other route is explicitly 0', () => {
  assert.deepEqual([...STEP_RETRY_ROUTES].sort(), ['deepseek-account', 'deepseek-official']);
  for (const provider of STEP_RETRY_ROUTES) assert.deepEqual(routeRetryPolicy(provider), stepRetryPolicy());
  for (const provider of ['deepsteam-workspace-0123456789abcdef0123', 'deepsteam-custom', 'openai', 'anthropic', '', undefined]) {
    const policy = routeRetryPolicy(provider);
    assert.deepEqual(policy, { mode: 'normal', maxRetries: 0 }, String(provider));
    assert.deepEqual(noStepRetryPolicy(), policy);
  }
});

test('the Host starts without step retry when the plugin package is missing or broken', async () => {
  const warnings = [];
  const logger = { warn: (...args) => warnings.push(args.join(' ')) };
  const missing = await loadStepRetryPlugin({ logger,
    load: async () => { throw Object.assign(new Error("Cannot find package '@deepseek-ai/dsh-llm-retry'"), { code: 'ERR_MODULE_NOT_FOUND' }); } });
  assert.equal(missing, null);
  assert.match(warnings.at(-1), /continuing without it \(ERR_MODULE_NOT_FOUND\)/);
  assert.equal(await loadStepRetryPlugin({ logger, load: async () => ({}) }), null, 'a package without apply() is not mounted');
  const plugin = { name: 'llm-retry', apply() {} };
  assert.equal(await loadStepRetryPlugin({ logger, load: async () => plugin }), plugin);
  // Loading the Host module itself does not need the package (checked with
  // stub runtime packages and the retry package made unresolvable).
  const child = spawnSync(process.execPath, [fileURLToPath(new URL('./support/host_without_retry.mjs', import.meta.url))],
    { encoding: 'utf8', timeout: 30000 });
  assert.equal(child.status, 0, child.stderr);
  assert.match(child.stdout, /HOST_MODULE_LOADED/);
  assert.match(child.stdout, /RETRY_PLUGIN=null/);
});

test('the plugin package is part of the pinned runtime', async () => {
  const lock = JSON.parse(await readFile(new URL('package-lock.json', here), 'utf8'));
  const entry = lock.packages['node_modules/@deepseek-ai/dsh-llm-retry'];
  assert.ok(entry, 'dsh-llm-retry is installed with the Host');
  assert.equal(entry.version, lock.packages['node_modules/@deepseek-ai/dsh-llm'].version);
});

test('the policy is bounded, honours Retry-After and never retries quota or sign-in', () => {
  const policy = stepRetryPolicy();
  assert.deepEqual(Object.keys(policy).sort(), ['backoff', 'maxRetries', 'mode', 'retryableCodes']);
  assert.deepEqual(Object.keys(policy.backoff).sort(), ['initialDelayMs', 'jitterRatio', 'maxDelayMs']);
  assert.equal(policy.mode, 'normal');
  assert.ok(Number.isSafeInteger(policy.maxRetries) && policy.maxRetries >= 1 && policy.maxRetries <= 5);
  assert.ok(policy.backoff.initialDelayMs > 0 && policy.backoff.initialDelayMs <= policy.backoff.maxDelayMs);
  // A provider's Retry-After up to this bound is waited for; a longer one ends
  // the step and the learner-side recovery takes over (no multi-minute hang).
  assert.ok(policy.backoff.maxDelayMs >= 10000 && policy.backoff.maxDelayMs <= 30000);
  assert.ok(policy.backoff.jitterRatio >= 0 && policy.backoff.jitterRatio <= 1);
  assert.equal(new Set(policy.retryableCodes).size, policy.retryableCodes.length);
  for (const code of ['RATE_LIMIT', 'SERVER', 'TIMEOUT', 'TRANSPORT']) assert.ok(policy.retryableCodes.includes(code));
  for (const code of ['QUOTA', 'ACCOUNT_QUOTA', 'ACCOUNT_SIGN_IN_REQUIRED', 'ACCOUNT_TOKEN_INVALID', 'INVALID_REQUEST', 'MISSING_CREDENTIAL'])
    assert.ok(!policy.retryableCodes.includes(code), code);
  // Each registration gets its own copy; the shared constant stays frozen.
  policy.retryableCodes.push('X');
  assert.ok(!STEP_RETRY_POLICY.retryableCodes.includes('X'));
});
