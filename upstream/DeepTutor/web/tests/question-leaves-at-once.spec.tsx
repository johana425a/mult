import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ChatStateAdapterProvider, useChatStateAdapter } from "@/features/chat/ChatStateAdapter";
import { SUBMIT_CONNECT_RETRY_INTERVAL_MS } from "@/lib/send-retry";

// ADR 0079: every question opens a connection of its own. It was open after
// 50 ms, but the question left only at the next look, 200 ms after Enter.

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
  send(data: string) {
    this.sent.push(JSON.parse(data));
  }
  close() {
    this.readyState = 3;
    this.dispatchEvent(new Event("close"));
  }
}

function Page() {
  const chat = useChatStateAdapter();
  return <button onClick={() => void chat.sendMessage("What is a membrane?")}>Ask</button>;
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", TestSocket);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  TestSocket.all = [];
});

const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const questions = () =>
  TestSocket.all.flatMap((socket) => socket.sent).filter((command) => command.type === "start_turn");

async function ask() {
  render(<ChatStateAdapterProvider><Page /></ChatStateAdapterProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
  await pass(5);
  expect(questions()).toHaveLength(0);
  return TestSocket.all.at(-1)!;
}

it("sends the question as soon as the connection is open, and once", async () => {
  const socket = await ask();

  act(() => socket.open());
  await pass(1);
  expect(questions()).toHaveLength(1);

  await pass(SUBMIT_CONNECT_RETRY_INTERVAL_MS * 3);
  expect(questions()).toHaveLength(1);
});

it("still sends it when the connection opens late", async () => {
  const socket = await ask();
  await pass(SUBMIT_CONNECT_RETRY_INTERVAL_MS * 5);

  act(() => socket.open());
  await pass(1);

  expect(questions()).toHaveLength(1);
});
