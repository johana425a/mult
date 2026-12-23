// User-journey simulation for the chat client's failure and recovery rules.
//
// The React adapter (features/chat/ChatStateAdapter.tsx) cannot run under
// `node --test`, so this file drives a small model of it that calls the same
// shipped decision modules the adapter calls, in the same order:
//   lib/chat-send-guard.ts        duplicate sends (double click, same frame)
//   lib/turn-recovery-policy.ts   failed-tail inspection, one silent retry,
//                                 offline wait, stalled start
//   lib/learner-failure.ts        failure kind + the one calm line
//   lib/chat-resend.ts            regenerate vs resend vs refresh on retry
//   lib/chat-idle-recovery.ts     idle watchdog / reopened stale "running"
//   features/chat/transport/reconnect-policy.ts and UnifiedTurnClient's
//   protocol_error translation (toStreamEvent).
// The model mirrors the adapter's reducer only as far as these journeys need
// (STREAM_START placeholder, STREAM_END unsent flagging, POP/RESTORE).
// Each journey asserts the owner's rules: at most one automatic retry per
// request, the composer is always released, partial text is kept, no raw
// code / key / English-in-Chinese is shown, and nothing loops.
import test from 'node:test';
import assert from 'node:assert/strict';
import { register } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

register(new URL('./web-ts-hooks.mjs', import.meta.url));

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const web = (relative) => path.join(root, 'upstream/DeepTutor/web', relative);
// A dynamic import takes a URL; Node refuses a bare Windows path (D:\...).
const webModule = (relative) => pathToFileURL(web(relative)).href;
const failure = await import(webModule('lib/learner-failure.ts'));
const policy = await import(webModule('lib/turn-recovery-policy.ts'));
const guard = await import(webModule('lib/chat-send-guard.ts'));
const resend = await import(webModule('lib/chat-resend.ts'));
const idle = await import(webModule('lib/chat-idle-recovery.ts'));
const markdown = await import(webModule('lib/markdown-display.ts'));
const reconnect = await import(webModule('features/chat/transport/reconnect-policy.ts'));
const transport = await import(webModule('features/chat/transport/UnifiedTurnClient.ts'));

const hasVisible = markdown.hasVisibleMarkdownContent;

// ---------------------------------------------------------------- server ---

/** A backend with ADR 0015 idempotency on client_submission_id. */
class FakeServer {
  constructor() {
    this.up = true;
    this.sessions = new Map();
    this.turns = [];
    this.nextId = 1;
  }
  session(id) {
    if (!this.sessions.has(id)) {
      this.sessions.set(id, { id, status: 'idle', messages: [], active_turns: [] });
    }
    return this.sessions.get(id);
  }
  /** GET /sessions/:id as the resend path reads it. */
  getSession(id) {
    if (!this.up) throw new Error('TypeError: Failed to fetch');
    const s = this.session(id);
    return structuredClone({ status: s.status, messages: s.messages, active_turns: s.active_turns });
  }
  /** Admit a start_turn / regenerate. Returns the turn, or null when refused. */
  admit(command) {
    if (!this.up || this.silent) return null;
    const s = this.session(command.sessionId);
    if (s.active_turns.length) return { refused: 'turn_in_progress' };
    if (command.type === 'start_turn') {
      const existing = s.messages.find(
        (m) => m.role === 'user' && m.metadata?.client_submission_id === command.submissionId,
      );
      if (!existing) {
        s.messages.push({
          id: this.nextId++, role: 'user', content: command.content,
          metadata: { client_submission_id: command.submissionId }, parent_message_id: null,
        });
      }
    }
    const turn = { turn_id: `t${this.turns.length + 1}`, submissionId: command.submissionId, sessionId: s.id };
    this.turns.push(turn);
    s.active_turns = [turn];
    s.status = 'running';
    return turn;
  }
  finish(turn, status, text = '') {
    const s = this.session(turn.sessionId);
    s.active_turns = [];
    s.status = status;
    if (status === 'completed') {
      s.messages.push({ id: this.nextId++, role: 'assistant', content: text, parent_message_id: null });
    }
  }
}

// ---------------------------------------------------------------- client ---

