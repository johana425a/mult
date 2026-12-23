import { useEffect } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { ChatMessageList } from "@/features/chat/messages";
import { initI18n } from "@/i18n/init";

initI18n("zh");

// The real adapter, transport and list over a scripted socket and transcript:
// an answer is only replaced once the new one is complete.
class TestSocket extends EventTarget {
  static instances: TestSocket[] = [];
  readyState = 0;
  sent: Record<string, unknown>[] = [];

  constructor() {
    super();
    TestSocket.instances.push(this);
  }

  open() {
    this.readyState = 1;
    this.dispatchEvent(new Event("open"));
  }

  send(data: string) {
    this.sent.push(JSON.parse(data));
  }

  close() {
    this.readyState = 3;
    this.dispatchEvent(new Event("close"));
  }

  frame(turnId: string, seq: number, type: string, content = "", metadata = {}) {
    this.dispatchEvent(new MessageEvent("message", {
      data: JSON.stringify({
        protocol_version: "2.0", type, turn_id: turnId, session_id: "session-kept",
        seq, timestamp: Date.now() / 1000, metadata, content,
      }),
    }));
  }
}

const row = (id: number, role: string, content: string, parent: number | null, extra = {}) => ({
  id, session_id: "session-kept", role, content, events: [], attachments: [],
  created_at: id, parent_message_id: parent, ...extra,
});
const QUESTION = row(1, "user", "问题", null);
const keptAnswer = (status: string, code = "") => row(2, "assistant", "第一版回答", 1, {
  metadata: { unfinished_replacement: { turn_id: "turn-2", status, failure_code: code } },
});

/** What the server answers for this conversation, and what it was told. */
let transcript: Record<string, unknown> | null = null;
let savedBranches: unknown[] = [];

function Harness() {
  const chat = useChatStateAdapter();
  useEffect(() => {
    chat.newSession();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <>
      <button onClick={() => chat.sendMessage("问题")}>send</button>
      <button onClick={() => chat.cancelStreamingTurn()}>stop</button>
      <span data-testid="streaming">{String(chat.state.isStreaming)}</span>
      <span data-testid="failed">{String(chat.state.lastTurnFailed)}</span>
      <ChatMessageList
        messages={chat.state.messages}
        isStreaming={chat.state.isStreaming}
        sessionId={chat.state.sessionId}
        selectedBranches={chat.state.selectedBranches}
        onSwitchBranch={chat.switchBranch}
        onCopyAssistantMessage={async () => undefined}
        onRegenerateMessage={() => chat.regenerateLastMessage()}
        canResendLastTurn={chat.state.lastTurnFailed}
      />
    </>
  );
}

beforeEach(() => {
  transcript = null;
  savedBranches = [];
  vi.stubGlobal("WebSocket", TestSocket);
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input);
    if (init?.body && url.includes("branch")) savedBranches.push(JSON.parse(String(init.body)));
    const body = /\/api\/sessions\/session-kept(\?|$)/.test(url) && transcript ? transcript : {};
    return new Response(JSON.stringify(body), { status: 200 });
  }));
});

afterEach(() => {
  vi.unstubAllGlobals();
  TestSocket.instances = [];
});

async function goodAnswer() {
  const user = userEvent.setup();
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await user.click(screen.getByRole("button", { name: "send" }));
  const socket = TestSocket.instances.at(-1)!;
  act(() => socket.open());
  await waitFor(() => expect(socket.sent.some((m) => m.type === "start_turn")).toBe(true));
  act(() => {
    socket.frame("turn-1", 1, "session");
    socket.frame("turn-1", 2, "content", "第一版回答");
    socket.frame("turn-1", 3, "done", "", {
      status: "completed", user_message_id: 1, assistant_message_id: 2,
    });
  });
  await waitFor(() => expect(screen.getByTestId("streaming")).toHaveTextContent("false"));
  return user;
}

async function regenerateGoodAnswer() {
  const user = await goodAnswer();
  await user.click(screen.getByRole("button", { name: "重新生成" }));
  const next = TestSocket.instances.at(-1)!;
  if (next.readyState === 0) act(() => next.open());
  await waitFor(() => expect(next.sent.at(-1)).toMatchObject({
    type: "regenerate", overrides: { target_assistant_id: 2 },
  }));
  expect(screen.queryByText("第一版回答")).toBeNull();
  act(() => next.frame("turn-2", 1, "session"));
  return { user, socket: next };
}

