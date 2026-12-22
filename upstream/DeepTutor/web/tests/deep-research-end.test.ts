import assert from "node:assert/strict";
import test from "node:test";

import type { StreamEvent } from "../features/chat/model/protocol";
import {
  researchFollowupStatus,
  shouldReturnToChatAfterResearch,
} from "../lib/deep-research-report";

const REPORT = "# 报告\n\n## 1. 引言\n\n一。\n\n## 2. 正文\n\n二。\n\n## 3. 结论\n\n三。";

function event(type: string, metadata: Record<string, unknown> = {}, stage = ""): StreamEvent {
  return { type, stage, metadata, content: "", source: "deep_research", turn_id: "t1", seq: 1, timestamp: 1 } as unknown as StreamEvent;
}
const working = event("tool_call", {}, "researching");

test("a report that arrived counts as finished without a stored done event", () => {
  const live = [working, event("result", { response: REPORT })];
  assert.equal(researchFollowupStatus(live), "done");
  assert.equal(shouldReturnToChatAfterResearch(live), true);
  assert.equal(researchFollowupStatus([...live, event("done", { status: "completed" })]), "done");
});

test("research that still runs is neither finished nor failed", () => {
  assert.equal(researchFollowupStatus([working]), "researching");
  assert.equal(shouldReturnToChatAfterResearch([working]), false);
  const retried = [working, event("error", { turn_terminal: false })];
  assert.equal(researchFollowupStatus(retried), "researching");
});

test("a stopped or failed research can be retried from the live page", () => {
  for (const status of ["cancelled", "failed", undefined]) {
    const ended = [working, event("error", { turn_terminal: true, ...(status ? { status } : {}) })];
    assert.equal(researchFollowupStatus(ended), "failed");
    assert.equal(shouldReturnToChatAfterResearch(ended), true);
  }
});

test("the outline alone does not leave research mode", () => {
  const outline = [event("result", { outline_preview: true }), event("done", { status: "completed" })];
  assert.equal(shouldReturnToChatAfterResearch(outline), false);
});
