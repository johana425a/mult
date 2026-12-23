import { useEffect } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ChatStateAdapterProvider, useChatStateAdapter } from "@/features/chat/ChatStateAdapter";
import { ChatMessageList } from "@/features/chat/messages/ChatMessageList";
import { initI18n } from "@/i18n/init";

initI18n("en");

vi.mock("@/lib/session-api", async (original) => ({
  ...(await original<typeof import("@/lib/session-api")>()),
  getSession: async () => ({
    id: "s1", session_id: "s1", title: "Membranes", status: "running", preferences: {},
    active_turns: [{ turn_id: "t1", status: "running" }],
    messages: [{ id: 1, session_id: "s1", role: "user", content: "Teach me", events: [], created_at: 1 }],
  }),
}));

class TestSocket extends EventTarget {
  static all: TestSocket[] = [];
  readyState = 0;
  sent: Record<string, unknown>[] = [];

  constructor() {
    super();
    TestSocket.all.push(this);
  }
  open() {
    this.readyState = 1;
    this.dispatchEvent(new Event("open"));
  }
  send(data: string) { this.sent.push(JSON.parse(data)); }
  close() {
    this.readyState = 3;
    this.dispatchEvent(new Event("close"));
  }
}

function Conversation() {
  const { state, loadSession } = useChatStateAdapter();
  useEffect(() => { void loadSession("s1"); }, [loadSession]);
  return (
    <>
      <span data-testid="streaming">{String(state.isStreaming)}</span>
      <ChatMessageList messages={state.messages} isStreaming={state.isStreaming} sessionId={state.sessionId}
        onCopyAssistantMessage={async () => {}} onRegenerateMessage={() => {}} />
    </>
  );
}

beforeEach(() => { vi.stubGlobal("WebSocket", TestSocket); });
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("goes on waiting for a running answer whose connection takes long to open", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  render(<ChatStateAdapterProvider><Conversation /></ChatStateAdapterProvider>);
  await screen.findByText("Teach me");
  await waitFor(() => expect(screen.getByTestId("streaming")).toHaveTextContent("true"));
  // Nothing of the answer has arrived, and the page says that it is at work.
  expect(screen.getByText(/Reasoning…/)).toBeVisible();
  await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
  expect(screen.getByTestId("streaming")).toHaveTextContent("true");
  const socket = TestSocket.all.at(-1)!;
  act(() => socket.open());
  expect(socket.sent).toEqual([expect.objectContaining({ type: "resume_from", turn_id: "t1", seq: 0 })]);
});
