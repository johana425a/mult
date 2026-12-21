// The chat-control rules that used to ship only as text patches on the
// minified r11.6 bundle (scripts/patch_chat_controls.py v1..v10 and
// scripts/patch_chat_consent.py) are now pure modules in the web source.
// This drives those modules directly, the same way the adapter, the chat
// page and the question card call them.
import test from 'node:test';
import assert from 'node:assert/strict';
import { register } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

register(new URL('./web-ts-hooks.mjs', import.meta.url));

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const web = (relative) => path.join(root, 'upstream/DeepTutor/web', relative);
const controls = await import(web('features/chat/model/chat-controls.ts'));
const access = await import(web('lib/workspace-access-views.ts'));
const tools = await import(web('lib/chat-tool-scope.ts'));
const consent = await import(web('components/chat/home/permission-card.ts'));
const branches = await import(web('lib/message-branches.ts'));

function resetAccess() {
  delete globalThis.__deepSteamAccessViews;
  delete globalThis.__deepSteamSubmissionAccess;
}

// ------------------------------------------------------------------ v2 ---

test('new chat, configuration and model changes are mirrored; message actions are not', () => {
  for (const type of ['NEW_SESSION', 'SELECT_SESSION', 'CONFIGURE_SESSION', 'SET_TOOLS',
    'SET_LLM_SELECTION', 'SET_REPLY_LANGUAGE_OVERRIDE', 'SET_SELECTED_BRANCH']) {
    assert.equal(controls.isMirroredControlAction(type), true, type);
  }
  for (const type of ['ADD_USER_MSG', 'STREAM_START', 'STREAM_EVENT', 'STREAM_END',
    'LOAD_SESSION', 'RESTORE_ASSISTANT', 'DISPLACE_BRANCH_ANSWER']) {
    assert.equal(controls.isMirroredControlAction(type), false, type);
  }
});

test('a late transcript read keeps every control changed during the read', () => {
  const tools0 = ['web'], tools1 = ['web', 'rag'];
  const before = { enabledTools: tools0, activeCapability: null, language: 'en', messages: [] };
  const current = { ...before, enabledTools: tools1, language: 'zh' };
  const loaded = { type: 'LOAD_SESSION', tools: ['server'], capability: 'quiz', language: 'ja', messages: [1] };
  const merged = controls.mergeChangedControls(loaded, before, current);
  assert.deepEqual(merged.tools, tools1);
  assert.equal(merged.language, 'zh');
  assert.equal(merged.capability, 'quiz', 'unchanged controls take the server value');
  assert.deepEqual(merged.messages, [1], 'the transcript always comes from the server');
  assert.equal(loaded.tools[0], 'server', 'the loaded action is not mutated');
  assert.equal(controls.mergeChangedControls(loaded, undefined, current), loaded);
  assert.equal(controls.mergeChangedControls(loaded, before, before), loaded);
});

// ------------------------------------------------------------------ v1 ---

test('a turn the server still lists is resumed even with an old timestamp; a parked question waits', () => {
  assert.equal(controls.listedTurnStatus({ hasActiveTurn: false, sessionStatus: 'running' }), null);
  assert.equal(controls.listedTurnStatus({ hasActiveTurn: true, sessionStatus: 'idle' }), 'running');
  assert.equal(controls.listedTurnStatus({ hasActiveTurn: true, sessionStatus: 'waiting_input' }), 'waiting_input');
  assert.equal(controls.listedTurnStatus({ hasActiveTurn: true, activeTurnStatus: 'waiting_input',
    sessionStatus: 'running' }), 'waiting_input');
});

// -------------------------------------------------------------- v5 / v9 ---

const askEvent = (turn, version, questions = [{ id: 'q1' }]) => ({
  type: 'tool_result', turn_id: turn,
  metadata: { waiting_version: version, tool_metadata: { ask_user: { questions } } },
});

