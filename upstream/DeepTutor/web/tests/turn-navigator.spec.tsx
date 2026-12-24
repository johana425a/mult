import { act, cleanup, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { TurnNavigator } from "@/components/chat/home/TurnNavigator";
import type { ChatOutlineEntry } from "@/lib/chat-outline";

// ADR 0079: with every frame of a scroll the rail searched the whole page once
// for each question. With 150 questions that took 30 ms a frame.

const QUESTIONS = 150;
const HEIGHT = 200;
let scrolled = 0;

const entries = Array.from({ length: QUESTIONS }, (_, index) => ({
  key: `m${index + 1}`,
  index,
  ordinal: index + 1,
  title: `question ${index + 1}`,
  reply: "",
  weight: 0.5,
})) as ChatOutlineEntry[];

beforeEach(() => {
  scrolled = 0;
  vi.stubGlobal("requestAnimationFrame", (run: FrameRequestCallback) => {
    run(0);
    return 0;
  });
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const at = entries.findIndex((entry) => entry.key === this.dataset.turnKey);
    return new DOMRect(0, at < 0 ? 0 : at * HEIGHT - scrolled, 600, HEIGHT);
  });
  Element.prototype.scrollIntoView = () => {};
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function Chat() {
  const root = useRef<HTMLDivElement>(null);
  return (
    <div>
      <div ref={root} data-testid="page">
        {/* A question that the rail does not list, such as a quiz hand-off. */}
        <div data-turn-key="m0" />
        {entries.map((entry) => (
          <div key={entry.key} data-turn-key={entry.key} />
        ))}
      </div>
      <TurnNavigator entries={entries} scrollRootRef={root} onJump={() => {}} onJumpToBottom={() => {}} />
    </div>
  );
}

const current = () =>
  document.querySelector('[data-tick][aria-current="true"]')?.getAttribute("data-tick");

function scrollTo(top: number) {
  scrolled = top;
  act(() => {
    screen.getByTestId("page").dispatchEvent(new Event("scroll"));
  });
}

it("marks the question that is being read", () => {
  render(<Chat />);
  expect(current()).toBe("m1");
  scrollTo(100 * HEIGHT);
  expect(current()).toBe("m101");
  scrollTo(100 * HEIGHT - 141);
  expect(current()).toBe("m100");
  scrollTo(QUESTIONS * HEIGHT);
  expect(current()).toBe("m150");
  scrollTo(0);
  expect(current()).toBe("m1");
});

it("does not search the page for each question while it scrolls", () => {
  render(<Chat />);
  const page = screen.getByTestId("page");
  const searches = [vi.spyOn(page, "querySelector"), vi.spyOn(page, "querySelectorAll")];
  const measured = vi.mocked(HTMLElement.prototype.getBoundingClientRect);
  measured.mockClear();

  scrollTo(120 * HEIGHT);

  expect(current()).toBe("m121");
  expect(searches.reduce((sum, search) => sum + search.mock.calls.length, 0)).toBe(1);
  expect(measured.mock.calls.length).toBeLessThan(12);
});
