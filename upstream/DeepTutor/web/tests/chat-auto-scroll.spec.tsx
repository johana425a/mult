import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useChatAutoScroll } from "@/hooks/useChatAutoScroll";

/** jsdom lays nothing out: the transcript is 500 high in a 100 high window. */
const size = { content: 500, window: 100 };
let resized: (() => void)[] = [];

class FakeResizeObserver {
  constructor(private readonly callback: () => void) {}
  observe() {
    resized.push(this.callback);
  }
  disconnect() {
    resized = resized.filter((callback) => callback !== this.callback);
  }
}

function Chat({ conversation, messages = 2, streaming = false, text = "text" }: {
  conversation: string; messages?: number; streaming?: boolean; text?: string;
}) {
  const { containerRef, handleScroll } = useChatAutoScroll({
    conversation,
    hasMessages: true,
    isStreaming: streaming,
    composerHeight: 80,
    messageCount: messages,
  });
  return (
    <div ref={containerRef} data-testid="list" onScroll={handleScroll}>
      <p>{text}</p>
    </div>
  );
}

const list = () => screen.getByTestId("list");
const atBottom = () => list().scrollTop === size.content - size.window;
/** The browser reports a scroll one frame after it happened. */
const scrolled = () => fireEvent.scroll(list());
const frame = () => act(async () => void (await vi.advanceTimersByTimeAsync(40)));

describe("where a conversation opens", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame", "setTimeout", "clearTimeout", "performance"] });
    resized = [];
    size.content = 500;
    vi.stubGlobal("ResizeObserver", FakeResizeObserver);
    const positions = new WeakMap<Element, number>();
    vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(() => size.content);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(() => size.window);
    vi.spyOn(Element.prototype, "scrollTop", "get").mockImplementation(function (this: Element) {
      return positions.get(this) ?? 0;
    });
    vi.spyOn(Element.prototype, "scrollTop", "set").mockImplementation(function (this: Element, top: number) {
      positions.set(this, Math.max(0, Math.min(top, size.content - size.window)));
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("stays at the newest message when a picture loads after the first pin", async () => {
    render(<Chat conversation="a" />);
    expect(atBottom()).toBe(true);
    size.content = 900;
    scrolled();
    fireEvent.load(screen.getByText("text"));
    await frame();
    expect(atBottom()).toBe(true);
  });

  it("stays there when a side panel makes the column narrower", async () => {
    render(<Chat conversation="a" />);
    size.content = 800;
    scrolled();
    act(() => resized.forEach((callback) => callback()));
    await frame();
    expect(atBottom()).toBe(true);
  });

  it("starts at the newest message although the reader had scrolled up in the last one", async () => {
    const view = render(<Chat conversation="a" />);
    scrolled();
    list().scrollTop = 100;
    scrolled();
    view.rerender(<Chat conversation="a" messages={3} />);
    expect(list().scrollTop).toBe(100);
    view.rerender(<Chat conversation="b" />);
    expect(atBottom()).toBe(true);
  });

  it("leaves the reader where they went, however slowly they scrolled", async () => {
    render(<Chat conversation="a" />);
    scrolled();
    for (let top = 398; top > 300; top -= 2) {
      list().scrollTop = top;
      scrolled();
    }
    size.content = 900;
    fireEvent.load(screen.getByText("text"));
    await frame();
    expect(list().scrollTop).toBe(302);
  });

  it("goes on following an answer after a finished step folded away", async () => {
    const view = render(<Chat conversation="a" streaming />);
    await frame();
    expect(atBottom()).toBe(true);
    // The browser moves the view up to the new end by itself.
    size.content = 300;
    list().scrollTop = 200;
    scrolled();
    for (const content of [340, 700]) {
      size.content = content;
      view.rerender(<Chat conversation="a" streaming text={`answer ${content}`} />);
      await frame();
      expect(atBottom()).toBe(true);
    }
  });

  it("stops following an answer when the reader drags the view up", async () => {
    const view = render(<Chat conversation="a" streaming />);
    await frame();
    list().scrollTop = 250;
    scrolled();
    size.content = 700;
    view.rerender(<Chat conversation="a" streaming text="answer" />);
    await frame();
    expect(list().scrollTop).toBe(250);
  });
});
