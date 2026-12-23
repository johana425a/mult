// Offline checks for the chat failure owner and the silent-recovery policy.
// Node 22 strips the TypeScript types, so the shipped source modules are
// exercised directly; no build or node_modules is needed.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const web = path.join(root, 'upstream/DeepTutor/web');
const failure = await import(pathToFileURL(path.join(web, 'lib/learner-failure.ts')).href);
const policy = await import(pathToFileURL(path.join(web, 'lib/turn-recovery-policy.ts')).href);
const read = (relative) => fs.readFileSync(path.join(root, relative), 'utf8');

const {
  classifyTurnFailure, learnerFailureCopy, learnerNotice, learnerErrorText,
  LearnerFacingError, submissionFailureKind, learnerStoppedText,
} = failure;

const KINDS = ['connection', 'busy', 'incomplete', 'rejected', 'source_changed',
  'setup_changed', 'topic_changed', 'tool_unavailable', 'input_required', 'usage_limit',
  'setup_needed', 'model_missing', 'model_needed', 'too_long', 'image_unsupported',
  'unverified', 'limit_reached', 'unsent'];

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
    [{ content: 'MASTERY_BINDING_CHANGED: path archived' }, 'topic_changed', false],
    [{ content: 'SURFACE_TOOL_UNAVAILABLE: The selected tool could not be loaded.' }, 'tool_unavailable', false],
    [{ content: 'SURFACE_TOOL_UNAVAILABLE: x', retryable: true }, 'tool_unavailable', true],
    [{ content: 'HARNESS_INPUT_REQUIRED: Enter a question or attach a readable source.' }, 'input_required', false],
    [{ content: 'HARNESS_UNAVAILABLE: The shared execution service is not running.' }, 'service_down', true],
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
    [{ code: 'model_rate_or_quota_limit', retryable: false }, 'usage_limit', false],
    [{ code: 'model_rate_or_quota_limit', retryable: true }, 'busy', true],
    [{ code: 'insufficient_quota' }, 'usage_limit', false],
    [{ code: 'context_length_exceeded' }, 'too_long', false],
    [{ code: 'content_too_long', retryable: false }, 'too_long', false],
    [{ code: 'model_not_found', retryable: true }, 'model_missing', false],
    [{ code: 'AUTH', retryable: true }, 'setup_needed', false],
    [{ cause: 'model_selection_required', reason: 'start_turn_rejected', retryable: true }, 'model_needed', false],
    [{ code: 'QUOTA', retryable: true }, 'usage_limit', false],
    [{ code: 'image_input_unsupported', retryable: true }, 'image_unsupported', false],
    [{ code: 'model_vision_unsupported' }, 'image_unsupported', false],
    [{ code: 'model_tools_unsupported', retryable: true }, 'no_tools', false],
    [{ code: 'model_address_wrong', retryable: true }, 'address_wrong', false],
    [{ code: 'model_access_blocked', retryable: true }, 'blocked', false],
  ];
  for (const [input, kind, autoRetry] of cases) {
    const result = classifyTurnFailure(input);
    assert.equal(result.kind, kind, JSON.stringify(input));
    assert.equal(result.autoRetry, autoRetry, JSON.stringify(input));
  }
});

