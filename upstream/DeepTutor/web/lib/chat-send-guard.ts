/**
 * Drops the second copy of one send.
 *
 * A double click, a double Enter or a re-entrant handler can call
 * `sendMessage` twice before React re-renders, while the chat state still
 * says "not answering" — and with no conversation selected yet, the second
 * call would even open a second conversation. The composer clears its text
 * after the first call, but a send carried by attachments or references alone
 * has nothing to clear. This guard recognises the duplicate by its content
 * within a short window and drops it; a deliberate new message is never held
 * back, and nothing is ever locked (the window expires by itself).
 *
 * Dependency-free so `node --test` can load it (tests/chat-user-journeys.test.mjs).
 */

/** Long enough for a double click or key repeat, short enough to never block a real send. */
export const DUPLICATE_SEND_WINDOW_MS = 1_500;

export interface PendingSend {
  /** The conversation key the first copy went to (a draft key for a new chat). */
  key: string;
  fingerprint: string;
  at: number;
  /** The rendered chat state the first copy saw (identity only). */
  frame?: unknown;
}

export interface SendAttempt {
  /** The selected conversation when the attempt arrives (null: a new chat). */
  selectedKey: string | null;
  fingerprint: string;
  now: number;
  /** Replays (silent retry, resend) are never duplicates. */
  replay?: boolean;
  /** The rendered chat state this attempt sees (identity only). */
  frame?: unknown;
  /** The attempt's conversation is answering right now. */
  liveStreaming?: boolean;
}

/** A stable description of what is being sent. */
export function sendFingerprint(
  content: string,
  attachments?: readonly { filename?: string; url?: string; base64?: string }[] | null,
  extra?: unknown,
): string {
  const files = (attachments ?? [])
    .map((item) => `${item.filename ?? ""}|${item.url ?? ""}|${(item.base64 ?? "").length}`)
    .join(",");
  let tail = "";
  if (extra !== undefined) {
    try {
      tail = JSON.stringify(extra) ?? "";
    } catch {
      tail = "";
    }
  }
  return `${content.trim()}\u0000${files}\u0000${tail}`;
}

/** Is this attempt the second copy of a send that is still starting? */
export function isDuplicateSend(pending: PendingSend | null | undefined, next: SendAttempt): boolean {
  if (!pending || next.replay) return false;
  if (next.now - pending.at < 0 || next.now - pending.at >= DUPLICATE_SEND_WINDOW_MS) return false;
  if (pending.fingerprint !== next.fingerprint) return false;
  // Same conversation, or no conversation selected yet because the first
  // copy's new chat has not rendered.
  if (next.selectedKey !== null && next.selectedKey !== pending.key) return false;
  // Before a re-render the first copy is invisible to the state; after one, it
  // is a duplicate only while its turn is still running. A first copy that
  // already ended (a fast failure) never holds back the learner's next try.
  const sameFrame = pending.frame !== undefined && pending.frame === next.frame;
  return sameFrame || next.liveStreaming === true;
}

/** The fingerprint of a Regenerate click (same conversation, same frame). */
export const REGENERATE_FINGERPRINT = "\u0001regenerate";
