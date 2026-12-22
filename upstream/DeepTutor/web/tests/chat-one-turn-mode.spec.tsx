import { useEffect } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { QuizFollowupProvider } from "@/context/QuizFollowupContext";
import { ChatStateAdapterProvider, useChatStateAdapter } from "@/features/chat/ChatStateAdapter";
import { ChatMessageList } from "@/features/chat/messages";
import { initI18n } from "@/i18n/init";
import { PAGE_QUIZ_CAPABILITY, PAGE_QUIZ_CONFIG } from "@/lib/reading-passage-prompts";

initI18n("zh");

class TestSocket extends EventTarget {
  static last: TestSocket;
  readyState = 0;
  sent: Record<string, unknown>[] = [];

  constructor() {
    super();
    TestSocket.last = this;
  }

  open() {
    this.readyState = 1;
    this.dispatchEvent(new Event("open"));
  }

  send(data: string) {
    this.sent.push(JSON.parse(data));
  }

  close() {}

  frame(seq: number, type: string, metadata = {}) {
    this.dispatchEvent(new MessageEvent("message", {
      data: JSON.stringify({
        protocol_version: "2.0", type, turn_id: "t", session_id: "s", seq,
        timestamp: Date.now() / 1000, metadata, content: "",
      }),
    }));
  }
}

/** The reading page: its composer stays in chat while one button runs a quiz. */
function ReadingChat() {
  const chat = useChatStateAdapter();
  useEffect(() => {
    chat.newSession();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <>
      <button
        onClick={() => chat.sendMessage(
          "就这一页测一测", undefined, { ...PAGE_QUIZ_CONFIG }, undefined, undefined,
          { capability: PAGE_QUIZ_CAPABILITY },
        )}
      >
        测一测
      </button>
      <ChatMessageList
        messages={chat.state.messages}
        isStreaming={chat.state.isStreaming}
        sessionId="s"
        onCopyAssistantMessage={async () => undefined}
        onRegenerateMessage={async () => undefined}
      />
    </>
  );
}

afterEach(() => vi.unstubAllGlobals());

it("shows the questions of a quiz that ran beside the composer's own mode", async () => {
  vi.stubGlobal("WebSocket", TestSocket);
  render(<ChatStateAdapterProvider><QuizFollowupProvider><ReadingChat /></QuizFollowupProvider></ChatStateAdapterProvider>);
  await userEvent.click(screen.getByRole("button", { name: "测一测" }));
  const socket = TestSocket.last;
  act(() => socket.open());
  await waitFor(() => expect(socket.sent.some((frame) => frame.type === "start_turn")).toBe(true));
  act(() => {
    socket.frame(1, "session");
    socket.frame(2, "result", {
      response: "", mode: "custom",
      summary: { results: [{ qa_pair: {
        question_id: "q_1", question: "活性中心由什么组成？", question_type: "choice",
        options: { A: "结合部位和催化部位", B: "只有辅酶" }, correct_answer: "A", explanation: "",
      } }] },
    });
    socket.frame(3, "done", { status: "completed" });
  });
  expect(await screen.findByText("活性中心由什么组成？")).toBeInTheDocument();
  expect(screen.getByText("结合部位和催化部位")).toBeInTheDocument();
});
