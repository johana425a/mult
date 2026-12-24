/** The Host names a failure as the backend does (ADR 0101): the same examples as tests/test_model_failures_shared.py. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { statedWindow } from '../compaction.mjs';
import { failureDetails, isFull, libraryFailure, ModelFailure, ProviderError, refusalStatus } from '../model_failures.mjs';
import { checkedDeepSeekStream, failureInfo } from '../protocol.mjs';

const examples = JSON.parse(await readFile(new URL('../../../tests/fixtures/model_failures.json', import.meta.url), 'utf8'));

test('a provider failure has the same name, scope and next step as in the backend', () => {
  for (const { status, text, code, again, scope, wait_ms, window } of examples.cases) {
    const details = failureDetails(new ProviderError(text, { status }));
    assert.deepEqual({ code: details.code, again: details.again, scope: details.scope }, { code, again, scope }, text);
    assert.equal(details.retry_after_ms, wait_ms, text);
    if (window) assert.equal(statedWindow(details.message), window, text);
  }
});

test('a refusal with the status 200 is known as one, and an answer is not', () => {
  for (const { answer, status, code } of examples.answers_with_status_200) {
    const text = JSON.stringify(answer);
    assert.equal(refusalStatus(answer), status, text);
    if (code) assert.equal(failureDetails(new ProviderError(text, { status })).code, code, text);
  }
});

test('only a limit of requests at one time makes work give its place away', () => {
  const says = (text, status = 429) => isFull(new ModelFailure({ message: 'The model service is busy.' }, new ProviderError(text, { status })));
  for (const text of ['Your account org-x request reached organization max concurrency: 1, please try again after 1 seconds',
    '{"error":{"code":"1302","message":"您的账户已达到速率限制，请您控制请求频率"}}', '您当前使用该API的并发数过高，请降低并发，或联系客服增加限额。',
    'Number of concurrent connections has exceeded your rate limit', 'Concurrency limit exceeded for user, please retry later',
    'Concurrency limit reached for requests']) assert.equal(says(text), true, text);
  for (const text of ['Rate limit reached for requests', 'Your account org-x request reached organization max RPM: 3, please try again after 1 seconds',
    'Rate limit reached for `m` on tokens per min (TPM): Limit 30000, Used 29000, Requested 13020.', '{"error":{"code":"1305","message":"该模型当前访问量过大，请您稍后再试"}}',
    'You exceeded your current quota, please check your plan and billing details']) assert.equal(says(text), false, text);
  assert.equal(says('concurrency', 500), false);
});

test('the names of the library mean the same failures', () => {
  for (const { code, name } of examples.library) assert.equal(libraryFailure({ code }).code, name, code);
  assert.equal(libraryFailure({ code: 'QUOTA' }).again, 'never');
  assert.equal(libraryFailure({ code: 'RATE_LIMIT', message: 'HTTP 429' }).again, 'later');
  // The features that ask through the DeepSeek endpoint learn the reason too.
  assert.match(failureInfo({ code: 'CONTEXT_WINDOW_EXCEEDED', message: 'maximum context length is 1000 tokens' }).message, /exceeds the context window.* 1000 tokens/);
  assert.equal(failureInfo({ code: 'SERVER' }).status, 503);
});

test('the DeepSeek library does not say that nothing was reached, so the Host does', async () => {
  const read = async (failure, ...before) => {
    const stream = (async function* () { yield* before; yield { type: 'finish', reason: { kind: 'error', failure } }; })();
    for await (const chunk of checkedDeepSeekStream(stream)) if (chunk.type === 'finish') return chunk.reason.failure;
  };
  const nothing = { code: 'TRANSPORT', message: 'DeepSeek Messages transport failed' };
  const failed = await read(nothing);
  // The step is repeated as before: that goes by the code.
  assert.deepEqual([failed.code, libraryFailure(failed).code, libraryFailure(failed).retryable], ['TRANSPORT', 'model_unreachable', true]);
  const broke = { code: 'TRANSPORT', message: 'DeepSeek stream ended before the answer was complete' };
  assert.equal(await read(broke), broke);
  // Some words had come: the connection broke, the service was reached.
  assert.equal(await read(nothing, { type: 'text-delta', text: 'Half' }), nothing);
});
