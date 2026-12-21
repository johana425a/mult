// Offline checks for the chat failure owner and the silent-recovery policy.
// Node 22 strips the TypeScript types, so the shipped source modules are
// exercised directly; no build or node_modules is needed.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const web = path.join(root, 'upstream/DeepTutor/web');
const failure = await import(path.join(web, 'lib/learner-failure.ts'));
const policy = await import(path.join(web, 'lib/turn-recovery-policy.ts'));
const read = (relative) => fs.readFileSync(path.join(root, relative), 'utf8');

const {
  classifyTurnFailure, learnerFailureCopy, learnerNotice, learnerErrorText,
  LearnerFacingError, submissionFailureKind, learnerStoppedText,
} = failure;

const KINDS = ['connection', 'busy', 'incomplete', 'rejected', 'source_changed',
  'setup_changed', 'setup_needed', 'unsent'];

test('every TurnFailureCode of the turn protocol has a learner kind', () => {
  const protocol = read('upstream/DeepTutor/web/contracts/generated/turn-protocol.ts');
  const union = protocol.match(/export type TurnFailureCode =([^;]+);/)[1];
  const codes = [...union.matchAll(/"([a-z_]+)"/g)].map((match) => match[1]);
  assert.ok(codes.length >= 7);
  for (const code of codes) {
    const result = classifyTurnFailure({ code });
    assert.notEqual(result.code, 'unknown', code);
    assert.ok(KINDS.includes(result.kind), code);
  }
});

test('backend codes and DeepSteam prefixes map to the documented kinds', () => {
  const cases = [
    [{ code: 'worker_lost', retryable: true }, 'connection', true],
    [{ code: 'lease_lost' }, 'connection', true],
    [{ code: 'server_shutdown' }, 'connection', true],
    [{ code: 'provider_unavailable', retryable: true }, 'busy', true],
    [{ code: 'coordination_unavailable' }, 'busy', true],
    [{ code: 'internal_error' }, 'incomplete', true],
    [{ code: 'provider_rejected', retryable: false }, 'rejected', false],
    [{ code: 'execution_source_context_changed', retryable: false }, 'source_changed', false],
    [{ content: 'CAPABILITY_FINISH_REJECTED: Required teaching or reading steps have not completed.' }, 'incomplete', true],
    [{ content: 'MASTERY_BINDING_CHANGED: path archived' }, 'setup_changed', false],
    [{ content: 'SURFACE_TOOL_UNAVAILABLE: The selected tool could not be loaded.' }, 'setup_changed', false],
    [{ content: 'HARNESS_UNAVAILABLE: The shared execution service is not running.' }, 'busy', true],
    [{ content: 'TOOL_BUDGET exhausted' }, 'incomplete', true],
    [{ content: 'raise ReadingRevisionConflict(language)' }, 'source_changed', false],
    [{ content: '当前引用的字幕或资料已更新。请重新打开当前视频或文档，再发送问题；原有聊天和笔记仍然保留。' }, 'source_changed', false],
    [{ content: 'The referenced transcript or material has changed. Reopen it.' }, 'source_changed', false],
    [{ content: 'The model provider rejected this request as invalid. Retrying will not help.' }, 'rejected', false],
    [{ content: 'The model provider did not complete this request. Check the connection.' }, 'busy', true],
    [{ content: 'The worker executing this turn was lost; regenerate to retry' }, 'connection', true],
    [{ reason: 'start_turn_rejected', content: 'anything' }, 'unsent', false],
    [{ code: 'MODEL_OVERLOADED' }, 'busy', true],
    [{ code: 'ACCOUNT_SIGN_IN_REQUIRED' }, 'setup_needed', false],
    [{ code: 'connection_lost' }, 'connection', true],
    [{ code: 'turn_lost' }, 'connection', true],
    // codes from deeptutor/services/llm/turn_recovery.py
    [{ code: 'execution_connection_interrupted', retryable: true }, 'connection', true],
    [{ code: 'model_rate_or_quota_limit', retryable: false }, 'setup_needed', false],
    [{ code: 'context_length_exceeded' }, 'rejected', false],
  ];
  for (const [input, kind, autoRetry] of cases) {
    const result = classifyTurnFailure(input);
    assert.equal(result.kind, kind, JSON.stringify(input));
    assert.equal(result.autoRetry, autoRetry, JSON.stringify(input));
  }
});

