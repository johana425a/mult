// OpenMAIC classroom dialogue: the one silent retry (components/chat/classroom-retry.ts).
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const retry = await import(pathToFileURL(path.join(root, 'upstream/OpenMAIC/components/chat/classroom-retry.ts')).href);

test('transient classroom failures are retryable, permanent ones are not', () => {
  const yes = [new Error('Pi chat request failed: 502'), new Error('Pi chat request failed: 503'),
    new Error('Pi chat request failed: 429'), new TypeError('Failed to fetch'),
    new Error('Pi chat response body is empty'), new Error('network error'), 'socket hang up'];
  const no = [new Error('Pi chat request failed: 400'), new Error('Pi chat request failed: 401'),
    new Error('Pi chat request failed: 422'), new Error('Invalid API key'),
    new Error('insufficient_quota'), new DOMException('Aborted', 'AbortError')];
  for (const error of yes) assert.equal(retry.classroomFailureRetryable(error), true, String(error));
  for (const error of no) assert.equal(retry.classroomFailureRetryable(error), false, String(error));
  assert.equal(retry.classroomFailureRetryable(new Error('Pi chat request failed: 502'), true), false,
    'a learner-facing explanation (changed whiteboard) is never retried');
  assert.equal(retry.classroomFailureRetryable(undefined), true);
});

test('only one retry, only before anything reached the screen', () => {
  const base = { retryable: true, accepted: false, before: '2:a:10:0:active', after: '2:a:10:0:active',
    superseded: false, online: true, attempts: 0 };
  assert.equal(retry.shouldRetryClassroomRequest(base), true);
  for (const [field, value] of Object.entries({ retryable: false, accepted: true, after: '3:b:40:0:active',
    superseded: true, online: false, attempts: 1 })) {
    assert.equal(retry.shouldRetryClassroomRequest({ ...base, [field]: value }), false, field);
  }
  assert.ok(retry.CLASSROOM_RETRY_DELAY_MS > 0 && retry.CLASSROOM_RETRY_DELAY_MS < 5000);
});

test('progress marks change when a reply, a tool call or the status changes', () => {
  const session = { messages: [{ id: 'u1', parts: [{ type: 'text', text: '问题' }] }], toolCalls: [], status: 'active' };
  const before = retry.classroomProgressMark(session);
  assert.equal(retry.classroomProgressMark(structuredClone(session)), before);
  assert.notEqual(retry.classroomProgressMark({ ...session, messages: [...session.messages, { id: 'a1', parts: [] }] }), before);
  assert.notEqual(retry.classroomProgressMark({ ...session, toolCalls: [{}] }), before);
  assert.notEqual(retry.classroomProgressMark({ ...session, status: 'error' }), before);
  assert.equal(retry.classroomProgressMark(undefined), '');
  const circular = { id: 'x', parts: [] };
  circular.parts.push(circular);
  assert.equal(typeof retry.classroomProgressMark({ messages: [circular] }), 'string');
});

test('the classroom hook routes both send and resume through the one retry', () => {
  const source = fs.readFileSync(path.join(root, 'upstream/OpenMAIC/components/chat/use-chat-sessions.ts'), 'utf8');
  assert.equal((source.match(/await runWithClassroomRetry\(/g) || []).length, 2);
  assert.match(source, /shouldRetryClassroomRequest\(/);
  assert.doesNotMatch(source, /`Error: \$\{/);
});