test('metadata.cause_code decides the kind before the code or the prose', () => {
  const expected = {
    execution_source_context_changed: ['source_changed', false],
    mastery_binding_changed: ['topic_changed', false],
    capability_finish_rejected: ['incomplete', true],
    surface_tool_unavailable: ['tool_unavailable', true],
    harness_unavailable: ['service_down', true],
    input_required: ['input_required', false],
  };
  for (const [cause, [kind, autoRetry]] of Object.entries(expected)) {
    // An old-style code and misleading prose must not win over the cause.
    const result = classifyTurnFailure({
      cause, code: 'internal_error', reason: 'start_turn_rejected',
      content: 'The worker executing this turn was lost', retryable: true,
    });
    assert.equal(result.kind, kind, cause);
    assert.equal(result.code, cause, cause);
    assert.equal(result.autoRetry, autoRetry, cause);
    assert.equal(classifyTurnFailure({ cause, retryable: false }).autoRetry, false, cause);
    assert.equal(classifyTurnFailure({ cause: cause.toUpperCase() }).kind, kind, cause);
  }
  // Unknown or malformed causes fall back to the older fields.
  assert.equal(classifyTurnFailure({ cause: 'brand_new_cause', code: 'worker_lost' }).kind, 'connection');
  assert.equal(classifyTurnFailure({ cause: { nested: true }, content: 'HARNESS_UNAVAILABLE: x' }).kind, 'service_down');
  // failureInputFromEvent reads the metadata of a terminal or protocol error.
  assert.deepEqual(failure.failureInputFromEvent({
    content: 'x', metadata: { cause_code: 'mastery_binding_changed', error_code: 'rejected', reason: 'start_turn_rejected', retryable: true },
  }), { cause: 'mastery_binding_changed', code: 'rejected', rejection: undefined,
    reason: 'start_turn_rejected', content: 'x', retryable: true });
  assert.deepEqual(failure.failureInputFromEvent(undefined), {
    cause: undefined, code: undefined, rejection: undefined, reason: undefined,
    content: undefined, retryable: undefined,
  });
  // A refused start from another window keeps the server's admission reason.
  assert.equal(classifyTurnFailure(failure.failureInputFromEvent({
    metadata: { reason: 'start_turn_rejected', rejection_reason: 'turn_in_progress', retryable: true },
  })).kind, 'in_progress');
  // An older server's generic code does not hide the specific code in its prose.
  assert.equal(classifyTurnFailure({ code: 'internal_error', content: 'MASTERY_BINDING_CHANGED: x' }).kind, 'topic_changed');
  assert.equal(classifyTurnFailure({ code: 'internal_error', content: 'boom' }).kind, 'incomplete');
  // A changed topic on an admission rejection keeps its own explanation.
  assert.equal(submissionFailureKind('mastery_binding_changed'), 'topic_changed');
  assert.equal(submissionFailureKind('input_required'), 'input_required');
});

test('every backend recovery and Harness model code is mapped', () => {
  const recovery = read('upstream/DeepTutor/deeptutor/services/llm/turn_recovery.py');
  const sets = [...recovery.matchAll(/_(?:TRANSIENT|REJECTED|AUTH|QUOTA)_CODES = frozenset\(([\s\S]*?)\)\n/g)]
    .flatMap((match) => [...match[1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1]));
  const failureCodes = [...recovery.match(/_FAILURE_CODES = \{([\s\S]*?)\}/)[1].matchAll(/"([a-z_]+)"/g)]
    .map((m) => m[1]);
  const harness = read('integration/model_failures.py');
  const runtime = read('integration/unified_model_runtime.py');
  const modelCodes = [...harness.matchAll(/code='([a-z_]+)'/g), ...runtime.matchAll(/'code': '(model_[a-z_]+)'/g),
    ...recovery.matchAll(/^[A-Z_]+ = "([a-z]+_[a-z_]+)"/gm)].map((m) => m[1]);
  const all = [...new Set([...sets, ...failureCodes, ...modelCodes])];
  assert.ok(all.length >= 25, String(all.length));
  for (const code of all) {
    assert.notEqual(classifyTurnFailure({ code }).code, 'unknown', code);
  }
  for (const code of ['model_rate_or_quota_limit', 'model_request_rejected',
    'model_connection_interrupted', 'execution_connection_interrupted', 'account_sign_in_required']) {
    assert.ok(all.includes(code), `${code} is still produced by the backend`);
  }
});

test('every failure line and toast the learner can see is calm', () => {
  const { calmToast, learnerActionErrorText, learnerActionNotice, looksRawForLearner } = failure;
  const raw = [
    'Could not load learning captures: Failed to fetch',
    'Open book failed: Book not found',
    'HTTP 500: Internal Server Error',
    'TypeError: Cannot read properties of undefined (reading "id")',
    '{"detail":"boom"}',
    'guidedLearning.errors.generic',
    'BOOK_REVISION_CONFLICT',
    'request failed with status code 502',
    'Traceback (most recent call last):',
  ];
  for (const language of ['zh-CN', 'en']) {
    for (const message of raw) {
      const shown = calmToast(message, 'error', language);
      assert.equal(shown.tone, 'info', message);
      assert.notEqual(shown.message, message, message);
      for (const pattern of RAW) assert.doesNotMatch(shown.message, pattern, message);
    }
  }
  // English server prose in a Chinese interface is replaced; calm text stays.
  assert.notEqual(calmToast('The book could not be generated right now.', 'error', 'zh').message,
    'The book could not be generated right now.');
  assert.equal(calmToast('书已保存。', 'success', 'zh').message, '书已保存。');
  assert.equal(calmToast('已切换到新的书。', 'error', 'zh').message, '已切换到新的书。');
  assert.equal(calmToast('Saved my_notes.pdf', 'info', 'en').message, 'Saved my_notes.pdf',
    'a plain notice with a file name is not rewritten');
  // Network failures read as a dropped connection; others as the action's line.
  assert.match(learnerActionErrorText(new TypeError('Failed to fetch'), 'save', 'zh'), /网络/);
  assert.equal(learnerActionErrorText(new Error('HTTP 500'), 'save', 'zh'), learnerActionNotice('save', 'zh'));
  assert.equal(learnerActionErrorText(new LearnerFacingError('这本书已经被删除了。'), 'open', 'zh'),
    '这本书已经被删除了。');
  for (const kind of ['load', 'save', 'delete', 'upload', 'open', 'import', 'create', 'generate', 'connect', 'action', 'nope']) {
    for (const language of ['zh', 'en']) {
      const text = learnerActionNotice(kind, language);
      assert.ok(text && !looksRawForLearner(text, language), `${kind} ${language}`);
    }
  }
});