test('the server saying retryable:false always wins', () => {
  assert.equal(classifyTurnFailure({ code: 'worker_lost', retryable: false }).autoRetry, false);
  assert.equal(classifyTurnFailure({ code: 'internal_error', retryable: false }).autoRetry, false);
});

test('unknown failures and empty input still get a kind', () => {
  assert.deepEqual(classifyTurnFailure({ content: 'Traceback (most recent call last): boom' }),
    { kind: 'incomplete', autoRetry: true, code: 'unknown' });
  assert.equal(classifyTurnFailure().kind, 'incomplete');
  assert.equal(classifyTurnFailure({ code: 42, content: null }).kind, 'incomplete');
});

test('the owner-specified sentence after an automatic retry', () => {
  assert.equal(
    learnerFailureCopy({ kind: 'connection', language: 'zh-CN', autoRetried: true, canRetry: true }).text,
    '这次回复没完成，我已经自动重试了。点「重新生成」再试一次。',
  );
  assert.equal(
    learnerFailureCopy({ kind: 'busy', language: 'en', autoRetried: true, canRetry: true }).text,
    "This reply didn't finish, and I already retried it automatically. Tap Regenerate to try again.",
  );
});

const RAW = [
  /[A-Z]{3,}_[A-Z]{3,}/, // FAILURE_CODES
  /\b[a-z]+_[a-z]+\b/, // snake_case codes
  /\b[a-zA-Z]+\.[a-zA-Z]+\.[a-zA-Z]+\b/, // i18n keys
  /Error\b|Traceback|undefined|null|\{\{|https?:/,
];

test('no copy combination shows a code, key, stack or empty text', () => {
  for (const kind of KINDS) {
    for (const language of ['zh', 'zh-CN', 'en', 'en-US', undefined, 'fr']) {
      for (const autoRetried of [false, true]) {
        for (const partial of [false, true]) {
          for (const empty of [false, true]) {
            for (const canRetry of [false, true]) {
              const copy = learnerFailureCopy({ kind, language, autoRetried, partial, empty, canRetry });
              const label = JSON.stringify({ kind, language, autoRetried, partial, empty, canRetry });
              assert.ok(copy.text.trim().length > 4, label);
              assert.ok(copy.actionLabel.trim(), label);
              for (const pattern of RAW) assert.doesNotMatch(copy.text, pattern, label);
              const zh = String(language || '').startsWith('zh');
              assert.equal(/[\u4e00-\u9fff]/.test(copy.text), zh, label);
              const hinted = copy.text.includes(copy.actionLabel);
              const actionable = canRetry && kind !== 'source_changed' && kind !== 'setup_needed';
              assert.equal(hinted, actionable, label);
            }
          }
        }
      }
    }
  }
});

test('partial answers are described as kept, never as lost', () => {
  const copy = learnerFailureCopy({ kind: 'connection', language: 'zh', partial: true, canRetry: true });
  assert.match(copy.text, /保留/);
  assert.match(learnerFailureCopy({ kind: 'incomplete', language: 'en', partial: true }).text, /kept/);
});

test('unsent messages say "send again", even after an automatic resend', () => {
  assert.equal(submissionFailureKind('connection_unavailable'), 'unsent');
  assert.equal(submissionFailureKind('start_turn_rejected'), 'unsent');
  assert.equal(submissionFailureKind(undefined), 'unsent');
  assert.equal(submissionFailureKind('execution_source_context_changed'), 'source_changed');
  const zh = learnerFailureCopy({ kind: 'unsent', language: 'zh', autoRetried: true, canRetry: true });
  assert.equal(zh.actionLabel, '重新发送');
  assert.match(zh.text, /自动重发/);
  assert.equal(learnerFailureCopy({ kind: 'unsent', language: 'en', canRetry: true }).actionLabel, 'Send again');
});

test('caught errors on conversation paths are replaced unless learner-facing', () => {
  for (const kind of ['session_open', 'mode_change', 'model_save', 'answer_confirm', 'regenerate_declined', 'summary_action']) {
    for (const language of ['zh', 'en']) {
      const text = learnerNotice(kind, language);
      for (const pattern of RAW) assert.doesNotMatch(text, pattern, kind);
    }
  }
  assert.equal(learnerErrorText(new Error('HTTP 500: Internal Server Error'), 'session_open', 'en'),
    learnerNotice('session_open', 'en'));
  assert.equal(learnerErrorText('TypeError: Failed to fetch', 'mode_change', 'zh'),
    learnerNotice('mode_change', 'zh'));
  assert.equal(learnerErrorText(new LearnerFacingError('这个会话属于另一个主题。'), 'session_open', 'zh'),
    '这个会话属于另一个主题。');
  assert.equal(learnerStoppedText('zh'), '已停止。');
});

test('silent retry happens once, only when nothing can be lost', () => {
  const base = {
    failureAllowsAutoRetry: true, hasRequestSnapshot: true, alreadyRetried: false,
    hasPartialContent: false, isSelected: true, isStreaming: false,
    hasPendingUserInput: false, cancelled: false, online: true,
  };
  assert.equal(policy.shouldAutoRetryFailedTurn(base), true);
  for (const [field, value] of Object.entries({
    failureAllowsAutoRetry: false, hasRequestSnapshot: false, alreadyRetried: true,
    hasPartialContent: true, isSelected: false, isStreaming: true,
    hasPendingUserInput: true, cancelled: true, online: false,
  })) {
    assert.equal(policy.shouldAutoRetryFailedTurn({ ...base, [field]: value }), false, field);
  }
});

test('retry cooldown prevents a loop even if the snapshot is rebuilt', () => {
  const now = 1_000_000;
  assert.equal(policy.withinCooldown(undefined, now), false);
  assert.equal(policy.withinCooldown(now - 1_000, now), true);
  assert.equal(policy.withinCooldown(now - policy.AUTO_RETRY_COOLDOWN_MS, now), false);
  assert.ok(policy.AUTO_RETRY_DELAY_MS > 0 && policy.AUTO_RETRY_DELAY_MS < 5_000);
});

test('a start that never got a turn id releases the composer', () => {
  const decide = policy.decideStalledTurn;
  assert.deepEqual(decide({ idleWithoutTurnId: false, hasSessionId: true, idleTicks: 5 }), { kind: 'wait' });
  assert.deepEqual(decide({ idleWithoutTurnId: true, hasSessionId: true, idleTicks: 1 }), { kind: 'reconcile' });
  assert.deepEqual(decide({ idleWithoutTurnId: true, hasSessionId: false, idleTicks: 1 }), { kind: 'wait' });
  assert.deepEqual(decide({ idleWithoutTurnId: true, hasSessionId: false, idleTicks: 2 }), { kind: 'release_unsent' });
  assert.equal(policy.decideReconcileOutcome(true), 'reload');
  assert.equal(policy.decideReconcileOutcome(false), 'end_failed');
});

test('chat surfaces no longer show raw failure text or error toasts', () => {
  const list = read('upstream/DeepTutor/web/features/chat/messages/ChatMessageList.tsx');
  assert.doesNotMatch(list, /turnErrorKey|guidedLearning\.errors/);
  assert.match(list, /classifyTurnFailure/);
  const adapter = read('upstream/DeepTutor/web/features/chat/ChatStateAdapter.tsx');
  assert.doesNotMatch(adapter, /Connection lost while generating|Couldn't reach the server/);
  assert.doesNotMatch(adapter, /Model selection could not be saved/);
  assert.match(adapter, /scheduleAutoRetry\(record\.key\)/);
  const workspace = read('upstream/DeepTutor/web/features/chat/components/ChatWorkspace.tsx');
  assert.doesNotMatch(workspace, /COMMAND_CONFIRMATION_FAILED\), \{ tone: "error"/);
  assert.doesNotMatch(workspace, /error instanceof Error \? error\.message/);
  const classroom = read('upstream/OpenMAIC/components/chat/use-chat-sessions.ts');
  assert.doesNotMatch(classroom, /`Error: \$\{/);
  assert.match(classroom, /learnerChatErrorMessage\(error, t\)/);
});

test('a pending start keeps reconnecting through a backend restart', async () => {
  const module = await import(path.join(web, 'features/chat/transport/reconnect-policy.ts'));
  const { shouldReconnect } = module;
  assert.equal(shouldReconnect({ attempt: 5, activeTurnId: null, pageVisible: true }), false);
  assert.equal(shouldReconnect({ attempt: 5, activeTurnId: null, pageVisible: true, pendingCommands: 1 }), true);
  assert.equal(shouldReconnect({ attempt: 8, activeTurnId: null, pageVisible: true, pendingCommands: 1 }), false);
  assert.equal(shouldReconnect({ attempt: 0, activeTurnId: null, pageVisible: false, pendingCommands: 1 }), true);
  assert.equal(shouldReconnect({ attempt: 0, activeTurnId: null, pageVisible: false }), false);
  assert.equal(shouldReconnect({ attempt: 99, activeTurnId: 't1', pageVisible: false }), true);
});
