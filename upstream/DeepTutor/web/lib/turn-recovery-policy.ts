/**
 * When the chat client recovers a failed or stalled turn on its own.
 *
 * Pure decisions, owned here, executed by ChatStateAdapter through the
 * existing Resend path (resendLastMessage -> decideFailedTurnReplay ->
 * regenerate / resend with the original client_submission_id, ADR 0015).
 * Nothing here invents a new turn identity: a replay of a running or
 * completed submission returns the original turn on the server, and a failed
 * one is the documented retry case.
 *
 * Dependency-free so `node --test` can load it (tests/learner-failure.test.mjs).
 */

export interface AutoRetryInput {
  /** The failure classifier allows a silent retry (learner-failure.ts). */
  failureAllowsAutoRetry: boolean;
  /** The failed request can be replayed (its request snapshot is known). */
  hasRequestSnapshot: boolean;
  /** This request was already retried automatically once (per snapshot,
   *  and at most once per conversation per AUTO_RETRY_COOLDOWN_MS). */
  alreadyRetried: boolean;
  /** The failed reply already shows text. Regenerating would replace it. */
  hasPartialContent: boolean;
  /**
   * The failed attempt did something a regenerate would repeat or replace:
   * it called tools, showed a tool / question / mastery card, waited for the
   * learner, produced a result or attachment, or the server marked it
   * `side_effects: true` / `auto_retry: false`. Never retried silently.
   */
  hasSideEffects: boolean;
  /** The conversation is the one on screen (Resend acts on the selected one). */
  isSelected: boolean;
  isStreaming: boolean;
  /** A question card is waiting for the learner; never answer it for them. */
  hasPendingUserInput: boolean;
  /** The learner cancelled; a stop is never retried. */
  cancelled: boolean;
  /** Browser is offline: retrying now would only fail again. */
  online: boolean;
}

export type AutoRetryDecision =
  /** Retry now (after AUTO_RETRY_DELAY_MS). */
  | "retry"
  /** Everything allows a retry except the network: retry once it is back. */
  | "wait_online"
  /** Leave the calm failure line in place. */
  | "skip";

/** Retry a failed turn once, silently, only when nothing can be lost. */
export function decideAutoRetry(input: AutoRetryInput): AutoRetryDecision {
  if (!input.failureAllowsAutoRetry || input.cancelled) return "skip";
  if (!input.hasRequestSnapshot || input.alreadyRetried) return "skip";
  if (!input.isSelected || input.isStreaming || input.hasPendingUserInput) return "skip";
  // Partial answers are kept: the learner may be reading them. They get the
  // calm line with a Regenerate action instead of a silent replacement.
  if (input.hasPartialContent) return "skip";
  // Tool writes, commands and cards must never run twice behind the
  // learner's back; the calm line keeps a manual Retry for them.
  if (input.hasSideEffects !== false) return "skip";
  return input.online ? "retry" : "wait_online";
}

export function shouldAutoRetryFailedTurn(input: AutoRetryInput): boolean {
  return decideAutoRetry(input) === "retry";
}

/** The parts of a chat message the recovery policy looks at. */
export interface RecoveryMessage {
  role: string;
  content?: string;
  attachments?: readonly unknown[];
  events?: readonly {
    type: string;
    content?: unknown;
    metadata?: Record<string, unknown> | null;
  }[];
  failedSubmission?: boolean;
  failedSubmissionCode?: string;
  orphanedFailedTurn?: {
    status?: unknown;
    failure_code?: unknown;
    cause_code?: unknown;
    error?: unknown;
    retryable?: unknown;
    auto_retry?: unknown;
    side_effects?: unknown;
  };
  requestSnapshot?: unknown;
}

/** What a visibly failed tail says about the failure, in classifier input form. */
export interface FailedTail {
  failureInput: {
    cause?: unknown;
    code?: unknown;
    rejection?: unknown;
    reason?: unknown;
    content?: unknown;
    retryable?: unknown;
    autoRetry?: unknown;
    sideEffects?: unknown;
  };
  /** The failed reply already shows text that must be kept. */
  partial: boolean;
  /** The failed attempt ran tools, showed a card or result, waited for the
   *  learner, carried attachments, or the server forbade a silent retry. */
  sideEffects: boolean;
  /** The request snapshot of the last user message, replayed by a retry. */
  snapshot: unknown;
}

const REPLY_EVENTS = new Set(["result", "tool_call", "tool_result", "wait_for_input"]);

/** Events whose work a regenerate would run again or throw away. */
const SIDE_EFFECT_EVENTS = new Set(["tool_call", "tool_result", "wait_for_input", "result"]);

