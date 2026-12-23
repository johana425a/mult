"use client";

import { calmActionError } from "@/lib/learner-copy";
import type { LearnerActionKind } from "@/lib/learner-failure";
import { notify } from "@/lib/notifications";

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
    notify(calmActionError(error, kind), { tone: "error" });
    return false;
  }
}
