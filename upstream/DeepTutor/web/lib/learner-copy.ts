/**
 * App-side shortcuts to the learner-failure owner (lib/learner-failure.ts)
 * that read the interface language from the shared i18next instance, for
 * components and helpers that have no `i18n` of their own in scope.
 * The copy itself lives only in lib/learner-failure.ts.
 */
import i18n from "i18next";
import { isKnownServiceMessage, serviceMessage } from "@/lib/service-message";
import {
  learnerActionErrorText,
  learnerActionNotice,
  looksRawForLearner,
  type LearnerActionKind,
} from "@/lib/learner-failure";

/** What a page puts in front of the reason: "Request failed (400): …", "Failed to save the goal (409): …". */
const BEFORE_THE_REASON = /^[^\n:]*\(\d{3}\): /;

/** The service's own sentence inside the words of the page and the `{"detail": …}` around it. */
function reasonGiven(message: string): string {
  const reason = message.replace(BEFORE_THE_REASON, "");
  try {
    const detail: unknown = (JSON.parse(reason) as { detail?: unknown } | null)?.detail;
    return typeof detail === "string" ? detail : reason;
  } catch {
    return reason;
  }
}

/**
 * The line for a caught error of a learner action. Never raw: a sentence of the
 * app's own services says what happened, anything else becomes the calm line.
 */
export function calmActionError(error: unknown, kind: LearnerActionKind = "action"): string {
  const message = reasonGiven(error instanceof Error ? error.message : "");
  if (isKnownServiceMessage(message)) return serviceMessage(message);
  return learnerActionErrorText(error, kind, i18n?.language);
}

/** Why something could not be opened. Empty when nobody wrote a reason for the reader. */
export function knownReason(error: unknown): string {
  const message = error instanceof Error ? error.message : "";
  return isKnownServiceMessage(message) ? serviceMessage(message) : "";
}

/** What the pages themselves say when the service gave no reason. */
const NO_REASON = /^(?:Request failed \(\d{3}\)|Internal Server Error|Bad Gateway|Service Unavailable|Gateway Timeout)$/;

/**
 * The same on a settings page. There a reason that nobody translated is still
 * shown, because it can name the file, the address or the program in the way.
 */
export function settingsErrorText(error: unknown, kind: LearnerActionKind = "action"): string {
  const message = error instanceof Error ? error.message : String(error ?? "");
  if (isKnownServiceMessage(message)) return serviceMessage(message);
  if (i18n?.exists?.(message)) return i18n.t(message);
  // A SyntaxError is an answer that was no JSON: its text is about brackets.
  return error instanceof SyntaxError || NO_REASON.test(message) || looksRawForLearner(message, i18n?.language, false)
    ? learnerActionErrorText(error, kind, i18n?.language)
    : serviceMessage(message);
}

/** The calm line for a learner action that did not finish. */
export function calmActionNotice(kind: LearnerActionKind = "action"): string {
  return learnerActionNotice(kind, i18n?.language);
}