test('the waiting version comes from the visible tip of the active turn', () => {
  assert.equal(controls.waitingVersionOf([askEvent('t1', 3)], 't1'), 3);
  assert.equal(controls.waitingVersionOf([askEvent('t0', 3)], 't1'), null, 'other turns do not count');
  assert.equal(controls.waitingVersionOf([askEvent('t1', 3),
    { type: 'progress', turn_id: 't1', metadata: { ask_user_resolved: true } }], 't1'),
  controls.WAITING_RESOLVED);
  assert.equal(controls.waitingVersionOf([askEvent('t1', 2), askEvent('t1', 5)], 't1'), 5);
  assert.equal(controls.waitingVersionOf([askEvent('t1', 0)], 't1'), null, 'older servers send none');
  const review = askEvent('t1', 4, [{ id: 'terminal_permission_0123456789abcdef0123456789abcdef' }]);
  assert.equal(controls.waitingVersionOf([review], 't1'), 4);
  assert.equal(controls.waitingVersionOf([review], 't1', true), controls.WAITING_PERMISSION);
});

test('a stale card or typed text cannot answer another pause or a permission review', () => {
  const base = { activeTurnId: 't1', liveVersion: 4, livePermission: false, hasAnswers: true };
  assert.deepEqual(controls.gateUserReply({ ...base, cardVersion: 4, cardTurnId: 't1' }),
    { ok: true, waitingVersion: 4 });
  assert.equal(controls.gateUserReply({ ...base, cardVersion: 3, cardTurnId: 't1' }).reason, 'stale_card');
  assert.equal(controls.gateUserReply({ ...base, cardVersion: 4, cardTurnId: 't0' }).reason, 'stale_card');
  assert.equal(controls.gateUserReply({ ...base, liveVersion: -1 }).reason, 'answered');
  // Typed composer text never settles a review; the card's own buttons do.
  assert.equal(controls.gateUserReply({ ...base, livePermission: true, hasAnswers: false }).reason,
    'permission_review');
  assert.equal(controls.gateUserReply({ ...base, livePermission: true, hasAnswers: true }).ok, true);
  // An older server sends no versions: nothing to compare, still accepted.
  assert.deepEqual(controls.gateUserReply({ activeTurnId: 't1', liveVersion: null,
    livePermission: false, hasAnswers: false }), { ok: true, waitingVersion: null });
});

// ------------------------------------------------------------------ v4 ---

const msg = (id, role, parent) => ({ id, role, parentMessageId: parent });

test('regenerate targets the rendered branch tip, not the row appended last', () => {
  const q = msg(1, 'user', null), shortAnswer = msg(2, 'assistant', 1);
  const deeper = msg(3, 'assistant', 1), follow = msg(4, 'user', 3), followAnswer = msg(5, 'assistant', 4);
  const messages = [q, shortAnswer, deeper, follow, followAnswer];
  const visible = branches.buildVisiblePath(messages, { 1: 2 }).messages;
  assert.deepEqual(visible.map((m) => m.id), [1, 2]);
  const target = controls.regenerateTarget(messages, visible);
  assert.equal(target.answer, shortAnswer);
  assert.equal(target.question, q);
  assert.equal(target.targetAssistantId, 2);
  assert.equal(target.restoreAt, 1);
});

test('an unsaved answer is only addressable as the last row; a question tip regenerates', () => {
  const q = msg(1, 'user', null), draft = msg(-7, 'assistant', 1);
  assert.equal(controls.regenerateTarget([q, draft, msg(9, 'assistant', 1)], [q, draft]), null);
  const tail = controls.regenerateTarget([q, draft], [q, draft]);
  assert.equal(tail.targetAssistantId, undefined);
  const bare = controls.regenerateTarget([q], [q]);
  assert.equal(bare.answer, null);
  assert.equal(controls.regenerateTarget([], []), null);
});

test('a rejected branch regeneration restores the answer in place with its branch choice', () => {
  const q = msg(1, 'user', null), shortAnswer = msg(2, 'assistant', 1), deeper = msg(3, 'assistant', 1);
  const placeholder = msg(-5, 'assistant', 1);
  const displaced = [q, deeper, placeholder];
  const selected = controls.selectReplyBranch({ 1: 2 }, [q, deeper], 1, -5);
  assert.deepEqual(selected, { 1: -5 }, 'the reply becomes the shown branch');
  const restored = controls.restoreDisplacedAnswer(displaced, selected,
    { message: shortAnswer, restoreAt: 1, priorChoice: 2 });
  assert.deepEqual(restored.messages.map((m) => m.id), [1, 2, 3]);
  assert.deepEqual(restored.selectedBranches, { 1: 2 });
  const noPrior = controls.restoreDisplacedAnswer(displaced, { 1: -5 }, { message: shortAnswer, restoreAt: 1 });
  assert.deepEqual(noPrior.selectedBranches, {}, 'a question with no earlier choice gets none back');
  // Without a placement the answer goes back to the tail (legacy behaviour).
  const legacy = controls.restoreDisplacedAnswer([q, placeholder], {}, { message: shortAnswer });
  assert.deepEqual(legacy.messages.map((m) => m.id), [1, 2]);
});

