import { useEffect } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";

initI18n("en");

// The real adapter and transport over a scripted socket: Stop pressed before
// the server's first SESSION, then an immediate new message.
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
    this.dispatchEvent(
      new MessageEvent("message", {
        data: JSON.stringify({
          protocol_version: "2.0",
          type,
          turn_id: turnId,
          session_id: "session-stop",
          seq,
          timestamp: Date.now() / 1000,
          metadata,
          content,
        }),
      }),
    );
  }
}

function Harness() {
  const chat = useChatStateAdapter();
  useEffect(() => {
    chat.newSession();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const users = chat.state.messages.filter((message) => message.role === "user");
  const answer = chat.state.messages.filter((message) => message.role === "assistant").at(-1);
  return (
    <>
      <button onClick={() => chat.sendMessage("First question")}>Send first</button>
      <button onClick={() => chat.sendMessage("Second question")}>Send second</button>
      <button onClick={() => chat.cancelStreamingTurn()}>Stop</button>
      <span data-testid="users">{users.map((message) => message.content).join(" | ")}</span>
      <span data-testid="answer">{answer?.content ?? ""}</span>
      <span data-testid="streaming">{String(chat.state.isStreaming)}</span>
    </>
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  TestSocket.instances = [];
});

async function stopBeforeSession() {
  vi.stubGlobal("WebSocket", TestSocket);
  vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200 })));
  const user = userEvent.setup();
  render(<ChatStateAdapterProvider><Harness /></ChatStateAdapterProvider>);
  await user.click(screen.getByRole("button", { name: "Send first" }));
  const first = TestSocket.instances.at(-1)!;
  act(() => first.open());
  await waitFor(() => expect(first.sent.some((m) => m.type === "start_turn")).toBe(true));
  // Stop before the server has named the turn.
  await user.click(screen.getByRole("button", { name: "Stop" }));
  await waitFor(() => expect(screen.getByTestId("streaming")).toHaveTextContent("false"));
  return { user, first };
}

it("never adopts a stopped start's turn for the next message, and still stops it", async () => {
  const { user, first } = await stopBeforeSession();
  await user.click(screen.getByRole("button", { name: "Send second" }));
  const second = TestSocket.instances.at(-1)!;
  expect(second).not.toBe(first);
  act(() => second.open());
  await waitFor(() => expect(second.sent.some((m) => m.type === "start_turn")).toBe(true));

  // The stopped start's SESSION and answer arrive late on its own connection.
  act(() => {
    first.frame("turn-old", 1, "session");
    first.frame("turn-old", 2, "content", "Answer to the FIRST question");
  });
  const cancel = first.sent.find((m) => m.type === "cancel_turn");
  expect(cancel).toMatchObject({ turn_id: "turn-old" });
  expect(screen.getByTestId("answer")).not.toHaveTextContent("FIRST");
  expect(second.sent.some((m) => m.type === "cancel_turn")).toBe(false);

  // The new message gets only its own turn.
  act(() => {
    second.frame("turn-new", 1, "session");
    second.frame("turn-new", 2, "content", "Answer to the second question");
  });
  await waitFor(() =>
    expect(screen.getByTestId("answer")).toHaveTextContent("Answer to the second question"));
  expect(screen.getByTestId("answer")).not.toHaveTextContent("FIRST");
  expect(screen.getByTestId("streaming")).toHaveTextContent("true");

  // Its DONE closes the retired connection without ending the new turn.
  act(() => first.frame("turn-old", 3, "done", "", { status: "cancelled" }));
  expect(first.readyState).toBe(3);
  expect(screen.getByTestId("streaming")).toHaveTextContent("true");
});

function RegenerateHarness() {
  const chat = useChatStateAdapter();
  useEffect(() => {
    chat.newSession();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const last = chat.state.messages.at(-1);
  return (
    <>
      <button onClick={() => chat.sendMessage("First question")}>Send first</button>
      <button onClick={() => chat.regenerateLastMessage()}>Regenerate</button>
      <button onClick={() => chat.sendMessage("Second question")}>Send second</button>
      <button onClick={() => chat.cancelStreamingTurn()}>Stop</button>
      <span data-testid="streaming">{String(chat.state.isStreaming)}</span>
      <span data-testid="events">{JSON.stringify(last?.events ?? [])}</span>
    </>
  );
}

it("a regeneration's reconnect check never ends a later start on the same connection", async () => {
  vi.stubGlobal("WebSocket", TestSocket);
  vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200 })));
  const user = userEvent.setup();
  render(<ChatStateAdapterProvider><RegenerateHarness /></ChatStateAdapterProvider>);
  await user.click(screen.getByRole("button", { name: "Send first" }));
  const first = TestSocket.instances.at(-1)!;
  act(() => first.open());
  await waitFor(() => expect(first.sent.some((m) => m.type === "start_turn")).toBe(true));
  act(() => {
    first.frame("turn-1", 1, "session");
    first.frame("turn-1", 2, "content", "First answer");
    first.frame("turn-1", 3, "done", "", {
      status: "completed", user_message_id: 1, assistant_message_id: 2,
    });
  });
  await waitFor(() => expect(screen.getByTestId("streaming")).toHaveTextContent("false"));

  // A regeneration is sent once, with a check that runs after a reconnect.
  await user.click(screen.getByRole("button", { name: "Regenerate" }));
  const socket = TestSocket.instances.at(-1)!;
  act(() => socket.open());
  await waitFor(() => expect(socket.sent.some((m) => m.type === "regenerate")).toBe(true));
  act(() => socket.frame("turn-2", 1, "session"));
  // Stopped once named; the learner asks again before its DONE arrives, so
  // the same connection carries the next start.
  await user.click(screen.getByRole("button", { name: "Stop" }));
  await waitFor(() => expect(socket.sent.some((m) => m.type === "cancel_turn")).toBe(true));
  await user.click(screen.getByRole("button", { name: "Send second" }));
  await waitFor(() =>
    expect(socket.sent.filter((m) => m.type === "start_turn").length).toBe(1));
  expect(TestSocket.instances.at(-1)).toBe(socket);
  expect(screen.getByTestId("streaming")).toHaveTextContent("true");

  // The connection drops before the new start is named, then comes back.
  act(() => socket.close());
  await waitFor(() => expect(TestSocket.instances.at(-1)).not.toBe(socket), { timeout: 5000 });
  const resumed = TestSocket.instances.at(-1)!;
  act(() => resumed.open());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
  expect(screen.getByTestId("events")).not.toHaveTextContent("connection_lost");
  expect(screen.getByTestId("streaming")).toHaveTextContent("true");
  act(() => {
    resumed.frame("turn-3", 1, "session");
    resumed.frame("turn-3", 2, "content", "Second answer");
  });
  expect(screen.getByTestId("streaming")).toHaveTextContent("true");
}, 15_000);