test('learner surfaces show no raw error.message', () => {
  const swept = ['components/reading', 'components/workspaces', 'components/learning', 'components/space',
    'components/notebook', 'components/courses', 'components/partners', 'components/chat', 'components/memory',
    'components/visualize', 'components/knowledge', 'features/co-writer', 'app/(workspace)', 'hooks'];
  // Model/connection setup panels keep their diagnostics on purpose.
  const allowed = /HarnessConnect|AccessLevelControl|useEmbeddingModels|useImaConnection|WeixinQrLogin|ChannelOnboardingPanel|KbSettingsSection|PageIndexSettingsModal|FaceEditor|HarnessWorkspaceAgent/;
  const raw = /(\w+) instanceof Error\s*\?\s*\1\.message/;
  const offenders = [];
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else if (/\.(ts|tsx)$/.test(entry.name) && !allowed.test(full) && raw.test(fs.readFileSync(full, 'utf8'))) {
        offenders.push(path.relative(web, full));
      }
    }
  };
  for (const dir of swept) walk(path.join(web, dir));
  for (const file of ['components/Mermaid.tsx', 'components/Geogebra.tsx', 'lib/book-errors.ts']) {
    if (raw.test(read(`upstream/DeepTutor/web/${file}`))) offenders.push(file);
  }
  assert.deepEqual(offenders, []);
  const toasts = read('upstream/DeepTutor/web/components/common/ToastViewport.tsx');
  assert.match(toasts, /calmToast\(/);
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

test('a used-up balance is named, with what helps', () => {
  const service = read('upstream/DeepTutor/deeptutor/services/llm/turn_recovery.py');
  const quota = service.match(/\n {4}"quota": \{([\s\S]*?)\n {4}\}/)[1];
  const said = [...quota.matchAll(/"(?:en|zh|ja)": "([^"]+)"/g)].map(([, text]) => text);
  assert.equal(said.length, 3);
  for (const content of said) {
    // The page knows by its words that to try again at once is of no use.
    assert.deepEqual(classifyTurnFailure({ code: 'model_rate_or_quota_limit', retryable: true, content }),
      { kind: 'usage_limit', autoRetry: false, code: 'model_rate_or_quota_limit' });
  }
  for (const [language, words] of [['zh-CN', ['余额', '充值', '换一个模型']], ['en', ['balance', 'Top up', 'another model']]]) {
    const { text } = learnerFailureCopy({ kind: 'usage_limit', language });
    for (const word of words) assert.ok(text.includes(word), `${word}: ${text}`);
  }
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
              const actionable = canRetry && !failure.isSelfExplainedKind(kind);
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
  // A specific kind on an unsent message still names the action it performs.
  const topic = learnerFailureCopy({ kind: 'topic_changed', language: 'zh', canRetry: true, action: 'resend' });
  assert.equal(topic.actionLabel, '重新发送');
  assert.match(topic.text, /新的目标/);
  assert.match(topic.text, /重新发送/);
  // A kind this build does not know (a newer persisted value) is still calm.
  assert.ok(learnerFailureCopy({ kind: 'from_the_future', language: 'zh' }).text.includes('没完成'));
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
    hasPartialContent: false, hasSideEffects: false, isSelected: true, isStreaming: false,
    hasPendingUserInput: false, cancelled: false, online: true,
  };
  assert.equal(policy.shouldAutoRetryFailedTurn(base), true);
  for (const [field, value] of Object.entries({
    failureAllowsAutoRetry: false, hasRequestSnapshot: false, alreadyRetried: true,
    hasPartialContent: true, hasSideEffects: true, isSelected: false, isStreaming: true,
    hasPendingUserInput: true, cancelled: true, online: false,
  })) {
    assert.equal(policy.shouldAutoRetryFailedTurn({ ...base, [field]: value }), false, field);
  }
  // A caller that does not say whether the attempt had side effects is not
  // retried: the policy fails closed.
  const { hasSideEffects, ...unknown } = base;
  assert.equal(hasSideEffects, false);
  assert.equal(policy.decideAutoRetry(unknown), 'skip');
});

