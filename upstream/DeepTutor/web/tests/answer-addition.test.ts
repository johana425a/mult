import test from "node:test";
import assert from "node:assert/strict";
import type { StreamEvent } from "../features/chat/model/protocol";
import { addedToMessage, addToAnswer } from "../lib/answer-addition";

const event = (type: string, content = "", metadata = {}): StreamEvent => ({
  type, content, metadata, source: "chat", stage: "responding",
  turn_id: "t1", session_id: "s1", seq: 9, timestamp: 1,
} as StreamEvent);
const NOTE = "\n\n> **更正**：应为 3。";
const correction = event("content", NOTE, { call_kind: "llm_final_response", added_to_message: 2 });
const written = event("content", "结果是 2。", { call_kind: "llm_final_response" });
const step = event("tool_result", "42");
interface Message { id: number; role: string; content: string; rawContent?: string; events?: StreamEvent[] }
const answer = (over: Partial<Message> = {}): Message => ({ id: 2, role: "assistant", content: "结果是 2。", ...over });
const question: Message = { id: 1, role: "user", content: "结果是多少？" };

test("only a text event that names a saved answer adds to one", () => {
  assert.equal(addedToMessage(correction), 2);
  assert.equal(addedToMessage(event("content", NOTE, { added_to_message: "a1b2" })), "a1b2");
  assert.equal(addedToMessage(written), null);
  assert.equal(addedToMessage(event("done", "", { added_to_message: 2 })), null);
});

test("the text goes below the named answer, once", () => {
  const later = { id: 4, role: "assistant", content: "另一个回答" };
  const before = [question, answer({ rawContent: "raw" }), later];
  const after = addToAnswer(before, correction);
  assert.deepEqual(after, [question, answer({ content: "结果是 2。" + NOTE, rawContent: "raw" + NOTE }), later]);
  // The transcript may have been read again meanwhile, with the correction in it.
  assert.equal(addToAnswer(after, correction), after);
});

test("an answer that is drawn from its events gets the event, any other only the text", () => {
  const live = addToAnswer([answer({ events: [step, written] })], correction)[0]!;
  assert.deepEqual(live.events, [step, written, correction]);
  // A shortened trace holds no text: this event alone would be the whole answer.
  const reopened = addToAnswer([answer({ events: [step] })], correction)[0]!;
  assert.deepEqual(reopened, answer({ events: [step], content: "结果是 2。" + NOTE }));
});

test("an answer that is not here stays away", () => {
  const messages = [question, answer({ id: 7 })];
  assert.equal(addToAnswer(messages, correction), messages);
  assert.equal(addToAnswer(messages, written), messages);
  const asked = [{ ...question, id: 2 }];
  assert.equal(addToAnswer(asked, correction), asked);
});