test('a question without branches does not gain a branch choice', () => {
  assert.deepEqual(controls.selectReplyBranch({}, [msg(1, 'user', null)], 1, -3), {});
  assert.deepEqual(controls.selectReplyBranch({}, [msg(1, 'user', null)], null, -3), {});
});

// -------------------------------------------------------------- v5 / v6 ---

test('a lost regenerate receipt resumes only on proof of this window\'s request', () => {
  const check = { turn: 'T', question: 1, requestId: 'r1' };
  const session = (meta, turn = 'T') => ({ type: 'session', turn_id: turn, metadata: meta });
  const good = { regenerate: true, regenerated_from_message_id: 1, regeneration_request_id: 'r1' };
  assert.equal(controls.regenerateReceiptMatches(session(good), check), true);
  assert.equal(controls.regenerateReceiptMatches(session(good, 'U'), check), false);
  assert.equal(controls.regenerateReceiptMatches(session({ ...good, regeneration_request_id: 'r2' }), check), false,
    'another window regenerating the same question');
  assert.equal(controls.regenerateReceiptMatches(session({ ...good, regeneration_request_id: undefined }), check), false,
    'an untagged receipt');
  assert.equal(controls.regenerateReceiptMatches({ type: 'content', turn_id: 'T', metadata: good }, check), false);
  assert.equal(controls.regenerateReceiptMatches(session(good), { ...check, requestId: '' }), false,
    'without randomUUID nothing is ever forwarded');
});

test('an interrupted regeneration is confirmed only when the old answer was replaced', () => {
  const rows = [{ id: 1, role: 'user' }, { id: 9, role: 'assistant', parent_message_id: 1 }];
  assert.equal(controls.regenerationReplaced(rows, 4, 1), true);
  assert.equal(controls.regenerationReplaced([...rows, { id: 4, role: 'assistant' }], 4, 1), false);
  assert.equal(controls.regenerationReplaced(rows, undefined, 1), false);
  assert.equal(controls.regenerationReplaced([{ id: 1, role: 'user' }], 4, 1), false);
});

test('only commands the server cannot deduplicate are sent exactly once', () => {
  assert.equal(controls.needsSingleDelivery({ type: 'regenerate' }), true);
  assert.equal(controls.needsSingleDelivery({ type: 'start_turn' }), true);
  assert.equal(controls.needsSingleDelivery({ type: 'start_turn', client_submission_id: 'a' }), false);
  assert.equal(controls.needsSingleDelivery({ type: 'start_turn', client_submission_id: 'a',
    persist_user_message: false }), true, 'a mastery submission is never replayed');
  assert.equal(controls.needsSingleDelivery({ type: 'submit_user_reply' }), false);
});

// -------------------------------------------------------------- v7..v9 ---

test('computer access is full only when every visible selector says full', () => {
  resetAccess();
  assert.equal(access.currentAccessCeiling(), 'workspace', 'no selector: fail closed');
  const offA = access.registerAccessView('a', 'full');
  assert.equal(access.currentAccessCeiling(), 'full');
  const offB = access.registerAccessView('b', null);
  assert.equal(access.currentAccessCeiling(), 'workspace', 'a loading selector never grants full');
  offB();
  assert.equal(access.currentAccessCeiling(), 'full');
  offA();
  assert.equal(access.currentAccessCeiling(), 'workspace');
  // Same registry the desktop management controls write.
  globalThis.__deepSteamAccessViews = new Map([['x', 'full'], ['y', 'workspace']]);
  assert.equal(access.currentAccessCeiling(), 'workspace');
  resetAccess();
});

