import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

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
