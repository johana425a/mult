import assert from "node:assert/strict";
import test from "node:test";

import type { StreamEvent } from "../features/chat/model/protocol";
import { confirmedOutline, researchCards } from "../lib/deep-research-report";

const REPORT = "# 报告\n\n## 1. 引言\n\n一。\n\n## 2. 正文\n\n二。\n\n## 3. 结论\n\n三。";

const event = (turn: string, type: string, metadata: Record<string, unknown> = {}, stage = "") =>
  ({ type, stage, metadata, content: "", source: "", turn_id: turn, seq: 1, timestamp: 1 }) as unknown as StreamEvent;
const question = (content = "问") => ({ role: "user", content });
const answer = (content = "答") => ({ role: "assistant", capability: "chat", content });
const outline = (turn: string) => ({
  role: "assistant", capability: "deep_research", content: "",
  events: [event(turn, "result", { outline_preview: true, sub_topics: [] }), event(turn, "done", { status: "completed" })],
});
/** What a conversation keeps of a report that was written without any search. */
const report = (turn: string, status: string | null, from?: string) => ({
  role: "assistant", capability: "deep_research", content: status === "completed" ? REPORT : "",
  events: [
    ...(from ? [event(turn, "progress", { confirmed_outline: { turn_id: from, sub_topics: [{ title: turn, overview: "" }] } }, "researching")] : []),
    ...(status === "completed" ? [event(turn, "result", { response: REPORT })] : []),
    ...(status ? [event(turn, "done", { status })] : []),
  ],
});

function rows(messages: Parameters<typeof researchCards>[0], isStreaming = false) {
  const { cards, absorbed } = researchCards(messages, isStreaming);
  return messages.flatMap((message, index) => {
    const card = cards.get(index);
    if (absorbed.has(index)) return [];
    if (!card) return [message.role];
    const shown = card.report ? messages.indexOf(card.report) : null;
    return [`${card.status} ${card.outlineAt}${shown === null ? "" : ` ${card.reportBelow ? "below" : "with"} ${shown}`}`];
  });
}

test("an outline that waits for the learner can be changed", () => {
  assert.deepEqual(rows([question(), outline("a")]), ["user", "editing 1"]);
});

test("a report that needed no search still stands with its outline after a reload", () => {
  assert.deepEqual(rows([question(), outline("a"), report("b", "completed", "a")]), ["user", "done 1 with 2"]);
  // Reports from before outlines were named, too.
  assert.deepEqual(rows([question(), outline("a"), report("b", "completed")]), ["user", "done 1 with 2"]);
  assert.deepEqual(rows([question(), outline("a"), report("b", "failed")]), ["user", "failed 1 with 2"]);
});

test("another attempt takes the place of the one that failed", () => {
  const failed = [question(), outline("a"), report("b", "failed", "a")];
  assert.deepEqual(rows([...failed, report("c", null)], true), ["user", "researching 1 with 3"]);
  assert.deepEqual(rows([...failed, report("c", "completed", "a")]), ["user", "done 1 with 3"]);
  assert.deepEqual(rows([...failed, report("c", "cancelled", "a")]), ["user", "failed 1 with 3"]);
});

test("a report that broke off without a word about its end does not run for good", () => {
  assert.deepEqual(rows([question(), outline("a"), report("b", null, "a")]), ["user", "failed 1 with 2"]);
});

test("a report that was started after another question stands where it was written", () => {
  const before = [question(), outline("a"), question(), answer()];
  assert.deepEqual(rows([...before, report("b", null, "a")], true),
    ["user", "researching 1 below 4", "user", "assistant", "researching 1 with 4"]);
  assert.deepEqual(rows([...before, report("b", "failed", "a")]),
    ["user", "editing 1 below 4", "user", "assistant", "failed 1 with 4"]);
  assert.deepEqual(rows([...before, report("b", "failed", "a"), report("c", "completed", "a")]),
    ["user", "done 1 below 5", "user", "assistant", "done 1 with 5"]);
});

test("a report belongs to the outline it was written from, not to the newest", () => {
  const two = [question(), outline("a"), question("换一个大纲"), outline("b")];
  assert.deepEqual(rows([...two, report("c", "completed", "a")]),
    ["user", "done 1 below 4", "user", "editing 3", "done 1 with 4"]);
  assert.deepEqual(rows([...two, report("c", "completed", "b")]), ["user", "editing 1", "user", "done 3 with 4"]);
});

test("an answer in research mode without an outline is an ordinary answer", () => {
  const declined = { ...answer("没能读出来"), capability: "deep_research", events: [event("a", "done", { status: "completed" })] };
  assert.deepEqual(rows([question(), declined]), ["user", "assistant"]);
  assert.deepEqual(rows([question(), outline("a"), question(), declined]), ["user", "editing 1", "user", "assistant"]);
  // Its outline is on a branch that is not shown.
  assert.deepEqual(rows([question(), report("c", "completed", "z")]), ["user", "assistant"]);
});

test("the newest attempt says how the learner had changed the outline", () => {
  const events = [...report("b", "failed", "a").events, ...report("c", "completed", "a").events];
  assert.deepEqual(confirmedOutline(events)?.items, [{ title: "c", overview: "" }]);
  assert.equal(confirmedOutline(outline("a").events), null);
});
