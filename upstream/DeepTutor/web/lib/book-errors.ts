/**
 * Book API failures, in the reader's language.
 *
 * The server's `detail.message` is English prose written for whoever reads the
 * logs, and relaying it straight into a toast put an English sentence in the
 * middle of a Chinese UI — and, in the revision case, an actively misleading
 * one ("another collaborator" on a book with exactly one reader). The code is
 * the stable part of the contract, so the wording belongs here.
 */

import { BookApiError } from "@/lib/book-api";
import type { Block, Book } from "@/lib/book-types";
import { learnerActionErrorText, type LearnerActionKind } from "@/lib/learner-failure";
import { modelFailureReason } from "@/lib/service-message";

type Translate = (key: string, options?: Record<string, unknown>) => string;

const CODE_MESSAGES: Record<string, string> = {
  book_revision_conflict:
    "This book changed while you were working on it. The latest version is loaded — try again.",
  book_revision_required: "Refresh this shared book before editing it.",
  book_paused: "Generation is paused. Continue generating, then try again.",
};

/**
 * Why the model stopped *book* halfway. Empty when it goes on, when the reader
 * paused it, and for the raw text that books stopped by an earlier version hold.
 */
export function bookStopReason(book: Pick<Book, "status" | "metadata"> | null | undefined): string {
  return book?.status === "paused" ? modelFailureReason(book.metadata?.pause_reason) : "";
}

/** Why the model did not write *block*. Empty when the model is not the reason. */
export function blockFailureReason(block: Pick<Block, "metadata">): string {
  const failure = block.metadata?.failure as { reason?: unknown } | undefined;
  return modelFailureReason(failure?.reason);
}

/**
 * The message to show for a failed book operation. A known code gets its
 * translated sentence, a failed model call the reason; anything else gets the
 * calm line for the action (lib/learner-failure.ts), never the server's or the
 * browser's raw text.
 */
export function bookErrorMessage(
  error: unknown,
  t: Translate,
  language?: unknown,
  action: LearnerActionKind = "action",
): string {
  if (error instanceof BookApiError && error.code) {
    const known = CODE_MESSAGES[error.code];
    if (known) return t(known);
    const reason = modelFailureReason(error.detail);
    if (reason) return reason;
  }
  return learnerActionErrorText(error, action, language);
}

/** The codes this module has wording for — exported for the test to assert on. */
export const KNOWN_BOOK_ERROR_CODES = Object.keys(CODE_MESSAGES);