/** Progress / metadata markers of a question card (ask_user, mastery). */
const CARD_METADATA_KEYS = [
  "ask_user",
  "ask_user_draft",
  "ask_user_resolved",
  "tool_metadata",
  "card",
  "mastery_question",
  "mastery_explain",
];

function hasCardMetadata(metadata: Record<string, unknown> | null | undefined): boolean {
  if (!metadata || typeof metadata !== "object") return false;
  return CARD_METADATA_KEYS.some((key) => {
    const value = metadata[key];
    return value !== undefined && value !== null && value !== false;
  });
}

/** The server forbids a silent retry of this turn (terminal ERROR / DONE,
 *  replayed turns): `auto_retry: false` or `side_effects: true`. */
export function serverForbidsAutoRetry(
  metadata: Record<string, unknown> | null | undefined,
): boolean {
  if (!metadata || typeof metadata !== "object") return false;
  return metadata.auto_retry === false || metadata.side_effects === true;
}

/**
 * Did this failed assistant reply already do something that a regenerate
 * would repeat (tool writes, commands, cards, a wait for the learner) or
 * throw away (a result, an attachment)?
 */
export function replyHasSideEffects(message: RecoveryMessage | undefined): boolean {
  if (!message || message.role !== "assistant") return false;
  if ((message.attachments ?? []).length > 0) return true;
  return (message.events ?? []).some((event) => {
    if (SIDE_EFFECT_EVENTS.has(event.type)) return true;
    if (typeof event.type === "string" && event.type.includes("card")) return true;
    if (hasCardMetadata(event.metadata)) return true;
    return serverForbidsAutoRetry(event.metadata);
  });
}

/**
 * Look at the end of a conversation after a turn ended. Only a tail that
 * visibly failed (an unsent message, an orphaned failed turn, a reply ending
 * in a terminal error, or an empty reply) is described; a good answer returns
 * null so it can never be retried.
 */
export function inspectFailedTail(
  messages: readonly RecoveryMessage[],
  hasVisibleContent: (content: string) => boolean,
): FailedTail | null {
  const tail = messages[messages.length - 1];
  if (!tail) return null;
  const terminal = tail.role === "assistant"
    ? [...(tail.events ?? [])].reverse().find(
        (event) => event.type === "error" && Boolean(event.metadata?.turn_terminal),
      )
    : undefined;
  const unsent = tail.role === "user" && tail.failedSubmission === true;
  // The learner ended a stopped turn on purpose: there is no failure to recover from.
  const orphaned = tail.role === "user" && tail.orphanedFailedTurn?.status !== "cancelled"
    ? tail.orphanedFailedTurn
    : undefined;
  const partial = tail.role === "assistant" && hasVisibleContent(tail.content ?? "");
  const emptyReply = tail.role === "assistant" && !partial &&
    !(tail.attachments ?? []).length &&
    !(tail.events ?? []).some((event) => REPLY_EVENTS.has(event.type));
  if (!unsent && !orphaned && !terminal && !emptyReply) return null;
  const metadata = (terminal?.metadata ?? {}) as Record<string, unknown>;
  const failureInput = unsent
    ? { code: tail.failedSubmissionCode || "connection_unavailable" }
    : orphaned
      ? {
          cause: orphaned.cause_code,
          code: orphaned.failure_code,
          content: orphaned.error,
          retryable: orphaned.retryable,
          autoRetry: orphaned.auto_retry,
          sideEffects: orphaned.side_effects,
        }
      : {
          cause: metadata.cause_code,
          code: metadata.error_code,
          rejection: metadata.rejection_reason,
          reason: metadata.reason,
          content: terminal?.content,
          retryable: metadata.retryable,
          autoRetry: metadata.auto_retry,
          sideEffects: metadata.side_effects,
        };
  const lastUser = [...messages]
    .reverse()
    .find((message) => message.role === "user" && message.requestSnapshot);
  const sideEffects =
    replyHasSideEffects(tail) ||
    (orphaned ? serverForbidsAutoRetry(orphaned as Record<string, unknown>) : false);
  return { failureInput, partial, sideEffects, snapshot: lastUser?.requestSnapshot };
}

export type UnreadableTranscriptDecision =
  /** The question never reached storage: resend it under its original
   *  client_submission_id (ADR 0015), which the server deduplicates. */
  | "resend_unsaved"
  /** The question is saved, so the server may already hold its answer.
   *  Read the transcript again once (back online or after a short wait). */
  | "recheck_later"
  /** Leave the calm line and the manual Retry; nothing runs. */
  | "keep_calm_line";

