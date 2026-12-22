import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { ChatMessageList } from "@/features/chat/messages";
import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";

initI18n("zh");

function failedTurn(code: string, answer = "") {
  const metadata = { turn_terminal: true, status: "failed", error_code: code, retryable: false };
  const messages = [
    { id: 1, role: "user", content: "图里是什么？" },
    {
      id: 2, role: "assistant", content: answer, parentMessageId: 1,
      events: [{ type: "error", content: "server text", metadata, turn_id: "turn-1", seq: 1 }],
    },
  ] as unknown as MessageItem[];
  render(
    <ChatMessageList
      messages={messages}
      isStreaming={false}
      sessionId="session"
      onCopyAssistantMessage={async () => undefined}
      onRegenerateMessage={async () => undefined}
      onContinueFailedTask={() => undefined}
    />,
  );
  return document.querySelector("[data-turn-failure]");
}

it("says that the model cannot see the picture, without an offer to go on", () => {
  const line = failedTurn("image_input_unsupported");
  expect(line).toHaveTextContent("当前模型只能读文字，看不了图片。换一个支持图片的模型，或者去掉图片再问就好");
  expect(line).not.toHaveTextContent("继续");
  // No model was asked, so there is none to record.
  expect(screen.queryByText("未记录模型")).toBeNull();
});

it("still says when the model of an answer is unknown", () => {
  failedTurn("worker_lost", "写到一半的回答");
  expect(screen.getByText("未记录模型")).toBeInTheDocument();
});

it.each([
  ["an answer cut off halfway", "写到一半的回答", "chat"],
  ["an answer without any text", "", "chat"],
  ["another mode, which only has Resend", "写到一半的回答", "deep_research"],
])("offers one way to ask again after a lost turn: %s", (_name, answer, capability) => {
  const metadata = { turn_terminal: true, status: "failed", error_code: "worker_lost", retryable: true };
  const regenerate = vi.fn();
  const resend = vi.fn();
  render(
    <ChatMessageList
      messages={[
        { id: 1, role: "user", content: "问", capability, requestSnapshot: { content: "问", capability } },
        {
          id: 2, role: "assistant", content: answer, parentMessageId: 1,
          events: [{ type: "error", content: "", metadata, turn_id: "t", seq: 1 }],
        },
      ] as unknown as MessageItem[]}
      isStreaming={false}
      sessionId="session"
      onCopyAssistantMessage={async () => undefined}
      onRegenerateMessage={regenerate}
      canResendLastTurn
      onResendLastTurn={resend}
    />,
  );
  // Two round arrows side by side look like the same button twice.
  const row = document.querySelectorAll('[aria-label="重新生成"], [aria-label="重新发送"]');
  expect(row).toHaveLength(answer ? 1 : 0);
  const line = document.querySelector("[data-turn-failure]") as HTMLElement;
  fireEvent.click(within(line).getByRole("button"));
  expect(regenerate).toHaveBeenCalledTimes(capability === "chat" ? 1 : 0);
  expect(resend).toHaveBeenCalledTimes(capability === "chat" ? 0 : 1);
});

it("offers to ask a question again that was stopped before its answer, also after a reload", () => {
  const events = [{ type: "error", content: "", metadata: { turn_terminal: true, status: "cancelled" }, turn_id: "t", seq: 1 }];
  const answered = [
    { id: 1, role: "user", content: "第一问" }, { id: 2, role: "assistant", content: "答", parentMessageId: 1 },
  ];
  const stopped = { turn_id: "t", status: "cancelled", error: "Turn cancelled", failure_code: "", retryable: false, finished_at: 1 };
  for (const tail of [
    [{ id: 3, role: "user", content: "第二问", parentMessageId: 2 }, { id: 4, role: "assistant", content: "", parentMessageId: 3, events }],
    [{ id: 3, role: "user", content: "第二问", parentMessageId: 2, orphanedFailedTurn: stopped }],
  ]) {
    const regenerate = vi.fn();
    const view = render(
      <ChatMessageList
        messages={[...answered, ...tail] as unknown as MessageItem[]}
        isStreaming={false}
        sessionId="session"
        onCopyAssistantMessage={async () => undefined}
        onRegenerateMessage={regenerate}
      />,
    );
    const line = screen.getByText("已停止。").closest("[role=status]") as HTMLElement;
    expect(document.querySelector("[data-turn-failure]")).toBeNull();
    fireEvent.click(within(line).getByText("重新生成"));
    expect(regenerate).toHaveBeenCalledOnce();
    view.unmount();
  }
});

const question = {
  type: "tool_result", content: "", turn_id: "t", seq: 1, timestamp: 1,
  metadata: { tool_call_id: "c", tool_metadata: { ask_user: { questions: [{ id: "q", prompt: "从哪里开始？", options: [{ label: "膜运输" }] }] } } },
};

function askedTurn(content: string, ...after: object[]) {
  return render(
    <ChatMessageList
      messages={[
        { id: 1, role: "user", content: "帮我复习" },
        { id: 2, role: "assistant", content, parentMessageId: 1, events: [question, ...after] },
      ] as unknown as MessageItem[]}
      isStreaming={false}
      sessionId="session"
      onCopyAssistantMessage={async () => undefined}
      onRegenerateMessage={async () => undefined}
      onEditMessage={async () => undefined}
      onDeleteTurn={async () => undefined}
    />,
  );
}

it("says after a reload that a turn waits for the answer, and offers nothing that would end it", () => {
  askedTurn("先问一句。");
  expect(screen.getByText("等你回答")).toBeInTheDocument();
  expect(screen.queryByText("已完成")).toBeNull();
  expect(screen.getByRole("button", { name: "提交" })).toBeInTheDocument();
  expect(screen.queryByText("重新生成")).toBeNull();
  expect(screen.queryByText("编辑")).toBeNull();
});

it.each(["先问一句。", ""])("shows the open question of a stopped turn as history (text: %s)", (text) => {
  const metadata = { turn_terminal: true, status: "cancelled" };
  askedTurn(text, { type: "error", content: "", metadata, turn_id: "t", seq: 2, timestamp: 2 });
  expect(screen.getByText("从哪里开始？")).toBeInTheDocument();
  expect(screen.queryByText("等你回答")).toBeNull();
  expect(screen.queryByRole("button", { name: "提交" })).toBeNull();
  expect(screen.getByText("重新生成")).toBeInTheDocument();
  expect(screen.getByText("编辑")).toBeInTheDocument();
});

it("says when the record of an old answer could not be read, and reads it again on request", async () => {
  const load = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue(undefined);
  render(
    <ChatMessageList
      messages={[
        { id: 1, role: "user", content: "问" },
        { id: 2, role: "assistant", content: "答", parentMessageId: 1, events: [], trace: { turn_id: "t", total: 9, truncated: true } },
      ] as unknown as MessageItem[]}
      isStreaming={false}
      sessionId="session"
      onCopyAssistantMessage={async () => undefined}
      onRegenerateMessage={async () => undefined}
      onLoadMessageTrace={load}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: /已完成/ }));
  expect(await screen.findByText("完整推理轨迹没能载入。")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  expect(load).toHaveBeenCalledTimes(2);
  expect(screen.queryByText("完整推理轨迹没能载入。")).toBeNull();
});
