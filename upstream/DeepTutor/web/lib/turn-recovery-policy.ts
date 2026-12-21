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

/** Retry a failed turn once, silently, only when nothing can be lost. */
export function shouldAutoRetryFailedTurn(input: AutoRetryInput): boolean {
  if (!input.failureAllowsAutoRetry || input.cancelled) return false;
  if (!input.hasRequestSnapshot || input.alreadyRetried) return false;
  if (!input.isSelected || input.isStreaming || input.hasPendingUserInput) return false;
  // Partial answers are kept: the learner may be reading them. They get the
  // calm line with a Regenerate action instead of a silent replacement.
  if (input.hasPartialContent) return false;
  return input.online;
}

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
