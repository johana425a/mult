import type { StreamEvent } from "@/features/chat/model/protocol";
import { getTraceMeta } from "./selectors";

/**
 * How the Host tells the model that the learner did not approve a step
 * (`askHostCard` in integration/harness/workspaces.mjs). The step did not run,
 * so nothing went wrong in it. A test compares these sentences with the Host's.
 */
export const NOT_APPROVED = [
  "Terminal command was not approved.",
  "The user did not approve this action.",
];

export function wasNotApproved(events: StreamEvent[]): boolean {
  return events.some(
    (event) =>
      event.type === "tool_result" &&
      getTraceMeta(event).call_state === "error" &&
      NOT_APPROVED.some((sentence) => event.content.includes(sentence)),
  );
}
