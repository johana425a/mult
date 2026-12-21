import test from 'node:test';
import assert from 'node:assert/strict';
import { executionError } from '../execution_errors.mjs';

test('transient transport and adapter failures are labelled retryable', () => {
  for (const code of ['ECONNRESET', 'ETIMEDOUT', 'ECONNREFUSED', 'EPIPE', 'UND_ERR_SOCKET',
    'MODEL_OVERLOADED', 'model_connection_interrupted', 'execution_connection_interrupted']) {
    assert.equal(executionError({ code, message: 'x' }).retryable, true, code);
  }
  for (const status of [408, 429, 500, 502, 503, 504]) {
    assert.equal(executionError({ code: 'SERVER', message: `HTTP ${status} upstream` }).retryable, true, String(status));
  }
  assert.equal(executionError({ code: 'X', message: 'y', retryable: true }).retryable, true);
});

test('request, process and unknown failures stay non-retryable and redact credentials', () => {
  assert.equal(executionError({ code: 'SERVER', message: 'HTTP 400 bad' }).retryable, false);
  assert.equal(executionError({ code: 'PROCESS_TIMEOUT', message: 'slow' }).retryable, false);
  const failure = executionError(new Error('Bearer sk-abcdefghijklmnop failed'));
  assert.equal(failure.retryable, false);
  assert.equal(failure.code, 'EXECUTION_FAILED');
  assert.doesNotMatch(failure.message, /sk-abcdefghijklmnop/);
});