let optimistic = 0;
const LANGUAGE_RAW = [
  /[A-Z]{3,}_[A-Z]{3,}/,
  /\b[a-z]+_[a-z]+\b/,
  /\b[a-zA-Z]+\.[a-zA-Z]+\.[a-zA-Z]+\b/,
  /Error\b|Traceback|undefined|null|\{\{|https?:|\bHTTP\b|\b[45]\d\d\b/,
  /sk-[A-Za-z0-9]/,
];

class ChatClient {
  constructor(server, { language = 'zh-CN', sessionId = 's1' } = {}) {
    this.server = server;
    this.language = language;
    this.sessionId = sessionId;
    this.now = 1_000_000;
    this.online = true;
    this.connected = true;
    this.state = { selectedKey: null, sessions: {} };
    this.ref = this.state; // stateRef: what the last render saw
    this.pendingSend = null;
    this.autoRetried = new WeakSet();
    this.lastAutoRetryAt = new Map();
    this.inFlight = new Set();
    this.awaitingOnline = new Set();
    this.retrying = new Set();
    this.retried = new Set();
    this.pendingRegenerate = new Map();
    this.timers = [];
    this.commands = [];
    this.autoRetryCount = 0;
    this.toasts = [];
    this.serverTurn = null;
    this.resendRecheck = new Map();
    this.rechecking = new Set();
    this.reloads = 0;
  }

  // ----- reducer (the parts of ChatStateAdapter's reducer these journeys use)
  dispatch(action) {
    const s = this.state;
    const key = action.key;
    const session = s.sessions[key] ?? {
      key, sessionId: null, messages: [], isStreaming: false, status: 'idle', activeTurnId: null,
    };
    let next = session;
    let selectedKey = s.selectedKey;
    switch (action.type) {
      case 'NEW_SESSION': selectedKey = key; break;
      case 'ADD_USER':
        next = { ...session, messages: [...session.messages, action.message] };
        break;
      case 'STREAM_START': {
        const tail = session.messages.at(-1);
        const messages = tail?.role === 'user' && tail.failedSubmission
          ? [...session.messages.slice(0, -1), { ...tail, failedSubmission: false }]
          : [...session.messages];
        messages.push({ id: -(++optimistic), role: 'assistant', content: '', events: [] });
        next = { ...session, messages, isStreaming: true, status: 'running', activeTurnId: null };
        break;
      }
      case 'BIND': next = { ...session, sessionId: action.sessionId, activeTurnId: action.turnId }; break;
      case 'CONTENT': {
        const messages = [...session.messages];
        const last = messages.at(-1);
        messages[messages.length - 1] = { ...last, content: last.content + action.text };
        next = { ...session, messages };
        break;
      }
      case 'EVENT': {
        const messages = [...session.messages];
        const last = messages.at(-1);
        messages[messages.length - 1] = { ...last, events: [...last.events, action.event] };
        next = { ...session, messages };
        break;
      }
      case 'ATTACH': {
        const messages = [...session.messages];
        const last = messages.at(-1);
        messages[messages.length - 1] = {
          ...last, attachments: [...(last.attachments ?? []), ...action.attachments],
        };
        next = { ...session, messages };
        break;
      }
      case 'SET_USER_ID': {
        // The server's ids reached this tab (a DONE or a reload): the
        // question is a persisted row from here on.
        const messages = session.messages.map((message) =>
          message.role === 'user' && message.failedSubmissionId === action.submissionId
            ? { ...message, id: action.id } : message);
        next = { ...session, messages };
        break;
      }
      case 'POP_LAST_ASSISTANT':
        next = session.messages.at(-1)?.role === 'assistant'
          ? { ...session, messages: session.messages.slice(0, -1) } : session;
        break;
      case 'RESTORE_ASSISTANT': {
        const messages = session.messages.at(-1)?.role === 'assistant'
          ? session.messages.slice(0, -1) : [...session.messages];
        next = { ...session, messages: [...messages, action.message] };
        break;
      }
      case 'STREAM_END': {
        const messages = [...session.messages];
        const placeholder = messages.at(-1);
        const candidate = placeholder?.role === 'assistant' && !placeholder.content &&
          !placeholder.events.length ? messages.at(-2) : undefined;
        if (action.submissionFailed && candidate?.role === 'user' && candidate.id < 0) {
          messages.pop();
          messages[messages.length - 1] = {
            ...candidate, failedSubmission: true, failedSubmissionCode: action.failureCode,
          };
        } else if (placeholder?.role === 'assistant' &&
            ['failed', 'cancelled'].includes(action.status) &&
            !placeholder.events.some((e) => e.type === 'error' && e.metadata?.turn_terminal)) {
          messages[messages.length - 1] = {
            ...placeholder,
            events: [...placeholder.events, {
              type: 'error', content: '', metadata: {
                turn_terminal: true, status: action.status, retryable: action.status !== 'cancelled',
                ...(action.failureCode ? { error_code: action.failureCode } : {}),
                ...(action.recovery ?? {}),
              },
            }],
          };
        } else if (placeholder?.role === 'assistant' && action.recovery) {
          // The DONE's auto_retry:false / side_effects:true tighten the ERROR.
          const events = [...placeholder.events];
          const index = events.findLastIndex((e) => e.type === 'error' && e.metadata?.turn_terminal);
          if (index >= 0) {
            events[index] = { ...events[index], metadata: { ...events[index].metadata, ...action.recovery } };
            messages[messages.length - 1] = { ...placeholder, events };
          }
        }
        next = { ...session, messages, isStreaming: false, status: action.status, activeTurnId: null };
        break;
      }
      case 'HYDRATE': next = { ...action.session, key }; selectedKey = key; break;
      case 'SELECT': selectedKey = key; next = session; break;
      default: throw new Error(action.type);
    }
    this.state = { selectedKey, sessions: { ...s.sessions, [key]: next } };
  }
  render() { this.ref = this.state; }
  get key() { return this.ref.selectedKey; }
  get session() { return this.state.sessions[this.state.selectedKey]; }

  // ----- timers
  setTimer(ms, fn) { this.timers.push({ at: this.now + ms, fn }); }
  async advance(ms) {
    const end = this.now + ms;
    for (;;) {
      this.timers.sort((a, b) => a.at - b.at);
      const timer = this.timers[0];
      if (!timer || timer.at > end) break;
      this.timers.shift();
      this.now = timer.at;
      await timer.fn();
      this.render();
    }
    this.now = end;
    this.render();
  }

  // ----- ChatWorkspace.handleSend + ComposerInput
  /** Returns what the composer does with its text: 'sent', 'kept' or 'ignored'. */
  type(content, { attachments = [] } = {}) {
    const rendered = this.ref.sessions[this.ref.selectedKey];
    if (rendered?.isStreaming) return 'kept'; // Enter is ignored, text stays
    if (!content.trim() && !attachments.length) return 'ignored';
    this.sendMessage(content.trim(), attachments);
    return 'sent';
  }

  // ----- ChatStateAdapter.sendMessage
  sendMessage(content, attachments = [], options = {}) {
    const current = this.ref;
    const replay = Boolean(options.requestSnapshotOverride || options.retrySubmissionId);
    const fingerprint = guard.sendFingerprint(content, attachments, {});
    if (guard.isDuplicateSend(this.pendingSend, {
      selectedKey: current.selectedKey, fingerprint, now: this.now, replay, frame: current,
      liveStreaming: current.selectedKey
        ? current.sessions[current.selectedKey]?.isStreaming === true : false,
    })) return Promise.resolve(false);
    let key = current.selectedKey;
    if (!key) {
      key = `draft-${++optimistic}`;
      this.dispatch({ type: 'NEW_SESSION', key });
    }
    if (!replay) {
      this.pendingSend = { key, fingerprint, at: this.now, frame: current };
      this.retried.delete(key);
    }
    const submissionId = options.retrySubmissionId ?? `sub-${++optimistic}`;
    if (!replay) {
      this.dispatch({
        type: 'ADD_USER', key, message: {
          id: -(++optimistic), role: 'user', content,
          requestSnapshot: { content, attachments }, failedSubmissionId: submissionId,
        },
      });
    }
    this.dispatch({ type: 'STREAM_START', key });
    return this.deliver(key, { type: 'start_turn', submissionId, content, sessionId: this.sessionId });
  }

  deliver(key, command) {
    this.commands.push(command);
    if (!this.connected || !this.server.up) {
      // dispatchToRunner: SUBMIT_CONNECT_RETRY_LIMIT x 200 ms, then unsent.
      this.setTimer(60 * 200, () => {
        if (!this.state.sessions[key]?.isStreaming) return;
        if (this.connected && this.server.up) return this.admit(key, command);
        this.dispatch({
          type: 'STREAM_END', key, status: 'failed', submissionFailed: true,
          failureCode: 'connection_unavailable',
        });
        this.scheduleAutoRetry(key);
      });
      return Promise.resolve(false);
    }
    return Promise.resolve(this.admit(key, command));
  }

  admit(key, command) {
    const turn = this.server.admit(command);
    if (turn?.refused) {
      // unified_ws.send_rejection: calm content, cause/reason in metadata
      const action = command.type === 'regenerate' ? 'regenerate_rejected' : 'start_turn_rejected';
      this.handleEvent(key, transport.toStreamEvent({
        type: 'protocol_error', error_code: action, retryable: true,
        message: '上一条回答还在生成中。等它完成或点「停止」后，再发送这条消息。',
        metadata: { error_code: action, cause_code: '', retryable: true, reason: turn.refused },
      }));
      return false;
    }
    if (!turn) return false;
    this.serverTurn = turn;
    this.dispatch({ type: 'BIND', key, sessionId: this.sessionId, turnId: turn.turn_id });
    return true;
  }

  // ----- server -> client (handleRunnerEvent)
  stream(text) { this.dispatch({ type: 'CONTENT', key: this.state.selectedKey, text }); this.render(); }
  /** A live event of the streaming reply (tool call, card, wait). */
  event(event) { this.dispatch({ type: 'EVENT', key: this.state.selectedKey, event }); this.render(); }
  attach(attachments) { this.dispatch({ type: 'ATTACH', key: this.state.selectedKey, attachments }); this.render(); }
  endTurn(status, { error, metadata, reply = '好的。', done } = {}) {
    const key = this.state.selectedKey;
    if (status === 'completed' && !this.session.messages.at(-1)?.content) this.stream(reply);
    if (this.serverTurn) this.server.finish(this.serverTurn, status, this.session.messages.at(-1)?.content);
    this.serverTurn = null;
    if (error !== undefined || metadata) {
      this.dispatch({
        type: 'EVENT', key,
        event: { type: 'error', content: error ?? '', metadata: { turn_terminal: true, ...metadata } },
      });
    }
    // handleRunnerEvent's DONE: only a restrictive auto_retry / side_effects
    // is carried onto the terminal error.
    const recovery = {
      ...(done?.auto_retry === false ? { auto_retry: false } : {}),
      ...(done?.side_effects === true ? { side_effects: true } : {}),
    };
    this.dispatch({
      type: 'STREAM_END', key, status, ...(Object.keys(recovery).length ? { recovery } : {}),
    });
    if (status === 'failed') this.scheduleAutoRetry(key);
    else if (status === 'completed') this.retried.delete(key);
    this.render();
  }
  handleEvent(key, event) {
    const terminal = event.type === 'error' && Boolean(event.metadata?.turn_terminal);
    const reason = terminal ? String(event.metadata?.reason || '') : '';
    const submissionRejected = ['start_turn_rejected', 'invalid_command', 'invalid_json',
      'unsupported_protocol_version', 'unknown_message_type'].includes(reason);
    if (!submissionRejected) this.dispatch({ type: 'EVENT', key, event });
    if (!terminal) return;
    let restoredStatus = null;
    if (['regenerate_busy', 'regenerate_rejected', 'nothing_to_regenerate', 'start_turn_rejected'].includes(reason)) {
      const stash = this.pendingRegenerate.get(key);
      if (stash) {
        this.dispatch({ type: 'RESTORE_ASSISTANT', key, message: stash });
        if (reason !== 'start_turn_rejected') {
          restoredStatus = stash.events.some((e) => e.type === 'error' && e.metadata?.turn_terminal)
            ? 'failed' : 'completed';
        }
        if (reason !== 'start_turn_rejected' && !this.inFlight.has(key)) {
          this.toasts.push(failure.learnerNotice('regenerate_declined', this.language));
        }
      }
    }
    this.pendingRegenerate.delete(key);
    const cause = failure.classifyTurnFailure(failure.failureInputFromEvent(event));
    this.dispatch({
      type: 'STREAM_END', key, status: restoredStatus ?? (event.metadata?.status || 'failed'),
      submissionFailed: submissionRejected,
      failureCode: failure.isSpecificSubmissionKind(cause.kind) ? cause.code : reason || undefined,
    });
    if (!reason.startsWith('regenerate') && reason !== 'nothing_to_regenerate') this.scheduleAutoRetry(key);
  }
  /** The transport gave up on a socket while a turn was streaming. */
  socketGaveUp() {
    const key = this.state.selectedKey;
    if (!this.state.sessions[key]?.isStreaming) return;
    this.dispatch({ type: 'STREAM_END', key, status: 'failed', failureCode: 'connection_lost' });
    this.scheduleAutoRetry(key);
    this.render();
  }

  // ----- scheduleAutoRetry (same decision calls as the adapter)
  scheduleAutoRetry(key) {
    if (this.inFlight.has(key)) return;
    this.retrying.add(key);
    this.setTimer(policy.AUTO_RETRY_DELAY_MS, async () => {
      try {
        const live = this.ref;
        const session = live.sessions[key];
        if (!session) return;
        const failed = policy.inspectFailedTail(session.messages, hasVisible);
        if (!failed) return;
        const kind = failure.classifyTurnFailure(failed.failureInput);
        const snapshot = failed.snapshot;
        const decision = policy.decideAutoRetry({
          failureAllowsAutoRetry: kind.autoRetry,
          hasRequestSnapshot: Boolean(snapshot),
          alreadyRetried: Boolean(snapshot && this.autoRetried.has(snapshot)) ||
            policy.withinCooldown(this.lastAutoRetryAt.get(key), this.now),
          hasPartialContent: failed.partial,
          hasSideEffects: failed.sideEffects,
          isSelected: live.selectedKey === key,
          isStreaming: session.isStreaming,
          hasPendingUserInput: false,
          cancelled: session.status === 'cancelled',
          online: this.online,
        });
        if (decision === 'wait_online') this.awaitingOnline.add(key);
        if (decision !== 'retry' || !snapshot) return;
        this.autoRetried.add(snapshot);
        this.lastAutoRetryAt.set(key, this.now);
        this.inFlight.add(key);
        this.retried.add(key);
        this.autoRetryCount += 1;
        await this.resendLastMessage();
      } finally {
        this.inFlight.delete(key);
        this.retrying.delete(key);
      }
    });
  }
  goOnline() {
    this.online = true;
    // The pending transcript re-check runs on the first online event too.
    for (const run of [...this.resendRecheck.values()]) run();
    const keys = [...this.awaitingOnline];
    this.awaitingOnline.clear();
    for (const key of keys) this.scheduleAutoRetry(key);
  }

  // ----- Stop / Regenerate / Resend
  stop() {
    const key = this.state.selectedKey;
    if (!this.state.sessions[key]?.isStreaming) return;
    if (this.serverTurn) this.server.finish(this.serverTurn, 'cancelled');
    this.serverTurn = null;
    this.dispatch({ type: 'STREAM_END', key, status: 'cancelled' });
    this.render();
  }
  regenerate(replaySnapshot = false) {
    const current = this.ref;
    const key = current.selectedKey;
    const session = current.sessions[key];
    if (!session?.sessionId || session.isStreaming) return;
    if (guard.isDuplicateSend(this.pendingSend, {
      selectedKey: key, fingerprint: guard.REGENERATE_FINGERPRINT, now: this.now, frame: current,
    })) return;
    this.pendingSend = { key, fingerprint: guard.REGENERATE_FINGERPRINT, at: this.now, frame: current };
    const last = session.messages.at(-1);
    if (last?.role === 'assistant') this.pendingRegenerate.set(key, { ...last });
    this.dispatch({ type: 'POP_LAST_ASSISTANT', key });
    this.dispatch({ type: 'STREAM_START', key });
    const lastUser = [...session.messages].reverse().find((m) => m.role === 'user');
    void this.deliver(key, {
      type: 'regenerate', submissionId: lastUser?.failedSubmissionId, sessionId: this.sessionId,
      replaySnapshot,
    });
  }
  async resendLastMessage() {
    const key = this.ref.selectedKey;
    const session = this.ref.sessions[key];
    if (!session || !resend.isFailedTurnVisible(session.messages, {}, session.status, session.isStreaming)) return;
    const lastUser = [...session.messages].reverse().find((m) => m.role === 'user' && m.requestSnapshot);
    if (!lastUser) return;
    const retryUnsaved = () => {
      this.dispatch({ type: 'POP_LAST_ASSISTANT', key });
      return this.sendMessage(lastUser.requestSnapshot.content, [], {
        requestSnapshotOverride: lastUser.requestSnapshot, retrySubmissionId: lastUser.failedSubmissionId,
      });
    };
    if (!session.sessionId) return retryUnsaved();
    let remote;
    try {
      remote = this.server.getSession(session.sessionId);
    } catch {
      // Never regenerate blind: the server may already hold the answer.
      const outcome = policy.decideUnreadableTranscript({
        savedUserRow: typeof lastUser.id === 'number' && lastUser.id > 0,
        isRecheck: this.rechecking.has(key),
      });
      if (outcome === 'resend_unsaved') return retryUnsaved();
      if (this.inFlight.has(key)) this.retried.delete(key);
      if (outcome === 'recheck_later') this.scheduleResendRecheck(key, this.state.sessions[key].messages.at(-1));
      return undefined;
    }
    const decision = resend.decideFailedTurnReplay(session.messages, lastUser, remote);
    if (decision.kind === 'resend') return retryUnsaved();
    if (decision.kind === 'regenerate' || decision.kind === 'reconcile_regenerate') return this.regenerate(true);
    // refresh: reload from the server, never a new turn. A turn the server
    // still runs is resubscribed (its reply replaces the failed bubble).
    const running = remote.active_turns?.[0];
    if (!running) {
      this.reloads += 1;
      this.dispatch({
        type: 'HYDRATE', key, session: {
          sessionId: session.sessionId, isStreaming: false, status: remote.status, activeTurnId: null,
          messages: remote.messages.map((m) => ({ id: m.id, role: m.role, content: m.content, events: [] })),
        },
      });
    }
    if (running) {
      this.dispatch({ type: 'POP_LAST_ASSISTANT', key });
      this.dispatch({ type: 'STREAM_START', key });
      this.dispatch({ type: 'BIND', key, sessionId: session.sessionId, turnId: running.turn_id });
      this.serverTurn = this.server.turns.find((t) => t.turn_id === running.turn_id) ?? null;
    }
    return undefined;
  }

  /** ChatStateAdapter.scheduleResendRecheck: one re-read, on the next
   *  online event or after RESEND_RECHECK_DELAY_MS, only while the same
   *  failed message still ends the selected conversation. */
  scheduleResendRecheck(key, failedTail) {
    this.resendRecheck.get(key)?.cancel();
    let settled = false;
    const timer = { at: this.now + policy.RESEND_RECHECK_DELAY_MS, fn: () => run() };
    const cancel = () => {
      settled = true;
      this.timers = this.timers.filter((t) => t !== timer);
      if (this.resendRecheck.get(key) === run) this.resendRecheck.delete(key);
    };
    const run = async () => {
      if (settled) return;
      cancel();
      const live = this.ref.sessions[key];
      if (this.ref.selectedKey !== key || !live || live.isStreaming || live.messages.at(-1) !== failedTail) return;
      this.rechecking.add(key);
      try { await this.resendLastMessage(); } finally { this.rechecking.delete(key); }
    };
    run.cancel = cancel;
    this.timers.push(timer);
    this.resendRecheck.set(key, run);
  }

  // ----- what the learner sees (ChatMessageList / ChatWorkspace)
  visibleLine() {
    const key = this.state.selectedKey;
    const session = this.state.sessions[key];
    if (!session || session.isStreaming || this.retrying.has(key)) return null;
    const tail = session.messages.at(-1);
    const autoRetried = this.retried.has(key);
    if (tail?.role === 'user' && tail.failedSubmission) {
      return failure.learnerFailureCopy({
        kind: failure.submissionFailureKind(tail.failedSubmissionCode), action: 'resend',
        language: this.language, autoRetried, canRetry: true,
      }).text;
    }
    if (tail?.role !== 'assistant') return null;
    const terminal = [...tail.events].reverse().find((e) => e.type === 'error' && e.metadata?.turn_terminal);
    if (session.status === 'cancelled') return failure.learnerStoppedText(this.language);
    const empty = !hasVisible(tail.content) && !tail.events.length;
    if (!terminal && !empty) return null;
    const kind = failure.classifyTurnFailure(failure.failureInputFromEvent(terminal)).kind;
    return failure.learnerFailureCopy({
      kind, language: this.language, autoRetried, partial: hasVisible(tail.content),
      empty: !terminal, canRetry: true, canContinue: this.canContinue(),
    }).text;
  }

  // ----- ChatMessageList: the Continue action on a failed reply
  canContinue() {
    const session = this.state.sessions[this.state.selectedKey];
    const tail = session?.messages.at(-1);
    if (!session || tail?.role !== 'assistant') return false;
    const terminal = [...tail.events].reverse().find((e) => e.type === 'error' && e.metadata?.turn_terminal);
    if (!terminal) return false;
    const kind = failure.classifyTurnFailure(failure.failureInputFromEvent(terminal)).kind;
    return policy.canContinueFailedTask({
      metadata: terminal.metadata, kind, isStreaming: session.isStreaming, isLastAssistant: true,
    });
  }
  /** ChatWorkspace.continueFailedTask: the resume phrase as the learner's message. */
  pressContinue() {
    if (!this.canContinue()) return 'unavailable';
    const rendered = this.ref.sessions[this.ref.selectedKey];
    if (rendered?.isStreaming) return 'ignored';
    this.sendMessage(failure.continueCommand(this.language));
    return 'sent';
  }

  assertCalm(label) {
    const line = this.visibleLine();
    const session = this.session;
    // The composer is released whenever no server turn runs.
    if (!this.serverTurn && session) assert.equal(session.isStreaming, false, `${label}: composer released`);
    for (const text of [line, ...this.toasts].filter(Boolean)) {
      for (const pattern of LANGUAGE_RAW) assert.doesNotMatch(text, pattern, `${label}: ${text}`);
      if (this.language.startsWith('zh')) assert.match(text, /[\u4e00-\u9fff]/, `${label}: zh copy`);
    }
    assert.ok(this.autoRetryCount <= this.distinctRequests(), `${label}: at most one auto retry per request`);
    return line;
  }
  distinctRequests() {
    return new Set(this.commands.filter((c) => c.type === 'start_turn').map((c) => c.submissionId)).size || 1;
  }
}

async function settle(client, ms = 120_000) {
  await client.advance(ms);
  assert.equal(client.timers.length, 0, 'no timer left running (nothing loops)');
}

// --------------------------------------------------------------- journeys ---

test('journey: double-click send starts one turn, even in a new chat', async () => {
  const server = new FakeServer();
  const client = new ChatClient(server);
  assert.equal(client.type('什么是光合作用？'), 'sent');
  // second click before React re-renders: the rendered state still says idle
  client.sendMessage('什么是光合作用？');
  client.render();
  assert.equal(client.commands.length, 1);
  assert.equal(Object.keys(client.state.sessions).length, 1, 'no second conversation');
  client.stream('光合作用是……');
  client.endTurn('completed');
  // the same words again later are a new, deliberate message
  await client.advance(2_000);
  assert.equal(client.type('什么是光合作用？'), 'sent');
  assert.equal(client.commands.length, 2);
  client.endTurn('completed');
  assert.equal(client.assertCalm('double click'), null);
});

test('journey: sending while an answer streams keeps the typed text', () => {
  const client = new ChatClient(new FakeServer());
  client.type('第一题');
  client.render();
  client.stream('部分回答');
  assert.equal(client.type('第二题'), 'kept');
  assert.equal(client.commands.length, 1);
  client.endTurn('completed');
  assert.equal(client.type('第二题'), 'sent');
  assert.equal(client.commands.length, 2);
});

test('journey: Stop, then Regenerate', async () => {
  const client = new ChatClient(new FakeServer());
  client.type('讲讲 ATP');
  client.render();
  client.stream('ATP 是');
  client.stop();
  assert.equal(client.assertCalm('stop'), '已停止。');
  await settle(client);
  assert.equal(client.autoRetryCount, 0, 'a stop is never retried');
  assert.equal(client.session.messages.at(-1).content, 'ATP 是', 'partial text kept after stop');
  client.regenerate();
  client.render();
  assert.equal(client.commands.at(-1).type, 'regenerate');
  client.stream('ATP 是三磷酸腺苷。');
  client.endTurn('completed');
  assert.equal(client.assertCalm('regenerate after stop'), null);
});

test('journey: Regenerate clicked twice fast sends one regenerate', async () => {
  const server = new FakeServer();
  const client = new ChatClient(server);
  client.type('解释一下');
  client.render();
  client.stream('答案');
  client.endTurn('completed');
  client.regenerate();
  client.regenerate(); // same frame
  client.render();
  client.regenerate(); // after a render: the turn is running, refused
  assert.equal(client.commands.filter((c) => c.type === 'regenerate').length, 1);
  assert.equal(client.session.messages.filter((m) => m.role === 'assistant').length, 1,
    'only one reply was popped');
  // a fast failure never locks the next click
  client.endTurn('failed', { metadata: { error_code: 'worker_lost', retryable: false } });
  await client.advance(100);
  client.regenerate();
  assert.equal(client.commands.filter((c) => c.type === 'regenerate').length, 2);
  client.endTurn('completed');
  client.assertCalm('regenerate twice');
});

test('journey: switching mode/topic mid-turn ends calmly and is not retried behind the learner', async () => {
  for (const [metadata, expectKind] of [
    [{ cause_code: 'mastery_binding_changed', error_code: 'internal_error', retryable: true }, 'topic_changed'],
    [{ cause_code: 'execution_source_context_changed', retryable: false }, 'source_changed'],
    // old server: code only in the prose
    [{ error_code: 'rejected' }, 'topic_changed'],
  ]) {
    const client = new ChatClient(new FakeServer());
    client.type('继续这个主题');
    client.render();
    client.endTurn('failed', {
      error: expectKind === 'topic_changed' && !metadata.cause_code ? 'MASTERY_BINDING_CHANGED: path archived' : 'x',
      metadata,
    });
    await settle(client);
    assert.equal(client.autoRetryCount, 0, expectKind);
    const line = client.assertCalm(expectKind);
    assert.ok(line, expectKind);
    if (expectKind === 'topic_changed') assert.match(line, /新的目标/);
    if (expectKind === 'source_changed') assert.match(line, /资料/);
    // the next send goes through normally (loads the new topic)
    assert.equal(client.type('好的，换个问题'), 'sent');
  }
});

test('journey: socket drop mid-stream reconnects and keeps every word', async () => {
  const client = new ChatClient(new FakeServer());
  client.type('长一点的回答');
  client.render();
  client.stream('第一段。');
  // the transport keeps reconnecting while a turn is active, whatever the attempt count
  for (let attempt = 0; attempt < 40; attempt += 1) {
    assert.equal(reconnect.shouldReconnect({ attempt, activeTurnId: 't1', pageVisible: attempt % 2 === 0 }), true);
    assert.ok(reconnect.reconnectDelay(attempt, () => 0.5) <= 8_000 * 1.2);
  }
  client.stream('第二段。');
  client.endTurn('completed');
  assert.equal(client.session.messages.at(-1).content, '第一段。第二段。');
  assert.equal(client.assertCalm('socket drop'), null);
});

test('journey: socket lost for good mid-stream keeps the partial answer and never auto-replaces it', async () => {
  const client = new ChatClient(new FakeServer());
  client.type('长回答');
  client.render();
  client.stream('已经写出的部分');
  client.serverTurn = null;
  client.socketGaveUp();
  await settle(client);
  assert.equal(client.autoRetryCount, 0, 'partial text is never replaced silently');
  assert.equal(client.session.messages.at(-1).content, '已经写出的部分');
  const line = client.assertCalm('socket lost');
  assert.match(line, /保留/);
  assert.match(line, /重新生成/);
});

test('journey: offline, then online — the one silent retry waits for the network', async () => {
  const server = new FakeServer();
  const client = new ChatClient(server);
  client.type('离线时的问题');
  client.render();
  client.online = false;
  client.serverTurn = null;
  client.socketGaveUp();
  await settle(client);
  assert.equal(client.autoRetryCount, 0, 'no retry while offline');
  client.assertCalm('offline');
  assert.ok(client.awaitingOnline.size === 1);
  client.goOnline();
  await client.advance(policy.AUTO_RETRY_DELAY_MS + 10);
  assert.equal(client.autoRetryCount, 1);
  assert.equal(server.turns.length, 1, 'the still-running server turn is resubscribed, not duplicated');
  assert.equal(client.session.isStreaming, true);
  client.endTurn('completed');
  assert.equal(client.assertCalm('back online'), null);
  // a second "online" event never retries again
  client.goOnline();
  await settle(client);
  assert.equal(client.autoRetryCount, 1);
});

test('journey: server restart during a queued send — resent once with the same submission id', async () => {
  const server = new FakeServer();
  const client = new ChatClient(server, { sessionId: 's-restart' });
  server.up = false;
  // a queued start keeps reconnecting through ~30 s of backoff before giving up
  let waited = 0;
  let attempt = 0;
  while (reconnect.shouldReconnect({ attempt, activeTurnId: null, pageVisible: true, pendingCommands: 1 })) {
    waited += reconnect.reconnectDelay(attempt, () => 1);
    attempt += 1;
  }
  assert.ok(waited >= 20_000 && attempt <= 8, `${waited} ms / ${attempt}`);
  client.type('重启时发出的问题');
  client.render();
  await client.advance(12_000); // connect retries exhausted -> unsent
  assert.equal(client.session.messages.at(-1).failedSubmission, true);
  server.up = true;
  await client.advance(policy.AUTO_RETRY_DELAY_MS + 10);
  assert.equal(client.autoRetryCount, 1);
  const starts = client.commands.filter((c) => c.type === 'start_turn');
  assert.equal(new Set(starts.map((c) => c.submissionId)).size, 1, 'same client_submission_id');
  assert.equal(server.session('s-restart').messages.filter((m) => m.role === 'user').length, 1,
    'one user row on the server');
  client.endTurn('completed');
  assert.equal(client.assertCalm('restart'), null);
});

test('journey: server still down after the one resend — calm unsent line, no loop', async () => {
  const server = new FakeServer();
  const client = new ChatClient(server);
  server.up = false;
  client.type('一直连不上');
  client.render();
  await settle(client, 200_000);
  assert.equal(client.autoRetryCount, 1);
  const line = client.assertCalm('down');
  assert.match(line, /自动重发/);
  assert.match(line, /内容/);
  assert.equal(client.session.isStreaming, false);
});

test('journey: stalled start releases the composer and never loops', () => {
  // saved conversation: reconcile with the server, then end failed if nothing runs
  const saved = [1, 2, 3].map((idleTicks) => policy.decideStalledTurn({
    idleWithoutTurnId: true, hasSessionId: true, idleTicks,
  }).kind);
  assert.deepEqual(saved, ['reconcile', 'reconcile', 'reconcile']);
  assert.equal(policy.decideReconcileOutcome(false), 'end_failed');
  // draft: released as unsent after the second quiet window
  const draft = [1, 2].map((idleTicks) => policy.decideStalledTurn({
    idleWithoutTurnId: true, hasSessionId: false, idleTicks,
  }).kind);
  assert.deepEqual(draft, ['wait', 'release_unsent']);
  // the idle watchdog asks the server instead of inventing a failure
  assert.equal(idle.decideIdleTurnRecovery({
    isStreaming: true, hasPendingUserInput: false, activeTurnId: null, lastSeq: 0,
    updatedAt: 0, now: 999_999, idleTimeoutMs: 60_000,
  }).kind, 'reconcile');
  assert.equal(idle.decideIdleTurnRecovery({
    isStreaming: true, hasPendingUserInput: true, activeTurnId: null, lastSeq: 0,
    updatedAt: 0, now: 999_999, idleTimeoutMs: 60_000,
  }).kind, 'none', 'a question card waiting for the learner is never timed out');
});

test('journey: stalled draft start becomes one silent resend', async () => {
  const server = new FakeServer();
  server.silent = true; // the socket took the start, the server never answered
  const client = new ChatClient(server);
  client.type('没有回音的问题');
  client.render();
  assert.equal(client.session.sessionId, null);
  server.silent = false;
  // watchdog: release_unsent
  client.dispatch({ type: 'STREAM_END', key: client.key, status: 'failed', submissionFailed: true, failureCode: 'turn_lost' });
  client.scheduleAutoRetry(client.key);
  client.render();
  assert.equal(client.session.isStreaming, false, 'composer released at once');
  await client.advance(policy.AUTO_RETRY_DELAY_MS + 10);
  assert.equal(client.autoRetryCount, 1);
  client.endTurn('completed');
  assert.equal(client.assertCalm('stalled'), null);
});

test('journey: a failed turn with partial text keeps it and is not replaced', async () => {
  for (const metadata of [
    { error_code: 'provider_unavailable', retryable: true, partial_response: true },
    { cause_code: 'harness_unavailable', retryable: true },
    { error_code: 'model_connection_interrupted', retryable: true },
  ]) {
    const client = new ChatClient(new FakeServer());
    client.type('写一段总结');
    client.render();
    client.stream('总结的前半部分……');
    client.endTurn('failed', { error: 'The model provider did not complete this request.', metadata });
    await settle(client);
    assert.equal(client.autoRetryCount, 0);
    assert.equal(client.session.messages.at(-1).content, '总结的前半部分……');
    assert.match(client.assertCalm('partial'), /已写出的部分保留/);
  }
});

test('journey: a failed empty turn retries once silently, then shows one calm line', async () => {
  const client = new ChatClient(new FakeServer());
  client.type('问题');
  client.render();
  client.endTurn('failed', { error: 'HARNESS_UNAVAILABLE: down', metadata: { cause_code: 'harness_unavailable', retryable: true } });
  assert.equal(client.visibleLine(), null, 'nothing shown while the silent retry is pending');
  await client.advance(policy.AUTO_RETRY_DELAY_MS + 10);
  assert.equal(client.autoRetryCount, 1);
  client.endTurn('failed', { error: 'HARNESS_UNAVAILABLE: down', metadata: { cause_code: 'harness_unavailable', retryable: true } });
  await settle(client);
  assert.equal(client.autoRetryCount, 1, 'never a second automatic retry');
  assert.equal(client.assertCalm('retried'), '这次回复没完成，我已经自动重试了。点「重新生成」再试一次。');
});

test('journey: retryable:false is never retried automatically', async () => {
  for (const metadata of [
    { error_code: 'worker_lost', retryable: false },
    { cause_code: 'capability_finish_rejected', retryable: false },
    { error_code: 'model_request_rejected', retryable: false },
    { error_code: 'model_rate_or_quota_limit', retryable: false },
    { cause_code: 'input_required', retryable: false },
    { error_code: 'account_sign_in_required', retryable: false },
  ]) {
    const client = new ChatClient(new FakeServer());
    client.type('问题');
    client.render();
    client.endTurn('failed', { error: 'Error code: 400 - {"error": {"message": "sk-abc invalid"}}', metadata });
    await settle(client);
    assert.equal(client.autoRetryCount, 0, JSON.stringify(metadata));
    assert.ok(client.assertCalm(JSON.stringify(metadata)));
  }
});

const RETRYABLE_FAILURE = {
  error: 'HARNESS_UNAVAILABLE: down', metadata: { cause_code: 'harness_unavailable', retryable: true },
};

/** A failed reply that did work a regenerate would repeat: one turn ran, it
 *  is never replayed silently, the learner gets the calm line and Retry. */
async function assertNotRetried(client, label) {
  await settle(client);
  assert.equal(client.autoRetryCount, 0, `${label}: no silent retry`);
  assert.equal(client.server.turns.length, 1, `${label}: the turn ran once`);
  assert.equal(client.commands.filter((c) => c.type === 'regenerate').length, 0, `${label}: no regenerate`);
  const line = client.assertCalm(label);
  assert.ok(line, `${label}: the calm line is shown`);
  assert.doesNotMatch(line, /自动重试/, `${label}: never claims a retry that did not run`);
  assert.match(line, /重新生成|重试|重新发送/, `${label}: a manual Retry is offered`);
}

test('journey: a failed reply that only shows tool cards is never regenerated silently', async () => {
  const client = new ChatClient(new FakeServer());
  client.type('帮我把笔记整理进 notes 文件夹');
  client.render();
  client.event({ type: 'tool_call', content: '', metadata: { call_id: 'c1', tool_name: 'write_file' } });
  client.event({ type: 'tool_result', content: 'saved', metadata: { call_id: 'c1', tool_name: 'write_file' } });
  client.endTurn('failed', RETRYABLE_FAILURE);
  await assertNotRetried(client, 'tool cards');
});

test('journey: a failed reply that only shows a question card is never regenerated silently', async () => {
  for (const [label, event] of [
    ['mastery card', { type: 'tool_result', content: '', metadata: {
      tool_name: 'mastery_pose_question', tool_metadata: { mastery_question: { question_id: 'q1' } } } }],
    ['ask_user draft', { type: 'progress', content: '', metadata: {
      ask_user_draft: { questions: [{ id: 'q', question: '你想先复习哪一章？' }] }, draft_call_id: 'd1' } }],
    ['wait_for_input', { type: 'wait_for_input', content: '', metadata: { call_id: 'w1' } }],
    ['result', { type: 'result', content: '', metadata: { quiz: { id: 'z1' } } }],
  ]) {
    const client = new ChatClient(new FakeServer());
    client.type('考考我');
    client.render();
    client.event(event);
    client.endTurn('failed', RETRYABLE_FAILURE);
    await assertNotRetried(client, label);
  }
});

test('journey: a failed reply that carries attachments is never regenerated silently', async () => {
  const client = new ChatClient(new FakeServer());
  client.type('把这一章做成思维导图');
  client.render();
  client.attach([{ type: 'image', filename: 'map.png', url: '/files/map.png' }]);
  client.endTurn('failed', RETRYABLE_FAILURE);
  await assertNotRetried(client, 'attachments');
});

test('journey: the server saying auto_retry:false or side_effects:true is never retried', async () => {
  const cases = [
    ['ERROR auto_retry:false', { ...RETRYABLE_FAILURE,
      metadata: { ...RETRYABLE_FAILURE.metadata, auto_retry: false } }],
    ['ERROR side_effects:true', { ...RETRYABLE_FAILURE,
      metadata: { ...RETRYABLE_FAILURE.metadata, side_effects: true } }],
    ['DONE auto_retry:false', { ...RETRYABLE_FAILURE, done: { status: 'failed', auto_retry: false } }],
    ['DONE side_effects:true', { ...RETRYABLE_FAILURE, done: { status: 'failed', side_effects: true } }],
    ['DONE only, no ERROR', { done: { status: 'failed', auto_retry: false, side_effects: true } }],
  ];
  for (const [label, options] of cases) {
    const client = new ChatClient(new FakeServer());
    client.type('问题');
    client.render();
    client.endTurn('failed', options);
    await assertNotRetried(client, label);
  }
  // A DONE that allows a retry never loosens what the ERROR forbade, and a
  // permissive DONE on a plain empty failure keeps the one silent retry.
  const permissive = new ChatClient(new FakeServer());
  permissive.type('问题');
  permissive.render();
  permissive.endTurn('failed', { ...RETRYABLE_FAILURE, done: { auto_retry: true, side_effects: false } });
  await permissive.advance(policy.AUTO_RETRY_DELAY_MS + 10);
  assert.equal(permissive.autoRetryCount, 1);
});

test('journey: a plain empty failure still gets its one silent retry', async () => {
  const client = new ChatClient(new FakeServer());
  client.type('问题');
  client.render();
  client.event({ type: 'progress', content: '', metadata: { stage: 'thinking' } });
  client.endTurn('failed', RETRYABLE_FAILURE);
  await client.advance(policy.AUTO_RETRY_DELAY_MS + 10);
  assert.equal(client.autoRetryCount, 1);
  assert.equal(client.server.turns.length, 2);
  client.endTurn('completed', { reply: '答案。' });
  await settle(client);
  assert.equal(client.assertCalm('recovered'), null);
});

/** A turn whose answer the server saved while this tab lost the socket. */
function savedAnswerLostLocally() {
  const server = new FakeServer();
  const client = new ChatClient(server);
  client.type('解释一下光合作用');
  client.render();
  const turn = client.serverTurn;
  const userRow = server.session('s1').messages.at(-1);
  client.dispatch({ type: 'SET_USER_ID', key: client.key, submissionId: turn.submissionId, id: userRow.id });
  client.render();
  client.stream('光合作用是');
  server.finish(turn, 'completed', '光合作用是植物把光能变成化学能的过程。');
  client.serverTurn = null;
  // The partial text would block the retry; the bubble here is empty.
  client.dispatch({ type: 'RESTORE_ASSISTANT', key: client.key,
    message: { id: -(++optimistic), role: 'assistant', content: '', events: [] } });
  server.up = false; // the transcript cannot be read
  client.socketGaveUp();
  return { server, client };
}

test('journey: Retry that cannot read the transcript never regenerates a saved answer blind', async () => {
  // The server comes back: the one re-check finds the saved answer.
  {
    const { server, client } = savedAnswerLostLocally();
    await client.advance(policy.AUTO_RETRY_DELAY_MS + 10);
    assert.equal(client.commands.filter((c) => c.type === 'regenerate').length, 0, 'no blind regenerate');
    assert.equal(server.turns.length, 1, 'no second (billed) turn');
    assert.ok(client.visibleLine(), 'the calm line stays meanwhile');
    assert.doesNotMatch(client.visibleLine(), /自动重试/);
    server.up = true;
    await client.advance(policy.RESEND_RECHECK_DELAY_MS + 10);
    assert.equal(client.reloads, 1, 'the transcript was re-read once');
    assert.equal(client.session.messages.at(-1).content, '光合作用是植物把光能变成化学能的过程。');
    assert.equal(server.turns.length, 1);
    await settle(client);
    assert.equal(client.assertCalm('saved answer kept'), null);
  }
  // Back online fires the re-check early.
  {
    const { server, client } = savedAnswerLostLocally();
    await client.advance(policy.AUTO_RETRY_DELAY_MS + 10);
    server.up = true;
    client.goOnline();
    await client.advance(0);
    assert.equal(client.reloads, 1);
    assert.equal(server.turns.length, 1);
    await settle(client);
    assert.equal(client.commands.filter((c) => c.type === 'regenerate').length, 0);
  }
  // Still down: the one re-check ends on the calm line; nothing loops.
  {
    const { server, client } = savedAnswerLostLocally();
    await settle(client);
    assert.equal(client.reloads, 0);
    assert.equal(server.turns.length, 1);
    assert.equal(client.commands.filter((c) => c.type === 'regenerate').length, 0);
    const line = client.assertCalm('still down');
    assert.ok(line);
    assert.doesNotMatch(line, /自动重试/);
    // The learner's own Retry, once the server is back, re-reads first.
    server.up = true;
    await client.resendLastMessage();
    assert.equal(client.reloads, 1);
    assert.equal(server.turns.length, 1, 'the saved answer is shown, not regenerated');
  }
});

test('journey: admission rejected with a cause keeps the specific calm line', async () => {
  const client = new ChatClient(new FakeServer());
  client.type('这个主题的问题');
  client.render();
  const event = transport.toStreamEvent({
    type: 'protocol_error', error_code: 'start_turn_rejected', retryable: true,
    message: 'MASTERY_BINDING_CHANGED: The learning path changed.',
    metadata: { cause_code: 'mastery_binding_changed' },
  });
  assert.equal(event.metadata.cause_code, 'mastery_binding_changed');
  client.handleEvent(client.key, event);
  await settle(client);
  assert.equal(client.autoRetryCount, 0, 'the learner chose a new topic: never resent for them');
  assert.equal(client.session.messages.at(-1).failedSubmissionCode, 'mastery_binding_changed');
  const line = client.assertCalm('admission');
  assert.match(line, /新的目标/);
  assert.match(line, /重新发送/);
});

test('journey: two windows on one conversation never start a duplicate turn', async () => {
  const server = new FakeServer();
  const a = new ChatClient(server, { sessionId: 'shared' });
  const b = new ChatClient(server, { sessionId: 'shared' });
  a.type('窗口 A 的问题');
  a.render();
  // window B regenerates while A's turn runs: refused, previous answer kept
  b.dispatch({ type: 'HYDRATE', key: 'shared', session: {
    sessionId: 'shared', isStreaming: false, status: 'completed', activeTurnId: null,
    messages: [
      { id: 1, role: 'user', content: '旧问题', requestSnapshot: { content: '旧问题' } },
      { id: 2, role: 'assistant', content: '旧回答', events: [] },
    ] } });
  b.render();
  b.regenerate();
  b.render();
  await settle(b);
  assert.equal(b.session.messages.at(-1).content, '旧回答', 'previous answer restored');
  assert.equal(b.session.status, 'completed', 'restored as it was');
  assert.equal(b.visibleLine(), null, 'a good answer gains no failure line');
  assert.equal(b.autoRetryCount, 0);
  b.assertCalm('window B');
  assert.equal(b.toasts.length, 1);
  // window B sends while A answers: kept as unsent with the specific calm line
  assert.equal(b.type('窗口 B 的新问题'), 'sent');
  b.render();
  await settle(b);
  assert.equal(b.autoRetryCount, 0, 'the other window is still answering: not resent behind the learner');
  assert.match(b.assertCalm('window B send'), /上一条回答还在生成中/);
  assert.equal(b.session.messages.at(-1).failedSubmissionCode, 'turn_in_progress');
  // A's turn fails; B's view of the server shows a newer user turn -> refresh, not a new turn
  a.endTurn('failed', { metadata: { error_code: 'worker_lost', retryable: true } });
  const turnsBefore = server.turns.length;
  const remote = server.getSession('shared');
  remote.messages.push({ id: 99, role: 'user', content: '另一个窗口的新问题', metadata: {} });
  const lastUser = a.session.messages.findLast((m) => m.role === 'user');
  assert.equal(resend.decideFailedTurnReplay(a.session.messages, lastUser, remote).kind, 'refresh');
  await settle(a);
  assert.ok(server.turns.length - turnsBefore <= 1, 'at most the one silent retry');
  a.assertCalm('window A');
});

test('journey: reopening an old failed conversation never starts a turn', async () => {
  const client = new ChatClient(new FakeServer(), { sessionId: 'old' });
  client.dispatch({ type: 'HYDRATE', key: 'old', session: {
    sessionId: 'old', isStreaming: false, status: 'failed', activeTurnId: null,
    messages: [
      { id: 1, role: 'user', content: '上周的问题', requestSnapshot: { content: '上周的问题' } },
      { id: 2, role: 'assistant', content: '', events: [
        { type: 'error', content: 'Traceback (most recent call last)', metadata: { turn_terminal: true, error_code: 'worker_lost', retryable: true } },
      ] },
    ] } });
  client.render();
  await settle(client);
  assert.equal(client.commands.length, 0, 'hydration schedules nothing');
  assert.match(client.assertCalm('reopen'), /重新生成/);
  // a stored "running" status from a crashed process reads as idle, never as answering
  assert.equal(idle.resolveLoadedRunStatus('running', 1, 10 * 86_400_000, 60_000), 'idle');
  // the learner's own click retries it
  client.regenerate();
  assert.equal(client.commands.length, 1);
});

test('journey: very long, emoji and empty input', async () => {
  const client = new ChatClient(new FakeServer());
  assert.equal(client.type(''), 'ignored');
  assert.equal(client.type('   \n\t '), 'ignored');
  assert.equal(client.commands.length, 0);
  const long = '为什么'.repeat(40_000);
  assert.equal(client.type(long), 'sent');
  client.endTurn('completed');
  client.render();
  const emoji = '🧬🔬 什么是 DNA？👩‍🔬';
  assert.equal(client.type(emoji), 'sent');
  assert.equal(client.commands.at(-1).content, emoji);
  // a backend that still refuses an empty question explains calmly
  client.endTurn('failed', { error: 'HARNESS_INPUT_REQUIRED: Enter a question or attach a readable source.', metadata: {} });
  await settle(client);
  assert.equal(client.autoRetryCount, 0);
  assert.match(client.assertCalm('input'), /写下问题/);
  // fingerprints of huge or odd input never throw
  assert.equal(typeof guard.sendFingerprint(long, [{ filename: '😀.pdf', base64: 'x'.repeat(10) }], { a: 1n === 1n }), 'string');
  const circular = {};
  circular.self = circular;
  assert.equal(typeof guard.sendFingerprint('x', null, circular), 'string');
});

test('journey: English learner sees English, every code is calm in both languages', async () => {
  const codes = ['worker_lost', 'provider_rejected', 'model_rate_or_quota_limit', 'account_sign_in_required',
    'execution_source_context_changed', 'mastery_binding_changed', 'surface_tool_unavailable',
    'input_required', 'capability_finish_rejected', 'harness_unavailable', 'totally_unknown_code'];
  for (const language of ['en-US', 'zh-CN']) {
    for (const code of codes) {
      const client = new ChatClient(new FakeServer(), { language });
      client.type('q');
      client.render();
      client.endTurn('failed', { error: `${code.toUpperCase()}: raw`, metadata: { cause_code: code, retryable: false } });
      await settle(client);
      const line = client.assertCalm(`${language} ${code}`);
      assert.ok(line);
      if (language === 'en-US') assert.doesNotMatch(line, /[\u4e00-\u9fff]/);
    }
  }
});

test('journey: the send guard never holds back a real message', () => {
  const pending = { key: 'k', fingerprint: guard.sendFingerprint('hi'), at: 0, frame: 'f1' };
  const base = { selectedKey: 'k', fingerprint: pending.fingerprint, now: 100, frame: 'f1' };
  assert.equal(guard.isDuplicateSend(pending, base), true);
  assert.equal(guard.isDuplicateSend(pending, { ...base, frame: 'f2' }), false, 'after a render and the turn ended');
  assert.equal(guard.isDuplicateSend(pending, { ...base, frame: 'f2', liveStreaming: true }), true);
  assert.equal(guard.isDuplicateSend(pending, { ...base, fingerprint: guard.sendFingerprint('hello') }), false);
  assert.equal(guard.isDuplicateSend(pending, { ...base, now: guard.DUPLICATE_SEND_WINDOW_MS }), false);
  assert.equal(guard.isDuplicateSend(pending, { ...base, now: -5 }), false, 'clock moved backwards');
  assert.equal(guard.isDuplicateSend(pending, { ...base, replay: true }), false);
  assert.equal(guard.isDuplicateSend(pending, { ...base, selectedKey: 'other' }), false);
  assert.equal(guard.isDuplicateSend(null, base), false);
});

// ------------------------------------------------- Continue a failed task ---

const resumePhrases = (() => {
  // The backend resumes the saved task only for its exact phrases.
  const source = fs.readFileSync(path.join(root, 'integration/harness_execution.py'), 'utf8');
  const block = /_RESUME_PHRASES = frozenset\(\{([\s\S]*?)\}\)/.exec(source)[1];
  return new Set([...block.matchAll(/'([^']+)'/g)].map((m) => m[1]));
})();

const failedHarnessTurn = (extra = {}) => ({
  error: 'EXECUTION_TURN_FAILED: delivery lost',
  metadata: { error_code: 'internal_error', retryable: true, task_id: 'task-abc', status: 'failed',
    auto_retry: false, side_effects: true, ...extra },
});

test('journey: a long task fails mid-way — Continue resumes the same task instead of starting over', async () => {
  for (const language of ['zh-CN', 'en-US']) {
    const server = new FakeServer();
    const client = new ChatClient(server, { language });
    client.type(language.startsWith('zh') ? '把第三章整理成笔记并生成练习' : 'Turn chapter 3 into notes and exercises');
    client.render();
    client.event({ type: 'tool_call', content: 'write_file', metadata: {} });
    client.stream(language.startsWith('zh') ? '已经整理了前两节……' : 'The first two sections are done…');
    client.endTurn('failed', failedHarnessTurn());
    await settle(client);
    assert.equal(client.autoRetryCount, 0, 'a task that already wrote files is never redone silently');
    const line = client.assertCalm(`${language} continue`);
    const label = failure.learnerFailureCopy({ kind: 'incomplete', language, canContinue: true }).continueLabel;
    assert.ok(line.includes(label), line);
    const before = client.commands.length;
    assert.equal(client.pressContinue(), 'sent');
    const command = client.commands.at(-1);
    assert.equal(client.commands.length, before + 1);
    assert.equal(command.type, 'start_turn', 'Continue is a new message, not a regenerate of the old one');
    assert.ok(resumePhrases.has(command.content.toLowerCase()), `backend resumes on "${command.content}"`);
    assert.equal(client.session.messages.at(-2).content, failure.continueCommand(language), 'the earlier reply is kept');
  }
});

test('journey: Continue is offered only when there is a saved task to pick up', async () => {
  const cases = [
    ['no saved task', { task_id: undefined }],
    ['learner pressed Stop', { status: 'cancelled' }],
    ['failed follow-up round', { follow_up_round: true }],
    ['server says not retryable', { retryable: false }],
    ['material changed', { cause_code: 'execution_source_context_changed', retryable: false }],
    ['account needs sign-in', { error_code: 'account_sign_in_required' }],
    ['usage limit', { error_code: 'insufficient_quota' }],
  ];
  for (const [label, extra] of cases) {
    const client = new ChatClient(new FakeServer());
    client.type('问题');
    client.render();
    client.endTurn('failed', failedHarnessTurn(extra));
    await settle(client);
    assert.equal(client.canContinue(), false, label);
    assert.equal(client.pressContinue(), 'unavailable', label);
    client.assertCalm(label);
  }
  const busy = new ChatClient(new FakeServer());
  busy.type('问题');
  busy.render();
  busy.endTurn('failed', failedHarnessTurn({ cause_code: 'harness_unavailable' }));
  await settle(busy);
  assert.equal(busy.canContinue(), true, 'a task service that stalled can be picked up again');
});

test('journey: a conversation that was still finishing reads calm and is retried', () => {
  for (const language of ['zh-CN', 'en-US']) {
    const result = failure.classifyTurnFailure({ code: 'execution_conversation_busy',
      content: 'execution_conversation_busy' });
    assert.equal(result.kind, 'busy');
    assert.equal(result.autoRetry, true);
    const line = failure.learnerFailureCopy({ kind: result.kind, language, canRetry: true }).text;
    for (const pattern of LANGUAGE_RAW) assert.doesNotMatch(line, pattern);
  }
});

test('journey: ordinary questions that mention continuing never resume an old task', () => {
  for (const text of ['继续讲第四章', 'Continue with chapter 4', '続けて第4章を説明して']) {
    assert.equal(resumePhrases.has(text.toLowerCase()), false, text);
  }
  for (const text of ['继续', 'continue', '続ける', '続けて', '再開']) assert.ok(resumePhrases.has(text), text);
});