test('auto_retry:false and side_effects:true from the server forbid a silent retry', () => {
  for (const extra of [{ autoRetry: false }, { sideEffects: true }]) {
    for (const input of [
      { code: 'worker_lost', retryable: true },
      { cause: 'harness_unavailable' },
      { code: 'internal_error' },
      { content: 'SURFACE_TOOL_UNAVAILABLE: x', retryable: true },
    ]) {
      const result = classifyTurnFailure({ ...input, ...extra });
      assert.equal(result.autoRetry, false, JSON.stringify({ ...input, ...extra }));
      // The kind (and so the calm line) is unchanged.
      assert.equal(result.kind, classifyTurnFailure(input).kind);
    }
  }
  // Permissive values never widen what the table allows.
  assert.equal(classifyTurnFailure({ code: 'provider_rejected', retryable: false, autoRetry: true }).autoRetry, false);
  assert.equal(classifyTurnFailure({ code: 'worker_lost', autoRetry: true, sideEffects: false }).autoRetry, true);
  const fromEvent = failure.failureInputFromEvent({
    content: '', metadata: { error_code: 'worker_lost', retryable: true, auto_retry: false, side_effects: true },
  });
  assert.equal(fromEvent.autoRetry, false);
  assert.equal(fromEvent.sideEffects, true);
  assert.equal(classifyTurnFailure(fromEvent).autoRetry, false);
});

test('a failed tail that ran tools, showed a card or carries attachments has side effects', () => {
  const visible = (text) => text.trim().length > 0;
  const user = { role: 'user', content: 'q', requestSnapshot: { content: 'q' } };
  const terminal = (metadata = {}) => ({
    type: 'error', content: '', metadata: { turn_terminal: true, retryable: true, error_code: 'worker_lost', ...metadata },
  });
  const tail = (extra) => policy.inspectFailedTail([user, { role: 'assistant', content: '', events: [terminal()], ...extra }], visible);
  // Plain empty failure: no side effects, still retried once.
  const plain = tail({});
  assert.equal(plain.sideEffects, false);
  assert.equal(plain.partial, false);
  assert.equal(policy.inspectFailedTail([user, { role: 'assistant', content: '', events: [] }], visible).sideEffects, false);
  for (const [label, events] of [
    ['tool_call', [{ type: 'tool_call', content: '', metadata: { call_id: 'c' } }]],
    ['tool_result', [{ type: 'tool_result', content: 'ok', metadata: { call_id: 'c' } }]],
    ['wait_for_input', [{ type: 'wait_for_input', content: '', metadata: {} }]],
    ['result', [{ type: 'result', content: '', metadata: {} }]],
    ['ask_user draft', [{ type: 'progress', content: '', metadata: { ask_user_draft: { questions: [] } } }]],
    ['ask_user resolved', [{ type: 'progress', content: '', metadata: { ask_user_resolved: true } }]],
    ['card event', [{ type: 'mastery_card', content: '', metadata: {} }]],
  ]) {
    const failed = tail({ events: [...events, terminal()] });
    assert.ok(failed, label);
    assert.equal(failed.sideEffects, true, label);
  }
  assert.equal(tail({ attachments: [{ filename: 'a.png' }] }).sideEffects, true, 'attachments');
  for (const metadata of [{ auto_retry: false }, { side_effects: true }]) {
    const failed = tail({ events: [terminal(metadata)] });
    assert.equal(failed.sideEffects, true, JSON.stringify(metadata));
    assert.equal(classifyTurnFailure(failed.failureInput).autoRetry, false, JSON.stringify(metadata));
  }
  // Permissive server values do not mark a plain failure.
  assert.equal(tail({ events: [terminal({ auto_retry: true, side_effects: false })] }).sideEffects, false);
  // An orphaned failed turn carries the same flags.
  const orphan = policy.inspectFailedTail([{ ...user, orphanedFailedTurn: {
    failure_code: 'worker_lost', retryable: true, side_effects: true } }], visible);
  assert.equal(orphan.sideEffects, true);
  assert.equal(classifyTurnFailure(orphan.failureInput).autoRetry, false);
});

