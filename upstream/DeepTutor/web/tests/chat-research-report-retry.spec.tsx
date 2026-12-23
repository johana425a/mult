import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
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

function show(messages: MessageItem[], onRegenerate = vi.fn(), onConfirmOutline = vi.fn()) {
  render(
    <ChatMessageList
      messages={messages}
      isStreaming={false}
      sessionId="session"
      onCopyAssistantMessage={async () => undefined}
      onRegenerateMessage={onRegenerate}
      onConfirmOutline={onConfirmOutline}
    />,
  );
  return onRegenerate;
}

/** A report of the turn as it is stored; without a search only its outline names it. */
function attempt(id: number, turn: string, title: string, status: "completed" | "failed") {
  const at = id * 1000;
  const report = `# ${title}的报告\n\n## 1. 引言\n\n一。\n\n## 2. 正文\n\n二。\n\n## 3. 结论\n\n三。`;
  return {
    id, role: "assistant", content: status === "completed" ? report : "", capability: "deep_research",
    parentMessageId: id - 1, trace: { turn_id: turn, total: 30, truncated: true, started_at: at, ended_at: at + 7 },
    events: [
      event(turn, "progress", at, { confirmed_outline: { turn_id: "t1", sub_topics: [{ title, overview: "" }] } }),
      status === "completed"
        ? event(turn, "result", at + 6, { response: report, metadata: { mode: "agentic_research" } })
        : event(turn, "error", at + 6, { turn_terminal: true, status: "failed", retryable: true }),
      event(turn, "done", at + 7, { status }),
    ],
  } as unknown as MessageItem;
}
const rows = () => [...document.querySelectorAll("[data-chat-message-id]")]
  .map((row) => Number(row.getAttribute("data-chat-message-id")));

it("offers to complete a report with parts that could not be written", () => {
  const regenerate = show(research({ mode: "agentic_research", partial: true }));
  fireEvent.click(screen.getByRole("button", { name: "重新生成" }));
  expect(regenerate).toHaveBeenCalledOnce();
});

it("does not offer to write a complete report again", () => {
  show(research({ mode: "agentic_research" }));
  expect(screen.queryByRole("button", { name: "重新生成" })).toBeNull();
});

it("draws a new attempt in the place of the one that failed", async () => {
  const [question, plan] = research(null);
  const failed = attempt(3, "t2", "膜蛋白", "failed");
  show([question, plan, failed]);
  expect(await screen.findByDisplayValue("膜蛋白")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "重试研究" })).toBeEnabled();
  cleanup();
  show([question, plan, failed, attempt(4, "t3", "膜蛋白", "completed")]);
  expect(await screen.findByText("研究已完成")).toBeInTheDocument();
  expect(rows()).toEqual([1, 2]);
  expect(screen.getByRole("heading", { name: "膜蛋白的报告" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /重试|再试一次|重新生成/ })).toBeNull();
});

it("draws a report that was started later where it was written, with its own request", async () => {
  const [question, plan] = research(null);
  const between = [
    { id: 3, role: "user", content: "什么是别构？", parentMessageId: 2, requestSnapshot: { content: "什么是别构？" } },
    { id: 4, role: "assistant", content: "别构是……", parentMessageId: 3 },
  ] as unknown as MessageItem[];
  const request = { content: "研究细胞膜", capability: "deep_research" } as MessageItem["requestSnapshot"];
  const onConfirmOutline = vi.fn(async () => true);
  show([{ ...question, requestSnapshot: request }, { ...plan, content: "细胞膜" }, ...between,
    attempt(5, "t2", "膜蛋白", "failed")], vi.fn(), onConfirmOutline);
  expect(rows()).toEqual([1, 2, 3, 4, 5]);
  await act(async () => { fireEvent.click(await screen.findByRole("button", { name: "重试研究" })); });
  expect(onConfirmOutline).toHaveBeenCalledWith([{ title: "膜蛋白", overview: "" }], "细胞膜", {}, request);
  cleanup();
  // It took as long as its own turn, not since the outline was proposed.
  show([question, { ...plan, content: "细胞膜" }, ...between, attempt(5, "t2", "膜蛋白", "completed")]);
  expect(screen.queryByText("细胞膜")).toBeNull();
  const row = document.querySelector('[data-chat-message-id="5"]') as HTMLElement;
  expect(within(row).getByText(/7s/)).toBeInTheDocument();
  expect(await within(row).findByText("研究已完成")).toBeInTheDocument();
  expect(within(row).getByRole("heading", { name: "膜蛋白的报告" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "开始研究" })).toBeNull();
});

it("opens the record of the outline and of its report together", async () => {
  const [question, plan] = research(null);
  const planned = { ...plan, trace: { turn_id: "t1", total: 9, truncated: true, tool_calls: 1, started_at: 1, ended_at: 2 } };
  const load = vi.fn(async () => {});
  const release = vi.fn();
  render(<ChatMessageList messages={[question, planned, attempt(3, "t2", "膜蛋白", "completed")]} isStreaming={false}
    sessionId="session" onCopyAssistantMessage={async () => undefined} onRegenerateMessage={vi.fn()}
    onLoadMessageTrace={load} onReleaseMessageTrace={release} />);
  const header = screen.getByRole("button", { expanded: false, name: /已完成/ });
  await act(async () => { fireEvent.click(header); });
  expect(load.mock.calls).toEqual([[2], [3]]);
  await act(async () => { fireEvent.click(header); });
  expect(release.mock.calls).toEqual([[2], [3]]);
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
