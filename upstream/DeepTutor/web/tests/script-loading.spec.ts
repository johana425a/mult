import { afterEach, expect, it, vi } from "vitest";
import { patientLoader, serviceReady } from "@/lib/script-loading";

afterEach(() => vi.unstubAllGlobals());

const refused = Object.assign(new Error("Loading chunk 12 failed."), { name: "ChunkLoadError" });

it("asks once more for a script when the service is back", async () => {
  const load = vi.fn().mockRejectedValueOnce(refused).mockResolvedValue("part");
  const ready = vi.fn(async () => true);
  await expect(patientLoader(load, ready)(12)).resolves.toBe("part");
  expect(load.mock.calls).toEqual([[12], [12]]);
});

it("does not ask again while there is nobody to answer", async () => {
  const load = vi.fn().mockRejectedValue(refused);
  await expect(patientLoader(load, async () => false)(12)).rejects.toBe(refused);
  expect(load).toHaveBeenCalledTimes(1);
});

it("gives up on a script that the service does not have", async () => {
  const load = vi.fn().mockRejectedValue(refused);
  await expect(patientLoader(load, async () => true)(12)).rejects.toBe(refused);
  expect(load).toHaveBeenCalledTimes(2);
});

it("waits through a restart of the service", async () => {
  const answers = [() => { throw new TypeError("Failed to fetch"); }, () => ({ ok: false }), () => ({ ok: true })];
  const fetched = vi.fn(async () => answers.shift()!());
  vi.stubGlobal("fetch", fetched);
  await expect(serviceReady([0, 1, 1, 1])).resolves.toBe(true);
  expect(fetched).toHaveBeenCalledTimes(3);
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false })));
  await expect(serviceReady([0, 1])).resolves.toBe(false);
});