test('drafts keep the tightest access; records without a receipt never acquire full', () => {
  resetAccess();
  access.registerAccessView('a', 'full');
  assert.equal(access.draftAccess('full'), 'full');
  assert.equal(access.draftAccess('workspace'), 'workspace');
  assert.equal(access.draftAccess(undefined), 'workspace');
  assert.equal(access.draftAccess('full', { named: true, access: 'full' }), 'full');
  assert.equal(access.draftAccess('full', { named: true, access: undefined }), 'workspace');
  assert.equal(access.draftAccess('full', { named: true }), 'workspace', 'missing record');
  resetAccess();
  assert.equal(access.draftAccess('full', { named: true, access: 'full' }), 'workspace');
});

test('a submission once sent with workspace access is never widened by a retry', () => {
  resetAccess();
  assert.equal(access.rememberSubmissionAccess('s1', 'full'), 'full');
  assert.equal(access.rememberSubmissionAccess('s1', 'workspace'), 'workspace');
  assert.equal(access.rememberSubmissionAccess('s1', 'full'), 'workspace');
  assert.equal(access.rememberSubmissionAccess(undefined, 'full'), 'full');
  for (let index = 0; index < 600; index += 1) access.rememberSubmissionAccess(`n${index}`, 'full');
  assert.ok(globalThis.__deepSteamSubmissionAccess.size <= 512, 'bounded memory');
  resetAccess();
});

// ------------------------------------------------------- chat page layer ---

test('a pending or failed tool read never widens a turn and never drops an explicit OFF', async () => {
  const read = tools.initialToolReadState();
  const allowed = ['web', 'rag', 'code'];
  assert.deepEqual(tools.toolScopeForSend(read, allowed), { kind: 'scope', scope: allowed });
  // Failure on both attempts: still pending, the scope is the allow-list.
  let calls = [];
  assert.equal(await tools.readToolSettings(read, async (o) => { calls.push(o.force); throw new Error('x'); }), null);
  assert.deepEqual(calls, [false, true], 'one forced retry');
  assert.equal(read.pending, true);
  // Success: an explicit OFF (empty list) is kept, limited to this capability.
  assert.deepEqual(await tools.readToolSettings(read, async () => []), []);
  assert.deepEqual(tools.toolScopeForSend(read, allowed), { kind: 'selection', tools: [] });
  await tools.readToolSettings(read, async () => ['web', 'other']);
  assert.deepEqual(tools.toolScopeForSend(read, allowed), { kind: 'selection', tools: ['web'] });
  // A refresh that fails keeps the last choice and narrows the server lookup.
  await tools.readToolSettings(read, async () => { throw new Error('offline'); });
  assert.deepEqual(tools.toolScopeForSend(read, allowed), { kind: 'scope', scope: ['web'] });
  assert.equal(tools.hasOptionalToolScope({ _optional_tool_scope: [] }), true);
  assert.equal(tools.hasOptionalToolScope({}), false);
  assert.equal(tools.hasOptionalToolScope(undefined), false);
});

test('a late older settings read cannot undo a newer one', async () => {
  const read = tools.initialToolReadState();
  let release;
  const slow = tools.readToolSettings(read, () => new Promise((resolve) => { release = resolve; }));
  assert.deepEqual(await tools.readToolSettings(read, async () => []), []);
  release(['web', 'rag']);
  assert.equal(await slow, null);
  assert.deepEqual(read.confirmed, []);
});

// ------------------------------------------------------- consent card ---

const ID = 'terminal_permission_0123456789abcdef0123456789abcdef';
const DESKTOP = 'desktop_permission_0123456789abcdef0123456789abcdef';
const options = (...labels) => labels.map((label) => ({ label }));
const fence = (body) => '```\n' + body + '\n```';

test('permission options must match the Host labels both raw and rendered', () => {
  const raw = [{ id: ID, allow_free_text: false, options: options('Deny', 'Allow once') }];
  const parsed = [{ id: ID, options: options('Deny', 'Allow once') }];
  assert.equal(consent.permissionOptionsValid(raw, parsed), true);
  assert.equal(consent.permissionOptionsValid([{ ...raw[0], allow_free_text: true }], parsed), false);
  assert.equal(consent.permissionOptionsValid([{ ...raw[0], multi_select: true }], parsed), false);
  assert.equal(consent.permissionOptionsValid(raw, [{ id: ID, options: options('Deny', 'Allow  once') }]), false);
  assert.equal(consent.permissionOptionsValid([...raw, ...raw], parsed), false);
  const desktop = [{ id: DESKTOP, allow_free_text: false,
    options: options('Keep desktop off', 'Allow this task', 'Background window actions only') }];
  assert.equal(consent.permissionOptionsValid(desktop, [{ id: DESKTOP, options: desktop[0].options }]), true);
  assert.equal(consent.permissionOptionsValid([{ ...desktop[0], options: options('不允许', '允许本次任务') }],
    [{ id: DESKTOP, options: options('不允许', '允许本次任务') }]), true);
});

