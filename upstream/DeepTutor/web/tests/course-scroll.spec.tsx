import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useCourseScroll } from "@/hooks/useCourseScroll";

/** One message of the transcript: its height, and the verdict card at its end. */
interface Row {
  role: "user" | "assistant";
  height: number;
  verdict?: number;
}

const VIEW = 400;

function Course({ rows, streaming = false, session = "s1", ready = true }: {
  rows: Row[];
  streaming?: boolean;
  session?: string;
  ready?: boolean;
}) {
  const last = rows[rows.length - 1];
  const { containerRef, scrollHandlers, scrollToEnd } = useCourseScroll({
    sessionId: session,
    ready,
    isStreaming: streaming,
    messageCount: rows.length,
    lastMessageContent: String(last?.height ?? ""),
    lastEventCount: rows.filter((row) => row.verdict).length,
  });
  return (
    <div>
      <div ref={containerRef} data-testid="view" {...scrollHandlers}>
        {rows.map((row, index) => (
          <div key={index} data-chat-message-role={row.role} data-height={row.height}>
            {row.verdict ? (
              <div data-mastery-grade-card="true" data-height={row.verdict} />
            ) : null}
          </div>
        ))}
      </div>
      <button type="button" onClick={scrollToEnd}>latest</button>
    </div>
  );
}

const height = (element: Element) => Number((element as HTMLElement).dataset.height ?? 0);
const content = (view: Element) =>
  Array.from(view.children).reduce((sum, message) => sum + height(message), 0);
const view = () => screen.getByTestId("view");

/** Where an element starts in the transcript; a card sits at the end of its message. */
function offset(element: Element): number {
  const message = element.closest("[data-chat-message-role]");
  if (!message) return 0;
  let top = 0;
  for (let row = message.previousElementSibling; row; row = row.previousElementSibling) {
    top += height(row);
  }
  return element === message ? top : top + height(message) - height(element);
}

describe("useCourseScroll", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(VIEW);
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(function (
      this: HTMLElement,
    ) {
      return height(this);
    });
    vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(function (
      this: HTMLElement,
    ) {
      return content(this);
    });
    let position = 0;
    vi.spyOn(HTMLElement.prototype, "scrollTop", "get").mockImplementation(() => position);
    vi.spyOn(HTMLElement.prototype, "scrollTop", "set").mockImplementation(function (
      this: HTMLElement,
      value: number,
    ) {
      position = Math.min(value, Math.max(0, content(this) - VIEW));
    });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (
      this: HTMLElement,
    ) {
      const top = this.closest('[data-testid="view"]') === this ? 0 : offset(this) - position;
      return { top } as DOMRect;
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  const question: Row = { role: "assistant", height: 500 };
  const graded: Row = { role: "assistant", height: 500, verdict: 300 };
  const answer: Row = { role: "user", height: 60 };
  const settle = () => act(() => void vi.advanceTimersByTime(2000));

  it("opens a session at the start of its newest reply, also when the page comes late", () => {
    const rows = [graded, answer, { role: "assistant", height: 900 } as Row];
    const { rerender } = render(<Course rows={rows} ready={false} />);
    expect(view().scrollTop).toBe(0);
    rerender(<Course rows={rows} />);
    expect(view().scrollTop).toBe(560 - 12);
    rerender(<Course rows={[question]} session="s2" />);
    expect(view().scrollTop).toBe(0);
  });

  it("follows a reply until its first line is at the top, and no further", () => {
    const { rerender } = render(<Course rows={[question]} />);
    const during = (reply: number) =>
      rerender(<Course streaming rows={[question, answer, { role: "assistant", height: reply }]} />);
    rerender(<Course streaming rows={[question, answer]} />);
    expect(view().scrollTop).toBe(560 - VIEW);
    during(100);
    expect(view().scrollTop).toBe(660 - VIEW);
    during(3000);
    expect(view().scrollTop).toBe(560 - 12);
    during(5000);
    expect(view().scrollTop).toBe(560 - 12);
  });

  it("shows the verdict while the reply is written, then the reply", () => {
    const { rerender } = render(<Course rows={[graded, question]} />);
    rerender(<Course streaming rows={[graded, question, answer]} />);
    const reply: Row = { role: "assistant", height: 900 };
    rerender(<Course streaming rows={[graded, graded, answer, reply]} />);
    const card = 500 + 200 - 12;
    expect(view().scrollTop).toBe(card);
    rerender(<Course streaming rows={[graded, graded, answer, { ...reply, height: 1200 }]} />);
    expect(view().scrollTop).toBe(card);
    rerender(<Course rows={[graded, graded, answer, { ...reply, height: 1200 }]} />);
    expect(view().scrollTop).toBe(card);
    settle();
    expect(view().scrollTop).toBe(1060 - 12);
  });

  it("shows the end of a verdict that is taller than the view", () => {
    const tall: Row = { role: "assistant", height: 800, verdict: 700 };
    const { rerender } = render(<Course rows={[{ role: "assistant", height: 800 }]} />);
    rerender(<Course streaming rows={[{ role: "assistant", height: 800 }, answer]} />);
    const reply: Row = { role: "assistant", height: 900 };
    rerender(<Course streaming rows={[tall, answer, reply]} />);
    expect(view().scrollTop).toBe(800 + 12 - VIEW);
  });

  it("leaves the view alone once the learner scrolls, until the next turn", () => {
    const { rerender } = render(<Course rows={[question]} />);
    rerender(<Course streaming rows={[question, answer]} />);
    fireEvent.wheel(view());
    view().scrollTop = 40;
    const rows: Row[] = [graded, answer, { role: "assistant", height: 900 }];
    rerender(<Course streaming rows={rows} />);
    rerender(<Course rows={rows} />);
    settle();
    expect(view().scrollTop).toBe(40);
    rerender(<Course streaming rows={[...rows, answer]} />);
    expect(view().scrollTop).toBe(1460 + 60 - VIEW);
  });

  it("keeps the reply in place while formulas and pictures still arrive", () => {
    const rows: Row[] = [question, answer, { role: "assistant", height: 100 }];
    render(<Course rows={rows} />);
    expect(view().scrollTop).toBe(660 - VIEW);
    act(() => void vi.advanceTimersByTime(1500));
    (view().children[0] as HTMLElement).dataset.height = "900";
    act(() => void vi.advanceTimersByTime(300));
    expect(view().scrollTop).toBe(1060 - VIEW);
    // What a click unfolds is not moved, and neither is anything much later.
    fireEvent.pointerDown(view().children[2]);
    (view().children[2] as HTMLElement).dataset.height = "700";
    settle();
    expect(view().scrollTop).toBe(1060 - VIEW);
  });

  it("goes to the end when asked, and stays there", () => {
    const rows: Row[] = [question, answer, { role: "assistant", height: 900 }];
    render(<Course rows={rows} />);
    fireEvent.click(screen.getByText("latest"));
    settle();
    expect(view().scrollTop).toBe(1460 - VIEW);
  });
});
