import { describe, expect, it, vi } from "vitest";

import {
  startMasteryReview,
  type StartMasteryReviewPorts,
} from "@/lib/mastery-review-start";

function ports(overrides: Partial<StartMasteryReviewPorts> = {}) {
  const calls: string[] = [];
  const value: StartMasteryReviewPorts = {
    prompt: vi.fn((text: string) => calls.push(`prompt:${text}`)),
    skip: vi.fn(async () => calls.push("skip")),
    focus: vi.fn(async () => calls.push("focus")),
    route: vi.fn(() => "/learning/mastery/path/sessions?dt_workspace=ws"),
    navigate: vi.fn((url: string) => calls.push(`navigate:${url}`)),
    ...overrides,
  };
  return { calls, value };
}

describe("startMasteryReview", () => {
  it("prompts, clears the stale card, pins focus, then navigates once", async () => {
    const { calls, value } = ports();
    await startMasteryReview(
      { pathId: "path", objectiveId: "m4_kp0", objectiveName: "呼吸" },
      value,
    );
    expect(value.prompt).toHaveBeenCalledTimes(1);
    expect(value.skip).toHaveBeenCalledWith("path");
    expect(value.focus).toHaveBeenCalledWith("path", "m4_kp0");
    expect(value.navigate).toHaveBeenCalledTimes(1);
    expect(calls.map((entry) => entry.split(":")[0])).toEqual([
      "prompt",
      "skip",
      "focus",
      "navigate",
    ]);
    expect(String(vi.mocked(value.prompt).mock.calls[0][0])).toContain("呼吸");
    expect(String(vi.mocked(value.prompt).mock.calls[0][0])).not.toContain("mastery_quiz");
    expect(String(vi.mocked(value.navigate).mock.calls[0][0])).toContain("draft=");
  });
});