it("shows the good answer again when regenerating it failed", async () => {
  const { socket } = await regenerateGoodAnswer();
  transcript = {
    session_id: "session-kept", status: "failed", active_turns: [],
    messages: [QUESTION, keptAnswer("failed", "auth")],
    preferences: { selected_branches: { "1": 2 } },
  };
  const failure = { status: "failed", error_code: "auth", retryable: true };
  act(() => {
    socket.frame("turn-2", 2, "error", "模型账号没有通过验证。", { turn_terminal: true, ...failure });
    socket.frame("turn-2", 3, "done", "", { ...failure, user_message_id: 1, kept_answer_id: 2 });
  });
  await waitFor(() => expect(screen.getByText("第一版回答")).toBeInTheDocument());
  const line = () => document.querySelector("[data-kept-answer]");
  expect(line()).toHaveTextContent("重新生成没有完成，原来的回答还在。模型账号或 API 密钥没有通过验证");
  // Neither the failed attempt nor an offer to resend a good answer remains.
  expect(document.querySelector("[data-turn-failure]")).toBeNull();
  expect(screen.getByTestId("failed")).toHaveTextContent("false");
  // The same after the transcript was read again.
  await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(
    ([url]) => /\/api\/sessions\/session-kept(\?|$)/.test(String(url)))).toBe(true));
  await act(async () => { await new Promise((done) => setTimeout(done, 50)); });
  expect(screen.getByText("第一版回答")).toBeInTheDocument();
  expect(line()).toHaveTextContent("原来的回答还在");
  expect(screen.getByTestId("failed")).toHaveTextContent("false");
  expect(screen.getByRole("button", { name: "重新生成" })).toBeEnabled();
});

it("keeps both versions when regenerating was stopped halfway", async () => {
  const { user, socket } = await regenerateGoodAnswer();
  act(() => socket.frame("turn-2", 2, "content", "第二版写到一半"));
  await waitFor(() => expect(screen.getByText("第二版写到一半")).toBeInTheDocument());
  await user.click(screen.getByRole("button", { name: "stop" }));
  transcript = {
    session_id: "session-kept", status: "cancelled", active_turns: [],
    messages: [QUESTION, keptAnswer("cancelled"), row(3, "assistant", "第二版写到一半", 1)],
    preferences: { selected_branches: { "1": 2 } },
  };
  act(() => {
    socket.frame("turn-2", 3, "error", "Turn cancelled", { turn_terminal: true, status: "cancelled" });
    socket.frame("turn-2", 4, "done", "", {
      status: "cancelled", user_message_id: 1, assistant_message_id: 3, kept_answer_id: 2,
    });
  });
  await waitFor(() => expect(screen.getByText("第一版回答")).toBeInTheDocument());
  await waitFor(() => expect(document.querySelector("[data-kept-answer='cancelled']"))
    .toHaveTextContent("已停止重新生成，原来的回答还在。没写完的那一版也留着，可以用箭头切换查看。"));
  expect(screen.queryByText("第二版写到一半")).toBeNull();
  // The arrows reach the unfinished version, and lead back.
  await user.click(screen.getByRole("button", { name: "下一个分支" }));
  expect(screen.getByText("第二版写到一半")).toBeInTheDocument();
  expect(savedBranches.at(-1)).toEqual({ selected_branches: { "1": 3 } });
  await user.click(screen.getByRole("button", { name: "上一个分支" }));
  expect(screen.getByText("第一版回答")).toBeInTheDocument();
});

it("replaces the answer once the new one is complete", async () => {
  const { socket } = await regenerateGoodAnswer();
  act(() => {
    socket.frame("turn-2", 2, "content", "第二版回答");
    socket.frame("turn-2", 3, "done", "", {
      status: "completed", user_message_id: 1, assistant_message_id: 3,
    });
  });
  await waitFor(() => expect(screen.getByTestId("streaming")).toHaveTextContent("false"));
  expect(screen.getByText("第二版回答")).toBeInTheDocument();
  expect(screen.queryByText("第一版回答")).toBeNull();
  expect(document.querySelector("[data-kept-answer]")).toBeNull();
});

it("gives the answer back at once when stopped before anything was sent", async () => {
  const user = await goodAnswer();
  await user.click(screen.getByRole("button", { name: "重新生成" }));
  expect(TestSocket.instances.at(-1)!.readyState).toBe(0);
  expect(screen.queryByText("第一版回答")).toBeNull();
  await user.click(screen.getByRole("button", { name: "stop" }));
  expect(screen.getByText("第一版回答")).toBeInTheDocument();
  expect(screen.getByTestId("streaming")).toHaveTextContent("false");
});

it("puts a correction below the finished answer", async () => {
  await goodAnswer();
  const socket = TestSocket.instances.at(-1)!;
  const NOTE = "\n\n> **更正**：应为第二版。";
  act(() => {
    socket.frame("turn-1", 4, "content", "走错的文字");
    socket.frame("turn-1", 5, "content", NOTE, {
      call_id: "second-reading-turn-1", call_kind: "llm_final_response", trace_role: "response",
      trace_kind: "llm_output", added_to_message: 2,
    });
  });
  await waitFor(() => expect(document.querySelector("blockquote")).toHaveTextContent("更正：应为第二版。"));
  expect(screen.getByText("第一版回答")).toBeInTheDocument();
  expect(screen.queryByText("走错的文字")).toBeNull();
  // The answer was finished before, and stays so.
  expect(screen.getByTestId("streaming")).toHaveTextContent("false");
  expect(screen.getByRole("button", { name: "重新生成" })).toBeEnabled();
});
