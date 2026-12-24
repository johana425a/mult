import { afterEach, expect, it, vi } from "vitest";
import { startQuizJudge } from "@/lib/quiz-judge";

class Socket {
  static last: Socket;
  onopen?: () => void;
  onmessage?: (event: { data: string }) => void;
  onclose?: () => void;
  constructor(readonly url: string) {
    Socket.last = this;
  }
  send() {}
  close() {}
  frame(frame: object) {
    this.onmessage?.({ data: JSON.stringify(frame) });
  }
}

function judge() {
  vi.stubGlobal("WebSocket", Socket);
  let shown = "";
  const ended: string[] = [];
  startQuizJudge({} as Parameters<typeof startQuizJudge>[0], {
    onStart: () => (shown = ""),
    onChunk: (chunk) => (shown += chunk),
    onDone: (text) => ended.push(text),
    onError: (message) => ended.push(message),
  });
  Socket.last.onopen?.();
  return { ended, shown: () => shown };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("keeps nothing of a judgment that broke off and started over", () => {
  const { ended, shown } = judge();
  for (const frame of [
    { type: "started" },
    { type: "text", content: "✅ 正" },
    { type: "started" },
    { type: "text", content: "✅ 正确" },
  ])
    Socket.last.frame(frame);
  expect(shown()).toBe("✅ 正确");
  Socket.last.frame({ type: "done" });
  expect(ended).toEqual(["✅ 正确"]);
});

it("waits for a model that thinks as long as the server says so", () => {
  vi.useFakeTimers();
  const { ended } = judge();
  for (let minute = 0; minute < 5; minute += 1) {
    vi.advanceTimersByTime(60_000);
    Socket.last.frame({ type: "waiting" });
  }
  expect(ended).toEqual([]);
  vi.advanceTimersByTime(3 * 60_000);
  expect(ended).toEqual(["AI judge timed out. Please try again."]);
});
