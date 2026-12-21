/**
 * App-side shortcuts to the learner-failure owner (lib/learner-failure.ts)
 * that read the interface language from the shared i18next instance, for
 * components and helpers that have no `i18n` of their own in scope.
 * The copy itself lives only in lib/learner-failure.ts.
 */
import i18n from "i18next";
import {
  learnerActionErrorText,
  learnerActionNotice,
  type LearnerActionKind,
} from "@/lib/learner-failure";

/** The calm line for a caught error of a learner action. Never raw. */
export function calmActionError(error: unknown, kind: LearnerActionKind = "action"): string {
  return learnerActionErrorText(error, kind, i18n?.language);
}

/** The calm line for a learner action that did not finish. */
export function calmActionNotice(kind: LearnerActionKind = "action"): string {
  return learnerActionNotice(kind, i18n?.language);
}
