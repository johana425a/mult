import { buildVisiblePath, type BranchMessage } from "./message-branches";

type MessageId = number | string;

interface ChatBranchMessage extends BranchMessage {
  role: "user" | "assistant" | "system";
  /** Set when this submission never reached the server (#1594): the turn
   *  left no assistant row, so the unsent user row is the retry handle. */
  failedSubmission?: boolean;
  /** A quota fallback kept the text but not enough context for safe resend. */
  failedSubmissionNeedsReview?: boolean;
  orphanedFailedTurn?: { retryable: boolean };
  /** A finished answer that a failed regeneration did not replace. */
  unfinishedReplacement?: unknown;
}

/** A failed turn can be retried only while its tail is on the visible branch:
 *  either the failed assistant reply, or a user row flagged as never sent. */
export function isFailedTurnVisible<T extends ChatBranchMessage>(
  messages: T[],
  selectedBranches: Record<string, number>,
  status: string,
  isStreaming: boolean,
): boolean {
  if (isStreaming || (status !== "failed" && status !== "rejected")) return false;
  const tail = messages[messages.length - 1];
  if (tail?.role === "assistant") {
    if (tail.unfinishedReplacement) return false;
    return buildVisiblePath(messages, selectedBranches).messages.at(-1) === tail;
  }
  if (tail?.role === "user" && tail.failedSubmission && !tail.failedSubmissionNeedsReview) {
    return buildVisiblePath(messages, selectedBranches).messages.at(-1) === tail;
  }
  if (tail?.role === "user" && tail.orphanedFailedTurn?.retryable) {
    return buildVisiblePath(messages, selectedBranches).messages.at(-1) === tail;
  }
  return false;
}

/** An answer that ended on its own, with something to show. Regenerating it may
 *  only replace it once the new answer is complete. */
export function isFinishedAnswer(message: {
  content?: string;
  attachments?: readonly unknown[];
  events?: readonly { type: string; metadata?: Record<string, unknown> | null }[];
}): boolean {
  return Boolean(message.content?.trim() || message.attachments?.length) &&
    !message.events?.some(
      (event) => event.type === "error" && Boolean(event.metadata?.turn_terminal),
    );
}

/** What a refused message is sent again with. Everything stays as written; only
 *  a refusal for lack of a usable model takes the conversation's current one. */
export function resendSnapshot<S, T extends { llmSelection?: S | null }>(
  snapshot: T,
  refusalCode: string | undefined,
  currentSelection: S | null,
): T {
  return refusalCode === "model_selection_required"
    ? { ...snapshot, llmSelection: currentSelection }
    : snapshot;
}

/** The transcript and status left once its unsent last message is discarded. */
export function withoutUnsentTail<T extends ChatBranchMessage & {
  events?: readonly { type: string; metadata?: Record<string, unknown> | null }[];
}>(messages: readonly T[]): { messages: T[]; failed: boolean } {
  const rest = messages.slice(0, -1);
  const tail = rest.at(-1);
  return {
    messages: rest,
    failed: Boolean(tail?.failedSubmission) || Boolean(tail?.events?.some(
      (event) => event.type === "error" && Boolean(event.metadata?.turn_terminal),
    )),
  };
}

interface LocalMessage {
  id?: MessageId;
  parentMessageId?: MessageId | null;
  failedSubmissionId?: string;
}

interface RemoteMessage {
  id: MessageId;
  role: "user" | "assistant" | "system";
  content: string;
  parent_message_id?: MessageId | null;
  metadata?: Record<string, unknown>;
}

interface RemoteSession {
  status?: string | null;
  active_turns?: readonly unknown[];
  messages?: readonly RemoteMessage[];
}

type ReplayDecision =
  | { kind: "refresh" }
  | { kind: "regenerate" }
  | { kind: "reconcile_regenerate"; userId: MessageId }
  | { kind: "resend" };

function isPersistedId(id: unknown): id is MessageId {
  return (typeof id === "number" && id > 0) ||
    (typeof id === "string" && id.length > 0);
}

function sameParent(left: MessageId | null | undefined, right: MessageId | null | undefined): boolean {
  return left == null ? right == null : right != null && String(left) === String(right);
}

/** Distinguish this failed turn from an earlier completed turn in the session. */
export function decideFailedTurnReplay(
  localMessages: readonly LocalMessage[],
  lastUser: LocalMessage & { requestSnapshot: { content: string } },
  remote: RemoteSession,
): ReplayDecision {
  if (remote.active_turns?.length) return { kind: "refresh" };
  const knownIds = new Set(
    localMessages.filter((message) => isPersistedId(message.id)).map((message) => String(message.id)),
  );
  const newRows = (remote.messages ?? []).filter(
    (message) => message.role !== "system" && !knownIds.has(String(message.id)),
  );

  if (isPersistedId(lastUser.id)) {
    return newRows.length > 0 || remote.status === "completed"
      ? { kind: "refresh" }
      : { kind: "regenerate" };
  }

  if (lastUser.failedSubmissionId) {
    const rows = remote.messages ?? [];
    const ownRowIndex = rows.findIndex(
      (message) => message.role === "user" &&
        message.metadata?.client_submission_id === lastUser.failedSubmissionId,
    );
    if (ownRowIndex < 0) return { kind: "resend" };
    const ownRow = rows[ownRowIndex];
    // Regenerate operates on the server's latest user turn. Another tab may
    // have submitted a newer turn after this one's row was persisted.
    if (rows.slice(ownRowIndex + 1).some((message) => message.role === "user")) {
      return { kind: "refresh" };
    }
    return ["failed", "rejected", "cancelled"].includes(remote.status ?? "") &&
      sameParent(ownRow.parent_message_id, lastUser.parentMessageId)
      ? { kind: "reconcile_regenerate", userId: ownRow.id }
      : { kind: "refresh" };
  }

  const persistedUser = [...newRows].reverse().find((message) => message.role === "user");
  if (persistedUser) {
    return ["failed", "rejected", "cancelled"].includes(remote.status ?? "") &&
      persistedUser.content === lastUser.requestSnapshot.content &&
      sameParent(persistedUser.parent_message_id, lastUser.parentMessageId)
      ? { kind: "reconcile_regenerate", userId: persistedUser.id }
      : { kind: "refresh" };
  }
  return newRows.length > 0 ? { kind: "refresh" } : { kind: "resend" };
}
