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

/**
 * The line for a caught error of a learner action. Never raw: a sentence of the
 * app's own services says what happened, anything else becomes the calm line.
 */
export function calmActionError(error: unknown, kind: LearnerActionKind = "action"): string {
  const message = error instanceof Error ? error.message : "";
  if (isKnownServiceMessage(message)) return serviceMessage(message);
  return learnerActionErrorText(error, kind, i18n?.language);
}

/** What the pages themselves say when the service gave no reason. */
const NO_REASON = /^Request failed \(\d{3}\)$/;

/**
 * The same on a settings page. There a reason that nobody translated is still
 * shown, because it can name the file, the address or the program in the way.
 */
export function settingsErrorText(error: unknown, kind: LearnerActionKind = "action"): string {
  const message = error instanceof Error ? error.message : String(error ?? "");
  if (isKnownServiceMessage(message)) return serviceMessage(message);
  return !NO_REASON.test(message) && !looksRawForLearner(message, i18n?.language, false)
    ? serviceMessage(message)
    : learnerActionErrorText(error, kind, i18n?.language);
}

/** The calm line for a learner action that did not finish. */
export function calmActionNotice(kind: LearnerActionKind = "action"): string {
  return learnerActionNotice(kind, i18n?.language);
}
