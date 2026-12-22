import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { ChatMessageList } from "@/features/chat/messages";
import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import { regenerateTarget } from "@/features/chat/model/chat-controls";
import { initI18n } from "@/i18n/init";
import { getTurnDurationSeconds } from "@/lib/trace-timing";

initI18n("zh");

const event = (turn: string, type: string, timestamp: number, metadata = {}) => ({
  type, timestamp, turn_id: turn, seq: timestamp, content: "", metadata,
});

/** A question, its confirmed outline, and the report written in a second turn. */
function research(result: Record<string, unknown> | null) {
  const outline = {
    outline_preview: true, topic: "细胞膜", research_config: {},
    sub_topics: [{ title: "膜运输", overview: "" }],
  };
  return [
    { id: 1, role: "user", content: "研究细胞膜", capability: "deep_research" },
    {
      id: 2, role: "assistant", content: "", capability: "deep_research", parentMessageId: 1,
      events: [event("t1", "result", 100, outline), event("t1", "done", 101, { status: "completed" })],
    },
    {
      id: 3, role: "assistant", content: "# 报告", capability: "deep_research", parentMessageId: 2,
      events: [
        event("t2", "stage_start", 900, { research_stage_card: "decompose" }),
        ...(result ? [event("t2", "result", 930, { response: "# 报告", metadata: result })] : []),
        event("t2", "done", 931, { status: "completed" }),
      ],
    },
  ] as unknown as MessageItem[];
}

function show(messages: MessageItem[], onRegenerate = vi.fn()) {
  render(
    <ChatMessageList
      messages={messages}
      isStreaming={false}
      sessionId="session"
      onCopyAssistantMessage={async () => undefined}
      onRegenerateMessage={onRegenerate}
    />,
  );
  return onRegenerate;
}

it("offers to complete a report with parts that could not be written", () => {
  const regenerate = show(research({ mode: "agentic_research", partial: true }));
  fireEvent.click(screen.getByRole("button", { name: "重新生成" }));
  expect(regenerate).toHaveBeenCalledOnce();
});

it("does not offer to write a complete report again", () => {
  show(research({ mode: "agentic_research" }));
  expect(screen.queryByRole("button", { name: "重新生成" })).toBeNull();
});

it("names the outline as the message that a report follows", () => {
  const messages = research(null);
  const target = regenerateTarget(messages, messages);
  expect(target?.targetAssistantId).toBe(3);
  expect(target?.replyTo).toBe(2);
  expect(target?.question.id).toBe(1);
});

it("names the question for an ordinary answer and for one without an answer", () => {
  const answered = [
    { id: 1, role: "user", content: "问" },
    { id: 2, role: "assistant", content: "答", parentMessageId: 1 },
  ] as unknown as MessageItem[];
  const open = answered.slice(0, 1);
  expect(regenerateTarget(answered, answered)?.replyTo).toBe(1);
  expect(regenerateTarget(open, open)?.replyTo).toBe(1);
});

it("does not count the time in which the outline was read as work", () => {
  const events = research(null).flatMap((message) => message.events ?? []);
  expect(getTurnDurationSeconds(events, 0, false, { started_at: 90, ended_at: 101 })).toBe(11 + 31);
  // While the report is written, only that turn goes on.
  expect(getTurnDurationSeconds(events, 950, true, { started_at: 90, ended_at: 101 })).toBe(11 + 50);
});
