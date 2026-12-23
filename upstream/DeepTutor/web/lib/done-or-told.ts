"use client";

import { calmActionError } from "@/lib/learner-copy";
import type { LearnerActionKind } from "@/lib/learner-failure";
import { notify } from "@/lib/notifications";

/**
 * Says in a notice why an action failed. The line is already written for the
 * learner, so it goes out as information: an error notice is searched for codes,
 * and a file name such as chapter_1.pdf would count as one and hide the reason.
 */
export function tellFailure(error: unknown, kind: LearnerActionKind = "action"): void {
  notify(calmActionError(error, kind));
}

/**
 * Does what a button asks for. If that fails the learner reads why, so a press
 * never ends without a word. Resolves to whether it was done.
 */
export async function doneOrTold(
  work: () => unknown,
  kind: LearnerActionKind = "action",
): Promise<boolean> {
  try {
    await work();
    return true;
  } catch (error) {
    tellFailure(error, kind);
    return false;
  }
}
