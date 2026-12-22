import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { optionalPart } from "@/lib/optional-part";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const Part = () => null;

it("hands over the part that arrived", async () => {
  await expect(optionalPart(async () => Part)).resolves.toBe(Part);
});

it("asks once more for a part that did not arrive", async () => {
  const load = vi.fn().mockRejectedValueOnce(new Error("Loading chunk 12 failed")).mockResolvedValue(Part);
  const part = optionalPart(load);
  await vi.advanceTimersByTimeAsync(1_000);
  await expect(part).resolves.toBe(Part);
  expect(load).toHaveBeenCalledTimes(2);
});

it("leaves the part out, and raises nothing, when it never arrives", async () => {
  const load = vi.fn().mockRejectedValue(new Error("Loading chunk 12 failed"));
  const part = optionalPart<object>(load);
  await vi.advanceTimersByTimeAsync(1_000);
  const Missing = (await part) as () => null;
  expect(Missing()).toBeNull();
  expect(load).toHaveBeenCalledTimes(2);
});
