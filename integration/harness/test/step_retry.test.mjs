/** The Host retries one failed model step (429, 503, timeout) instead of
 * ending the learner's task. The official plugin needs no network here; this
 * checks the wiring and that the policy passes the plugin's own validation
 * rules (packages/llm/llm/src/retry-policy.ts). */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { STEP_RETRY_POLICY, stepRetryPolicy } from '../step_retry.mjs';

const here = new URL('../', import.meta.url);
const source = await readFile(new URL('host.mjs', here), 'utf8');

test('the official step-retry plugin is mounted and both DeepSeek routes use the policy', () => {
  assert.match(source, /import \* as LlmRetry from '@deepseek-ai\/dsh-llm-retry';/);
  assert.match(source, /await ctx\.plugin\(LlmRetry\);/);
  assert.match(source, /ctx\.plugin\(AccountLlm, \{[^}]*retryPolicy: stepRetryPolicy\(\) \}\)/);
  assert.match(source, /ctx\.plugin\(ApiKeyLlm, \{[^}]*retryPolicy: stepRetryPolicy\(\) \}\)/);
  assert.doesNotMatch(source, /AccountLlm, \{[^}]*maxRetries: 0/);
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
