import { useEffect } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ChatStateAdapterProvider, useChatStateAdapter } from "@/features/chat/ChatStateAdapter";
import { ChatMessageList } from "@/features/chat/messages/ChatMessageList";
import { initI18n } from "@/i18n/init";

initI18n("en");

const question = { id: 1, session_id: "s1", role: "user", content: "Teach me", events: [], created_at: 1 };
const stored = vi.hoisted(() => ({ messages: [] as Record<string, unknown>[] }));

vi.mock("@/lib/session-api", async (original) => ({
  ...(await original<typeof import("@/lib/session-api")>()),
  getSession: async () => ({
    id: "s1", session_id: "s1", title: "Membranes", status: "running", preferences: {},
    active_turns: [{ turn_id: "t1", status: "running" }],
    messages: stored.messages,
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
  receive(event: Record<string, unknown>) {
    this.dispatchEvent(new MessageEvent("message", { data: JSON.stringify({ protocol_version: "2.0", ...event }) }));
  }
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
        replyRecovery={state.replyRecovery}
        onCopyAssistantMessage={async () => {}} onRegenerateMessage={() => {}} />
    </>
  );
}

beforeEach(() => {
  vi.stubGlobal("WebSocket", TestSocket);
  stored.messages = [question];
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("distinguishes a slow initial connection from reconnecting partway through the same answer", async () => {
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
  expect(screen.getByText(/Reasoning…/)).toBeVisible();

  const frame = { source: "chat", stage: "responding", session_id: "s1", turn_id: "t1", timestamp: Date.now() / 1000 };
  const first = { ...frame, type: "content", seq: 3, content: "Partial answer." };
  act(() => {
    socket.receive({ ...frame, type: "session", seq: 1 });
    socket.receive({ ...frame, type: "stage_start", seq: 2 });
    socket.receive(first);
  });
  expect(await screen.findByText("Partial answer.")).toBeVisible();
  act(() => socket.close());
  expect(screen.getByText("Chat connection lost. Reconnecting…")).toBeVisible();
  await act(async () => { await vi.advanceTimersByTimeAsync(65_000); });
  expect(screen.getByText("Chat connection lost. Reconnecting…")).toBeVisible();
  expect(screen.queryByText(/Exploring…/)).toBeNull();
  expect(screen.getByText("Partial answer.")).toBeVisible();
  expect(screen.getByTestId("streaming")).toHaveTextContent("true");

  const resumed = TestSocket.all.at(-1)!;
  expect(resumed).not.toBe(socket);
  act(() => resumed.open());
  expect(resumed.sent).toEqual([expect.objectContaining({ type: "resume_from", turn_id: "t1", seq: 3 })]);
  act(() => resumed.receive(first));
  expect(screen.getByText("Reconnected. Waiting for reply updates…")).toBeVisible();
  act(() => resumed.receive({ ...first, seq: 4, content: " Final sentence." }));
  expect(screen.queryByText(/Waiting for reply updates/)).toBeNull();
  expect(screen.getByText(/Exploring…/)).toBeVisible();
  act(() => resumed.receive({
    ...frame, type: "done", seq: 5,
    metadata: { status: "completed", user_message_id: 1, assistant_message_id: 2 },
  }));
  expect(screen.getByTestId("streaming")).toHaveTextContent("false");
  expect(await screen.findByText("Partial answer. Final sentence.")).toBeVisible();
  expect(document.querySelectorAll('[data-chat-message-role="assistant"]')).toHaveLength(1);
  expect(resumed.sent.some(({ type }) => type === "start_turn")).toBe(false);
});

it("shows a report that is being written with its outline, and leaves the answer before it alone", async () => {
  const answer = (id: number, turn: string, content: string, capability: string, metadata: object) => ({
    id, session_id: "s1", role: "assistant", content, capability, parent_message_id: id - 1, created_at: id,
    trace: { turn_id: turn, total: 2 },
    events: [
      { type: "result", source: "", stage: "", content: "", metadata, turn_id: turn, seq: 1, timestamp: id },
      { type: "done", source: "", stage: "", content: "", metadata: { status: "completed" }, turn_id: turn, seq: 2, timestamp: id },
    ],
  });
  const plan = answer(2, "t0", "Cell membranes", "deep_research",
    { outline_preview: true, topic: "Cell membranes", sub_topics: [{ title: "Lipids", overview: "" }] });
  const later = [
    { ...question, id: 3, content: "What is a lipid?", parent_message_id: 2, capability: "chat" },
    answer(4, "tq", "A fat.", "chat", { response: "A fat." }),
  ];
  for (const between of [[], later]) {
    stored.messages = [{ ...question, capability: "deep_research" }, plan, ...between];
    const { unmount } = render(<ChatStateAdapterProvider><Conversation /></ChatStateAdapterProvider>);
    await waitFor(() => expect(screen.getByTestId("streaming")).toHaveTextContent("true"));
    const socket = TestSocket.all.at(-1)!;
    act(() => socket.open());
    const events = [
      { type: "session", metadata: { session_id: "s1", turn_id: "t1", continuation: { content: "", capability: "deep_research", config: {} } } },
      { type: "progress", stage: "researching", metadata: { confirmed_outline: { turn_id: "t0", sub_topics: [{ title: "Lipids and proteins", overview: "" }] } } },
      { type: "content", stage: "reporting", content: "# Membranes\n\n", metadata: { trace_kind: "report_title" } },
      { type: "content", stage: "reporting", content: "They separate the cell from the outside.", metadata: { call_kind: "llm_final_response" } },
    ];
    for (const [at, event] of events.entries()) {
      act(() => socket.receive({ source: "deep_research", stage: "", content: "", session_id: "s1", turn_id: "t1", seq: at + 1, timestamp: Date.now() / 1000, ...event }));
    }
    expect(await screen.findByText("They separate the cell from the outside.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Start Research" })).toBeNull();
    const rows = [...document.querySelectorAll('[data-chat-message-role="assistant"]')].map((row) => row.textContent ?? "");
    expect(rows).toHaveLength(between.length ? 3 : 1);
    expect(rows.at(-1)).toMatch(/Researching.*Membranes.*They separate/s);
    if (between.length) expect(rows[1]).toMatch(/A fat\.(?!.*They separate)/s);
    unmount();
  }
});
