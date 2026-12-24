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

const conversation = (running: boolean) => <SessionAvatar sessionId="s1" mark={running ? "running" : "idle"} />;

describe.each([
  // A long list of conversations has no canvas at all in the rows that rest.
  ["a conversation", conversation, 0],
  ["a row of a list", (running: boolean) => <ActivityMark state={running ? "running" : "done"} />, 1],
  // This one is seen after the answer too. It breathes for some seconds more.
  ["an answer", (running: boolean) => <ActivityHeader orb="breathing" label="Done" settled={!running} />, 1],
])("the mark of %s", (_name, mark, canvases) => {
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
    const { container } = render(mark(false));
    await drawnIn(5000);
    expect(container.querySelectorAll("canvas")).toHaveLength(canvases);
    expect(drawn > 0).toBe(canvases > 0);
    expect(await drawnIn(1000)).toBe(0);
  });
});

// The mark shrinks into the ring when the work ends, so it has to be there still.
it("keeps the moving mark of a conversation that has run, for the way back to the ring", () => {
  const view = render(conversation(false));
  expect(view.container.querySelector("canvas")).toBeNull();
  view.rerender(conversation(true));
  const orb = view.container.querySelector("canvas");
  expect(orb).not.toBeNull();
  view.rerender(conversation(false));
  expect(view.container.querySelector("canvas")).toBe(orb);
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