test('the terminal review is accepted only when bound, fenced once and non-empty', () => {
  const q = { id: ID };
  const body = 'Run this command?\n\nls -la';
  assert.equal(consent.terminalReview(q, { question_id: ID, detail: fence(body) }), body);
  assert.equal(consent.terminalReview(q, { question_id: 'other', detail: fence(body) }), null);
  assert.equal(consent.terminalReview(q, { question_id: ID, detail: body }), null);
  assert.equal(consent.terminalReview(q, { question_id: ID, detail: fence('ls -la') }), null, 'no blank-line body');
  assert.equal(consent.terminalReview(q, { question_id: ID, detail: fence('a\n\n```\nb') }), null, 'nested fence');
  assert.equal(consent.terminalReview(q, { question_id: ID, detail: fence('a\n\n' + 'x'.repeat(8000)) }), null);
  assert.equal(consent.terminalReview(q, null), null);
});

test('a malformed card can only deny; a verified card can allow', () => {
  const question = { id: ID, options: options('Deny', 'Allow once') };
  const review = { question_id: ID, detail: fence('Run?\n\nls') };
  const verified = consent.permissionCardState({ questions: [question], optionsValid: true, review,
    waitingVersion: 2, waitingTurn: 't1' });
  assert.equal(verified.canAllow, true);
  assert.equal(verified.allowed(0), true);
  assert.equal(verified.allowed(1), true);
  assert.equal(verified.visibleOptions, 2);
  for (const broken of [
    { optionsValid: false }, { review: null }, { waitingVersion: 0 }, { waitingTurn: '' },
    { questions: [question, question] }, { questions: [{ ...question, id: 'terminal_permission_x' }] },
  ]) {
    const state = consent.permissionCardState({ questions: [question], optionsValid: true, review,
      waitingVersion: 2, waitingTurn: 't1', ...broken });
    assert.equal(state.canAllow, false, JSON.stringify(broken));
    assert.equal(state.allowed(1), false);
    assert.equal(state.allowed(0), state.question.options[0]?.label === 'Deny');
  }
  // A desktop card needs no command; its third, narrower grant is allowed too.
  const desktop = consent.permissionCardState({
    questions: [{ id: DESKTOP, options: options('不允许', '允许本次任务', '仅允许后台窗口操作') }],
    optionsValid: true, review: null, waitingVersion: 1, waitingTurn: 't' });
  assert.equal(desktop.canAllow, true);
  assert.equal(desktop.allowed(2), true);
  assert.equal(desktop.visibleOptions, 3);
  // A list whose first option is not a denial never offers it unverified.
  const swapped = consent.permissionCardState({ questions: [{ id: ID, options: options('Allow once', 'Deny') }],
    optionsValid: false, review, waitingVersion: 1, waitingTurn: 't' });
  assert.equal(swapped.allowed(0), false);
  assert.equal(swapped.allowed(1), true);
  assert.equal(consent.permissionCardState({ questions: [{ id: 'q1', options: [] }], optionsValid: true }), null);
});

test('source markers are the strings the patchers look for', async () => {
  const fs = await import('node:fs');
  const read = (file) => fs.readFileSync(path.join(root, file), 'utf8');
  const controlsPatcher = read('scripts/patch_chat_controls.py');
  const consentPatcher = read('scripts/patch_chat_consent.py');
  assert.ok(controlsPatcher.includes(`"${controls.CHAT_CONTROLS_SOURCE_MARKER}"`));
  assert.ok(controlsPatcher.includes(`"${tools.CHAT_PAGE_SOURCE_MARKER}"`));
  assert.ok(controlsPatcher.includes(`"${consent.PERMISSION_CARD_SOURCE_MARKER}"`));
  assert.ok(consentPatcher.includes(`"${consent.PERMISSION_CARD_SOURCE_MARKER}"`));
});
