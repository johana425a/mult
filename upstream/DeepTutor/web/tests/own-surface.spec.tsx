import { cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const getSession = vi.hoisted(() => vi.fn());
vi.mock("@/lib/session-api", async (original) => ({
  ...(await original<typeof import("@/lib/session-api")>()),
  getSession,
}));

import { useOwnSurface } from "@/hooks/useOwnSurface";

const course = {
  session_id: "s1",
  preferences: { workspace_mode: "mastery_path", mastery_path_id: "p1" },
};

function open(props: Partial<Parameters<typeof useOwnSurface>[0]> = {}) {
  const replace = vi.fn();
  const initialProps = { sessionId: "s1", loaded: true, ownsSurface: true, replace, ...props };
  return { replace, ...renderHook((next) => useOwnSurface(next), { initialProps }), initialProps };
}

describe("useOwnSurface", () => {
  beforeEach(() => getSession.mockReset().mockResolvedValue(course));
  afterEach(cleanup);

  it("opens a course conversation on its course page", async () => {
    const { replace } = open();
    await waitFor(() => expect(replace).toHaveBeenCalledTimes(1));
    expect(replace.mock.calls[0][0]).toMatch(/^\/learning\/mastery\/p1\/sessions\/s1/);
  });

  it("leaves an ordinary conversation alone, also when a course starts in it", async () => {
    const { replace, rerender, initialProps } = open({ ownsSurface: false });
    rerender({ ...initialProps, ownsSurface: true });
    await Promise.resolve();
    expect(getSession).not.toHaveBeenCalled();
    expect(replace).not.toHaveBeenCalled();
  });

  it("does not pull back a learner who has left, and survives a failed read", async () => {
    let answer: (value: unknown) => void = () => undefined;
    getSession.mockReturnValueOnce(new Promise((resolve) => { answer = resolve; }));
    const left = open();
    left.unmount();
    answer(course);
    getSession.mockRejectedValueOnce(new Error("offline"));
    const offline = open();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(left.replace).not.toHaveBeenCalled();
    expect(offline.replace).not.toHaveBeenCalled();
  });
});