test('an unreadable transcript never regenerates a saved question blind', () => {
  const decide = policy.decideUnreadableTranscript;
  assert.equal(decide({ savedUserRow: false, isRecheck: false }), 'resend_unsaved');
  assert.equal(decide({ savedUserRow: false, isRecheck: true }), 'resend_unsaved');
  assert.equal(decide({ savedUserRow: true, isRecheck: false }), 'recheck_later');
  assert.equal(decide({ savedUserRow: true, isRecheck: true }), 'keep_calm_line');
  assert.ok(policy.RESEND_RECHECK_DELAY_MS >= policy.AUTO_RETRY_DELAY_MS);
  const adapter = read('upstream/DeepTutor/web/features/chat/ChatStateAdapter.tsx');
  const catchBlock = adapter.slice(adapter.indexOf('remote = await getSession(session.sessionId);'),
    adapter.indexOf('} finally {', adapter.indexOf('remote = await getSession(session.sessionId);')));
  assert.match(catchBlock, /decideUnreadableTranscript/);
  assert.doesNotMatch(catchBlock, /regenerateLastMessage/);
  assert.match(adapter, /hasSideEffects: failed\.sideEffects/);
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
  const module = await import(pathToFileURL(path.join(web, 'features/chat/transport/reconnect-policy.ts')).href);
  const { shouldReconnect } = module;
  assert.equal(shouldReconnect({ attempt: 5, activeTurnId: null, pageVisible: true }), false);
  assert.equal(shouldReconnect({ attempt: 5, activeTurnId: null, pageVisible: true, pendingCommands: 1 }), true);
  assert.equal(shouldReconnect({ attempt: 8, activeTurnId: null, pageVisible: true, pendingCommands: 1 }), false);
  assert.equal(shouldReconnect({ attempt: 0, activeTurnId: null, pageVisible: false, pendingCommands: 1 }), true);
  assert.equal(shouldReconnect({ attempt: 0, activeTurnId: null, pageVisible: false }), false);
  assert.equal(shouldReconnect({ attempt: 99, activeTurnId: 't1', pageVisible: false }), true);
});

test('the names of a provider failure reach the page (tests/fixtures/model_failures.json)', () => {
  const examples = JSON.parse(fs.readFileSync(new URL('./fixtures/model_failures.json', import.meta.url), 'utf8'));
  for (const { code, again, page } of examples.cases)
    assert.equal(classifyTurnFailure({ code, retryable: again !== 'never' }).kind, page, code);
  for (const { code, page } of examples.library) assert.equal(classifyTurnFailure({ code }).kind, page, code);
  assert.equal(classifyTurnFailure({ cause: 'spending_limit_reached', retryable: true }).kind, 'limit_reached');
  assert.equal(classifyTurnFailure({ cause: 'spending_limit_reached', retryable: true }).autoRetry, false);
  const circles = classifyTurnFailure({ code: 'model_repeats_itself', cause: 'model_repeats_itself', retryable: true });
  assert.deepEqual([circles.kind, circles.autoRetry], ['repeating', false]);
  for (const [code, kind, words] of [['model_output_limit', 'too_much', /发送「继续」/], ['empty_response', 'no_answer', /空白内容/]]) {
    const failure = classifyTurnFailure({ code, cause: code, retryable: true });
    assert.deepEqual([failure.kind, failure.autoRetry], [kind, false]);
    assert.match(learnerFailureCopy({ kind, language: 'zh' }).text, words);
  }
  const full = classifyTurnFailure({ code: 'start_turn_rejected', cause: 'disk_full', retryable: true });
  assert.deepEqual([full.kind, full.autoRetry], ['disk_full', false]);
  assert.match(learnerFailureCopy({ kind: full.kind, language: 'zh' }).text, /硬盘满了/);
  for (const [rejection, kind, words] of [['workspace_folder_missing', 'folder_missing', /接上它所在的磁盘/],
    ['workspace_folder_read_only', 'folder_read_only', /写保护/]]) {
    const refused = classifyTurnFailure({ reason: 'start_turn_rejected', rejection, retryable: true });
    assert.deepEqual([refused.kind, refused.autoRetry], [kind, false]);
    assert.match(learnerFailureCopy({ kind: refused.kind, language: 'zh' }).text, words);
  }
});
