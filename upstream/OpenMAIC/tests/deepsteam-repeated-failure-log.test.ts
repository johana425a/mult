import { afterEach, beforeEach, expect, it, vi } from 'vitest';

vi.mock('@/lib/server/agent-runtime/session-materials', () => ({
  getAgentSessionMaterialStore: vi.fn(),
}));
vi.mock('@/lib/server/material-extraction/extract', () => ({
  extractClaimedSessionMaterial: vi.fn(),
}));

import { startMaterialExtractionRunner } from '@/lib/server/material-extraction/runner';

beforeEach(() => void vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const minute = 60_000;

it('writes a failure that repeats every second once, then once per ten minutes with a count', async () => {
  const written = vi.spyOn(console, 'error').mockImplementation(() => {});
  const runner = startMaterialExtractionRunner({
    getStore: async () => {
      throw new Error("Cannot find module '@electric-sql/pglite'");
    },
  });
  await vi.advanceTimersByTimeAsync(9 * minute);
  expect(written).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(2 * minute);
  expect(written).toHaveBeenCalledTimes(2);
  expect(written.mock.calls[1][0]).toMatch(/\(\d{3} more times since the last entry\)$/);
  await runner.stop();
});

it('writes a different failure, and the same one after a recovery, at once', async () => {
  const written = vi.spyOn(console, 'error').mockImplementation(() => {});
  let problem: string | undefined = 'first';
  const store = { claimNextExtraction: async () => undefined };
  const runner = startMaterialExtractionRunner({
    getStore: async () => {
      if (problem) throw new Error(problem);
      return store as never;
    },
  });
  for (const next of ['first', 'second', undefined, 'second']) {
    problem = next;
    await vi.advanceTimersByTimeAsync(5_000);
  }
  await runner.stop();
  expect(written.mock.calls.map((call) => (call[1] as Error).message)).toEqual([
    'first',
    'second',
    'second',
  ]);
});
