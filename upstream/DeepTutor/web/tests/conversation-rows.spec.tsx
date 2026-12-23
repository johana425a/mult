import { act, cleanup, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/context/AppShellContext", () => ({
  useAppShell: () => ({
    codeBlockTheme: "one-dark",
    codeBlockShowLineNumbers: false,
    codeBlockWrapLongLines: false,
    language: "en",
  }),
}));
vi.mock("@/components/activity/ActivityOrb", () => ({ ActivityOrb: () => null }));

import { ChatMessageList } from "@/features/chat/messages";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { useSteadyCallbacks, useSteadyMap, useSteadySet } from "@/hooks/useSteady";

// ADR 0079: a conversation of 150 questions drew all 300 rows again for every
// piece of the answer being written, and got slower with each question.

type Messages = Parameters<typeof ChatMessageList>[0]["messages"];
type Message = Messages[number];

afterEach(cleanup);

const event = (seq: number, type: string, metadata = {}) =>
  ({ type, content: "", metadata, seq, stage: "responding" }) as unknown as StreamEvent;

/** *message*, and how often a row has read it to draw it. */
function watched(message: Message, drawn: { times: number }): Message {
  const { attachments } = message;
  return Object.defineProperty({ ...message }, "attachments", {
    enumerable: true,
    get() {
      drawn.times += 1;
      return attachments;
    },
  });
}

function conversation(drawn: { times: number }): Messages {
  return [0, 1, 2].flatMap((n) => [
    watched(
      { id: 2 * n + 1, role: "user", content: `question ${n}`, parentMessageId: n ? 2 * n : null },
      drawn,
    ),
    watched(
      {
        id: 2 * n + 2,
        role: "assistant",
        content: `answer ${n}`,
        parentMessageId: 2 * n + 1,
        events: [event(1, "stage_start"), event(2, "done", { status: "completed" })],
      },
      drawn,
    ),
  ]) as Messages;
}

/** The list as a page draws it: new functions and a new set every time. */
function page(messages: Messages, isStreaming: boolean, onCopy: (text: string) => void = () => {}) {
  return (
    <ChatMessageList
      messages={messages}
      isStreaming={isStreaming}
      sessionId="session"
      language="en"
      availableKbNames={new Set(["cells"])}
      onCopyAssistantMessage={async (text) => onCopy(text)}
      onRegenerateMessage={() => {}}
      onDeleteTurn={() => {}}
      onEditMessage={() => {}}
      onSwitchBranch={() => {}}
    />
  );
}

describe("the rows of a conversation", () => {
  it("are not drawn again for each piece of the answer below them", async () => {
    const drawn = { times: 0 };
    const old = conversation(drawn);
    const asked = { id: -1, role: "user", content: "next question", parentMessageId: 6 } as Message;
    const view = render(page(old, false));
    const live = (content: string, ...events: StreamEvent[]) =>
      [
        ...old,
        asked,
        { id: -2, role: "assistant", content, events, parentMessageId: -1 },
      ] as Messages;
    const events = [event(1, "stage_start")];
    view.rerender(page(live("", ...events), true));

    expect(drawn.times).toBeGreaterThan(0);
    drawn.times = 0;
    for (const text of ["The", "The membrane", "The membrane is"]) {
      events.push(event(events.length + 1, "content"));
      view.rerender(page(live(text, ...events), true));
    }

    expect(drawn.times).toBe(0);
    events.push(event(9, "done", { status: "completed" }));
    view.rerender(page(live("The membrane is thin.", ...events), false));
    expect(await screen.findByText("The membrane is thin.")).toBeTruthy();
  });

  it("call the function that the page gave last", async () => {
    const old = conversation({ times: 0 });
    const first = vi.fn();
    const last = vi.fn();
    const view = render(page(old, false, first));
    view.rerender(page(old, false, last));

    await act(async () => {
      fireEvent.click(screen.getAllByRole("button", { name: "Copy" }).at(-1)!);
    });

    expect(first).not.toHaveBeenCalled();
    expect(last).toHaveBeenCalledWith("answer 2");
  });

  it("offer a new answer again once the running one has ended", () => {
    const old = conversation({ times: 0 });
    const view = render(page(old, true));
    expect(screen.queryByRole("button", { name: "Regenerate" })).toBeNull();

    view.rerender(page(old, false));

    expect(screen.getAllByRole("button", { name: "Regenerate" })).toHaveLength(1);
  });
});

describe("steady values", () => {
  it("keep what says the same, also an entry without a value", () => {
    const usage = () => new Map<number, { tokens: number } | undefined>([[1, { tokens: 5 }], [2, undefined]]);
    const { result, rerender } = renderHook(({ map }) => useSteadyMap(map), {
      initialProps: { map: usage() },
    });
    const before = result.current;

    rerender({ map: usage() });
    expect(result.current).toBe(before);

    rerender({ map: new Map([...usage(), [3, { tokens: 7 }]]) });
    expect(result.current.get(3)).toEqual({ tokens: 7 });
    expect(result.current.get(1)).toBe(before.get(1));
  });

  it("follow a set whose members change", () => {
    const { result, rerender } = renderHook(({ set }) => useSteadySet(set), {
      initialProps: { set: new Set(["a"]) as Set<string> | undefined },
    });
    const before = result.current;
    rerender({ set: new Set(["a"]) });
    expect(result.current).toBe(before);
    rerender({ set: new Set(["b"]) });
    expect([...result.current!]).toEqual(["b"]);
    rerender({ set: undefined });
    expect(result.current).toBeUndefined();
  });

  it("offer a function only while the page gives one", () => {
    const { result, rerender } = renderHook(({ onOpen }) => useSteadyCallbacks({ onOpen }), {
      initialProps: { onOpen: (() => 1) as (() => number) | undefined },
    });
    const before = result.current;
    rerender({ onOpen: () => 2 });
    expect(result.current).toBe(before);
    expect(result.current.onOpen?.()).toBe(2);
    rerender({ onOpen: undefined });
    expect(result.current.onOpen).toBeUndefined();
  });
});
