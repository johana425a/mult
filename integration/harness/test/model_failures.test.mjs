/** The Host names a failure as the backend does (ADR 0101): the same examples as tests/test_model_failures_shared.py. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { failureDetails, libraryFailure, ProviderError } from '../model_failures.mjs';
import { failureInfo } from '../protocol.mjs';

const examples = JSON.parse(await readFile(new URL('../../../tests/fixtures/model_failures.json', import.meta.url), 'utf8'));

test('a provider failure has the same name, scope and next step as in the backend', () => {
  for (const { status, text, code, again, scope, wait_ms } of examples.cases) {
    const details = failureDetails(new ProviderError(text, { status }));
    assert.deepEqual({ code: details.code, again: details.again, scope: details.scope }, { code, again, scope }, text);
    assert.equal(details.retry_after_ms, wait_ms, text);
  }
});

test('the names of the library mean the same failures', () => {
  for (const { code, name } of examples.library) assert.equal(libraryFailure({ code }).code, name, code);
  assert.equal(libraryFailure({ code: 'QUOTA' }).again, 'never');
  assert.equal(libraryFailure({ code: 'RATE_LIMIT', message: 'HTTP 429' }).again, 'later');
  // The features that ask through the DeepSeek endpoint learn the reason too.
  assert.match(failureInfo({ code: 'CONTEXT_WINDOW_EXCEEDED', message: 'maximum context length is 1000 tokens' }).message, /exceeds the context window.* 1000 tokens/);
  assert.equal(failureInfo({ code: 'SERVER' }).status, 503);
});
