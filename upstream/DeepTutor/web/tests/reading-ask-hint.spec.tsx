import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const fetchHint = vi.fn();
vi.mock("@/lib/reading-workspace-api", () => ({
  fetchReadingAskHint: (...args: unknown[]) => fetchHint(...args),
}));

import { HINT_PAUSE_MS, useReadingAskHint } from "@/components/reading/workspace/useReadingAskHint";

const at = (locator: number, more = {}) => ({
  workspaceId: "w", materialId: "m1", sessionId: "s", quote: "", messageCount: 2, paused: false, locator, ...more,
});
const wait = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

beforeEach(() => {
  vi.useFakeTimers();
  fetchHint.mockReset().mockImplementation(async (_id: string, { locator }: { locator: number }) => `问题${locator}`);
});
afterEach(() => vi.useRealTimers());

it("asks the model about the page the reader stays on, not about the pages leafed through", async () => {
  const { result, rerender } = renderHook((props) => useReadingAskHint(props), { initialProps: at(1) });
  for (let page = 2; page <= 30; page += 1) {
    rerender(at(page));
    await wait(200);
  }
  expect(fetchHint).not.toHaveBeenCalled();
  await wait(HINT_PAUSE_MS);
  expect(fetchHint).toHaveBeenCalledTimes(1);
  expect(result.current).toBe("问题30");
  // Never a question about a page or a document that is not on screen.
  rerender(at(31));
  expect(result.current).toBe("");
  rerender(at(30, { materialId: "m2" }));
  expect(result.current).toBe("");
});

it("leaves the model alone while it answers", async () => {
  const { rerender } = renderHook((props) => useReadingAskHint(props), { initialProps: at(3, { paused: true }) });
  await wait(HINT_PAUSE_MS * 3);
  expect(fetchHint).not.toHaveBeenCalled();
  rerender(at(3, { messageCount: 4 }));
  await wait(HINT_PAUSE_MS);
  expect(fetchHint).toHaveBeenCalledTimes(1);
});
