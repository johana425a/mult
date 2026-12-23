import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { ActivityHeader, ActivityMark } from "@/components/activity";
import { SessionAvatar } from "@/components/sidebar/SessionAvatar";
import { AssistantActivity } from "@/features/chat/trace/TracePresentation";

// A finished conversation keeps its moving mark mounted, faded out, so that the
// mark can turn into a ring. It went on drawing 60 times a second. With thirteen
// conversations in the sidebar, software drawing took more than three processor
// cores while nothing happened.

let drawn = 0;

// The drawing code is fetched when the first mark appears. That takes real time.
beforeAll(() => import("@/vendor/thinking-orbs/engine/registry"));

beforeEach(() => {
  drawn = 0;
  const context = new Proxy({} as Record<string | symbol, unknown>, {
    get: (target, name) =>
      name === "clearRect" ? () => void (drawn += 1) : (target[name] ??= vi.fn(() => ({ addColorStop: vi.fn() }))),
  });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(context as never);
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(private readonly tell: (entries: { isIntersecting: boolean }[]) => void) {}
      observe() {
        this.tell([{ isIntersecting: true }]);
      }
      disconnect() {}
    },
  );
  vi.stubGlobal("requestAnimationFrame", (draw: () => void) => window.setTimeout(draw, 50));
  vi.stubGlobal("cancelAnimationFrame", (id: number) => window.clearTimeout(id));
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** How often the mark is drawn in this time. */
async function drawnIn(ms: number) {
  const before = drawn;
  await act(() => vi.advanceTimersByTimeAsync(ms));
  return drawn - before;
}

describe.each([
  ["a conversation", (running: boolean) => <SessionAvatar sessionId="s1" mark={running ? "running" : "idle"} />],
  ["a row of a list", (running: boolean) => <ActivityMark state={running ? "running" : "done"} />],
  // This one is seen after the answer too. It breathes for some seconds more.
  ["an answer", (running: boolean) => <ActivityHeader orb="breathing" label="Done" settled={!running} />],
])("the mark of %s", (_name, mark) => {
  // The clock belongs to the test: how fast this computer is must not decide.
  beforeEach(() => void vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] }));

  it("moves while the work runs and rests afterwards", async () => {
    const view = render(mark(true));
    expect(await drawnIn(1000)).toBeGreaterThan(10);
    view.rerender(mark(false));
    await drawnIn(5000);
    expect(await drawnIn(1000)).toBe(0);
    view.rerender(mark(true));
    expect(await drawnIn(1000)).toBeGreaterThan(10);
  });

  it("is not drawn over and over when nothing has run", async () => {
    render(mark(false));
    await drawnIn(5000);
    expect(drawn).toBeGreaterThan(0);
    expect(await drawnIn(1000)).toBe(0);
  });
});

// The steps of an older answer are fetched when the learner opens them. The dot
// of the line that says so went on moving inside the closed fold, one for every
// answer of a conversation.
it("shows that the steps of an older answer are being loaded only once they are opened", async () => {
  const { container } = render(
    <AssistantActivity events={[]} content="An answer." hasStoredTrace onTraceToggle={() => new Promise(() => {})} />,
  );
  expect(screen.queryByText(/Loading the full trace/)).toBeNull();
  expect(container.querySelector(".dt-dot-live")).toBeNull();
  fireEvent.click(screen.getByRole("button"));
  expect(await screen.findByText(/Loading the full trace/)).toBeTruthy();
});
