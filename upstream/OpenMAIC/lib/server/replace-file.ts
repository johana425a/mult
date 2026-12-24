/** DeepSteam (ADR 0025): put a finished file in the place of another one. */
import { promises as fs } from 'node:fs';

// Windows refuses this while a virus scanner, a search index or a backup holds the
// file open. That lasts milliseconds to a few seconds, and a lesson writes its state
// every ten seconds: one refusal must not end it.
const LOCKED = new Set(['EPERM', 'EACCES', 'EBUSY']);
const RETRY_DELAYS_MS = [20, 40, 80, 160, 320, 500, 750, 1000];

export async function replaceFile(from: string, to: string, delays = RETRY_DELAYS_MS): Promise<void> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await fs.rename(from, to);
    } catch (error) {
      if (!LOCKED.has((error as NodeJS.ErrnoException).code ?? '') || attempt >= delays.length) {
        await fs.rm(from, { force: true }).catch(() => undefined);
        throw error;
      }
      await new Promise((resolve) => setTimeout(resolve, delays[attempt]));
    }
  }
}
