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

/** The calm line for a learner action that did not finish. */
export function calmActionNotice(kind: LearnerActionKind = "action"): string {
  return learnerActionNotice(kind, i18n?.language);
}
