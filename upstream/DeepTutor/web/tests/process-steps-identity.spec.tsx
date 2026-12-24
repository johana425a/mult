import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { AssistantMessage } from "@/features/chat/messages/ChatMessageList";
import { initI18n } from "@/i18n/init";
import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import type { StreamEvent } from "@/features/chat/model/protocol";

initI18n("en");

let seq = 0;
const version = (id: number, file: string, answer: string, reads = 1): MessageItem => {
  const turn = `t${id}`;
  const event = (type: string, content: string, metadata: object) => ({
    type, content, metadata, source: "chat", stage: "responding", turn_id: turn, seq: (seq += 1), timestamp: seq,
  }) as unknown as StreamEvent;
  const events = [event("content", `Reading ${file}. `, { call_id: "r1", call_kind: "agent_loop_round" })];
  for (let index = 0; index < reads; index += 1) {
    const call = { call_id: `c${index}`, tool_call_id: `c${index}`, tool: "read_file", trace_kind: "tool_call", call_kind: "tool_planning" };
    events.push(event("tool_call", "read_file", { ...call, args: { path: `${file}${index || ""}` } }));
    events.push(event("tool_result", "ok", { ...call, trace_kind: "tool_result" }));
  }
  events.push(event("content", answer, { call_id: "r2", call_kind: "llm_final_response" }));
  events.push(event("done", "", { status: "completed" }));
  return { id, role: "assistant", content: `Reading ${file}. ${answer}`, events } as unknown as MessageItem;
};
const shown = (msg: MessageItem) => <AssistantMessage msg={msg} isStreaming={false} />;

it("shows the steps of the version on screen after switching versions", () => {
  const { rerender, container } = render(shown(version(1, "alpha.md", "First.")));
  container.querySelectorAll("button[aria-expanded=false]").forEach((button) => fireEvent.click(button));
  expect(container.textContent).toContain("alpha.md");
  rerender(shown(version(2, "beta.md", "Second.")));
  expect(screen.getByText(/Second\./)).toBeTruthy();
  expect(container.textContent).toContain("beta.md");
  expect(container.textContent).not.toContain("alpha.md");
});

it("shows the whole record once it has replaced its preview", () => {
  const { rerender, container } = render(shown(version(1, "alpha.md", "Done.")));
  container.querySelectorAll("button[aria-expanded=false]").forEach((button) => fireEvent.click(button));
  rerender(shown(version(1, "alpha.md", "Done.", 3)));
  container.querySelectorAll("button[aria-expanded=false]").forEach((button) => fireEvent.click(button));
  expect(container.textContent).toContain("alpha.md2");
});

it.each([
  ["at the end of the answer", "progress", { reading_evidence: { material_id: "a".repeat(16), locator: 12 } }],
  ["in the steps after a card", "tool_result", { call_id: "z", tool_call_id: "z", tool: "read_material", trace_kind: "tool_result", call_kind: "tool_planning", tool_metadata: { material_id: "a".repeat(16), locators: [12] } }],
])("links a cited page once its proof arrives %s", (_place, type, metadata) => {
  const reply = version(1, "alpha.md", "Done.");
  const [first, call, result, answer, done] = reply.events!;
  const at = (kind: string, details: object, content = "") =>
    ({ ...first, type: kind, content, metadata: details, seq: (seq += 1) }) as unknown as StreamEvent;
  const questions = [{ id: "q0", prompt: "Which?", options: [{ label: "A" }, { label: "B" }] }];
  const before = [
    { ...first, content: "The membrane is on [p.12]. " } as StreamEvent, call, result,
    at("tool_call", { call_id: "q", tool_call_id: "q", tool: "ask_user", trace_kind: "tool_call", args: { questions } }),
    at("tool_result", { call_id: "q", tool_call_id: "q", tool: "ask_user", trace_kind: "tool_result", ask_user: { questions }, tool_metadata: { ask_user: { questions } } }),
  ];
  const shownWith = (events: StreamEvent[]) => (
    <AssistantMessage msg={{ ...reply, events }} isStreaming={false}
      researchRequestSnapshot={{ readingMaterialId: "a".repeat(16) } as never} />
  );
  const { rerender, container } = render(shownWith([...before, answer, done]));
  container.querySelectorAll("button[aria-expanded=false]").forEach((button) => fireEvent.click(button));
  expect(container.textContent).toContain("[p.12]");
  rerender(shownWith([...before, at(type, metadata), answer, done]));
  expect(container.querySelector("a[href*='locator-12']")).toBeTruthy();
});
