import { cleanup, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import { useReturnToChat } from "@/hooks/useReturnToChat";

const done = { type: "done", metadata: { status: "completed" } };
const card = { type: "tool_result", metadata: { ask_user: { question: "?" } } };
const message = (id: number, role: string, parentMessageId: number | null, more = {}) =>
  ({ id, role, content: `m${id}`, parentMessageId, events: [], ...more }) as unknown as MessageItem;
const left = [message(1, "user", null), message(2, "assistant", 1, { events: [done] })];

type Props = Parameters<typeof useReturnToChat>[0];
function open(more: Partial<Props> = {}) {
  const returnToChat = vi.fn();
  const initialProps: Props = {
    opened: true, studying: true, isStreaming: false, messages: left, selectedBranches: {}, returnToChat, ...more,
  };
  return { returnToChat, initialProps, ...renderHook((props: Props) => useReturnToChat(props), { initialProps }) };
}

describe("useReturnToChat", () => {
  afterEach(cleanup);

  it("lets a conversation that left its course go on as a chat", () => {
    expect(open().returnToChat).toHaveBeenCalledTimes(1);
  });

  it("changes nothing in an ordinary chat, before it is loaded, or while a turn runs", () => {
    expect(open({ studying: false }).returnToChat).not.toHaveBeenCalled();
    expect(open({ opened: false }).returnToChat).not.toHaveBeenCalled();
    const running = open({ isStreaming: true });
    expect(running.returnToChat).not.toHaveBeenCalled();
    running.rerender({ ...running.initialProps, isStreaming: false });
    expect(running.returnToChat).toHaveBeenCalledTimes(1);
  });

  it("waits for a reply that is still being written elsewhere", () => {
    const messages = [message(1, "user", null), message(2, "assistant", 1, { trace: { turn_id: "t1" } })];
    expect(open({ messages }).returnToChat).not.toHaveBeenCalled();
    expect(open({ messages: messages.slice(0, 1) }).returnToChat).not.toHaveBeenCalled();
  });
});
