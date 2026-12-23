import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ask = vi.hoisted(() => vi.fn());
vi.mock("@/lib/session-api", () => ({ fetchSessionAskHint: ask }));

import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import { useNextLine } from "@/hooks/useNextLine";

const message = (id: number, role: string, parentMessageId: number | null) =>
  ({ id, role, content: `m${id}`, parentMessageId }) as unknown as MessageItem;
// Question 1 has two answers; the learner looks at one of them.
const messages = [message(1, "user", null), message(2, "assistant", 1), message(3, "assistant", 1)];

type Props = Parameters<typeof useNextLine>[0];
const at = (leaf: number, more: Partial<Props> = {}): Props => ({
  sessionId: "s1", messages, selectedBranches: { "1": leaf }, isStreaming: false, ...more,
});
const wait = () => act(async () => { await vi.advanceTimersByTimeAsync(400); });

describe("useNextLine", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    ask.mockReset().mockImplementation(async (_session: string, init: RequestInit) =>
      `after ${(init.headers as Record<string, string>)["X-DeepSteam-Hint-Leaf"]}`);
  });
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  it("belongs to the answer on screen, also when the branch changes", async () => {
    const view = renderHook((props: Props) => useNextLine(props), { initialProps: at(2) });
    await wait();
    expect(view.result.current).toBe("after 2");
    view.rerender(at(3));
    // Not the other answer's line, not even until the new one arrives.
    expect(view.result.current).toBe("");
    await wait();
    expect(view.result.current).toBe("after 3");
    view.rerender(at(3, { sessionId: "s2" }));
    expect(view.result.current).toBe("");
  });

  it("ignores a line that arrives after the learner moved on", async () => {
    let answer!: (text: string) => void;
    ask.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    const view = renderHook((props: Props) => useNextLine(props), { initialProps: at(2) });
    await wait();
    view.rerender(at(3));
    await wait();
    await act(async () => answer("too late"));
    expect(view.result.current).toBe("after 3");
  });

  it("is asked for again when a correction is put below the answer", async () => {
    const view = renderHook((props: Props) => useNextLine(props), { initialProps: at(2) });
    await wait();
    // Another list with the same answers asks nothing.
    view.rerender(at(2, { messages: [...messages] }));
    await wait();
    expect(ask).toHaveBeenCalledTimes(1);
    ask.mockResolvedValue("after the correction");
    view.rerender(at(2, { messages: messages.map((item) =>
      (item.id === 2 ? { ...item, content: `${item.content}\n\n**更正**：…` } : item)) }));
    await wait();
    expect(view.result.current).toBe("after the correction");
  });

  it("asks nothing while an answer is written or not saved yet", async () => {
    const view = renderHook((props: Props) => useNextLine(props), {
      initialProps: at(2, { isStreaming: true }),
    });
    await wait();
    view.rerender(at(-4, { messages: [message(-3, "user", null), message(-4, "assistant", -3)], selectedBranches: {} }));
    await wait();
    view.rerender(at(2, { messages: [] }));
    await wait();
    expect(ask).not.toHaveBeenCalled();
    expect(view.result.current).toBe("");
  });
});
