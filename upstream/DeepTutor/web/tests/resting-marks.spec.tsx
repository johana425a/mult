import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ActivityMark } from "@/components/activity";
import { SessionAvatar } from "@/components/sidebar/SessionAvatar";

// A finished conversation keeps its moving mark mounted, faded out, so that the
// mark can turn into a ring. It went on drawing 60 times a second. With thirteen
// conversations in the sidebar, software drawing took more than three processor
// cores while nothing happened.

let drawn = 0;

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
  vi.stubGlobal("requestAnimationFrame", (draw: () => void) => window.setTimeout(draw, 1));
  vi.stubGlobal("cancelAnimationFrame", (id: number) => window.clearTimeout(id));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const wait = (ms: number) => act(() => new Promise((resolve) => setTimeout(resolve, ms)));

/** The mark goes on being drawn, however slowly this computer counts time. */
async function moves() {
  const before = drawn;
  await vi.waitFor(() => expect(drawn).toBeGreaterThan(before + 5), 10_000);
}

/** There comes a moment from which nothing is drawn any more. */
async function rests() {
  await vi.waitFor(async () => {
    const before = drawn;
    await wait(100);
    expect(drawn).toBe(before);
  }, 10_000);
}

describe.each([
  ["a conversation", (running: boolean) => <SessionAvatar sessionId="s1" mark={running ? "running" : "idle"} />],
  ["a row of a list", (running: boolean) => <ActivityMark state={running ? "running" : "done"} />],
])("the mark of %s", (_name, mark) => {
  it("moves while the work runs and rests afterwards", async () => {
    const view = render(mark(true));
    await moves();
    view.rerender(mark(false));
    await rests();
    view.rerender(mark(true));
    await moves();
  }, 30_000);

  it("is not drawn over and over when nothing has run", async () => {
    render(mark(false));
    await vi.waitFor(() => expect(drawn).toBeGreaterThan(0));
    await rests();
  }, 30_000);
});