/**
 * Retry/Resend could not read the conversation from the server. A saved
 * question is never regenerated blind: that could replace an answer the
 * server already saved and bill a second turn. It is re-checked once; a
 * re-check that still cannot read the transcript ends on the calm line.
 */
export function decideUnreadableTranscript(input: {
  /** The last user row has a server id (it is persisted). */
  savedUserRow: boolean;
  /** This attempt is itself the one re-check. */
  isRecheck: boolean;
}): UnreadableTranscriptDecision {
  if (!input.savedUserRow) return "resend_unsaved";
  return input.isRecheck ? "keep_calm_line" : "recheck_later";
}

/** When no `online` event comes first, the one re-check runs after this. */
export const RESEND_RECHECK_DELAY_MS = 8_000;

/** Delay before the silent retry: long enough for a restarting worker. */
export const AUTO_RETRY_DELAY_MS = 1_200;

/** A conversation is never auto-retried twice within this window, which
 *  makes a retry loop impossible even if a reload rebuilt the snapshot. */
export const AUTO_RETRY_COOLDOWN_MS = 60_000;

/** Only failures seen live in this tab are retried: opening an old failed
 *  conversation must never start a turn behind the learner's back. */
export function withinCooldown(lastRetryAt: number | undefined, now: number): boolean {
  return typeof lastRetryAt === "number" && now - lastRetryAt < AUTO_RETRY_COOLDOWN_MS;
}

export type StalledTurnDecision =
  | { kind: "wait" }
  /** Ask the server what happened to the session's turns. */
  | { kind: "reconcile" }
  /** Give the composer back: the start never reached the server. */
  | { kind: "release_unsent" };

export interface StalledTurnInput {
  /** Watchdog found a streaming turn with no server turn id past the idle window. */
  idleWithoutTurnId: boolean;
  /** The conversation already exists on the server. */
  hasSessionId: boolean;
  /** Consecutive idle windows observed for this stalled start. */
  idleTicks: number;
}

/**
 * A start_turn that never produced a server turn id used to keep the composer
 * in "answering" forever while the socket stayed open. After one idle window a
 * saved conversation is reconciled with the server; a draft that still has no
 * id after a second window is released as an unsent message (its retry reuses
 * the same client_submission_id, so a late admission cannot duplicate it).
 */
export function decideStalledTurn(input: StalledTurnInput): StalledTurnDecision {
  if (!input.idleWithoutTurnId || input.idleTicks < 1) return { kind: "wait" };
  if (input.hasSessionId) return { kind: "reconcile" };
  return input.idleTicks >= 2 ? { kind: "release_unsent" } : { kind: "wait" };
}

/**
 * After a reconcile of a stalled saved conversation: if the server still runs
 * a turn, reload (which resubscribes and replays its events); otherwise end the
 * local turn as failed so the silent-retry path can take over.
 */
export function decideReconcileOutcome(remoteActiveTurn: boolean): "reload" | "end_failed" {
  return remoteActiveTurn ? "reload" : "end_failed";
}

/** Failure kinds whose saved task can simply be picked up again. A changed
 *  source, topic or account, a usage limit or a refused request needs the
 *  learner to do something else first. */
const CONTINUABLE_KINDS = new Set(["connection", "busy", "service_down", "incomplete", "tool_unavailable"]);

/**
 * May the learner press Continue on this failed reply? Only a turn that ended
 * with a saved Harness task (`task_id` on its terminal error) and was not
 * stopped by the learner: Continue sends the resume phrase, and the backend
 * resumes that same task in its own session, keeping its tool results and
 * files instead of running everything again. A failed follow-up round is
 * not resumable on its own (its first round already answered).
 */
export function canContinueFailedTask(input: {
  /** `metadata` of the reply's terminal error event. */
  metadata: Record<string, unknown> | null | undefined;
  /** The classifier's kind for that failure (learner-failure.ts). */
  kind: string;
  isStreaming: boolean;
  /** This is the newest reply in the visible conversation. */
  isLastAssistant: boolean;
}): boolean {
  const metadata = input.metadata;
  if (!metadata || typeof metadata !== "object") return false;
  if (input.isStreaming || !input.isLastAssistant) return false;
  if (metadata.status === "cancelled" || metadata.follow_up_round === true) return false;
  if (metadata.retryable === false) return false;
  const taskId = metadata.task_id;
  if (typeof taskId !== "string" || !taskId) return false;
  return CONTINUABLE_KINDS.has(input.kind);
}
