/**
 * DeepSteam (ADR 0059): what the model has written for a lesson that is not finished.
 *
 * A lesson takes many calls and many minutes. When it stops because the service, the
 * network or the computer failed, the next attempt asks the same questions again, and
 * the answers of before are used for them: nothing is written, or paid for, twice.
 */
import { createHash } from 'node:crypto';
import { promises as fs } from 'node:fs';
import path from 'node:path';
import { APICallError, RetryError } from 'ai';
import { createLogger } from '@/lib/logger';
import { withClassroomJobWrite } from '@/lib/server/classroom-lifecycle';
import { CLASSROOM_JOBS_DIR } from '@/lib/server/classroom-storage';

const log = createLogger('KeptReplies');

export interface ModelReply {
  text: string;
  finishReason?: string;
  outputTokens?: number;
}

export interface KeptReplies {
  /** The answer to this question: the one of before, or a new one, which is kept. */
  reply(question: readonly unknown[], ask: () => Promise<ModelReply>): Promise<ModelReply>;
  /** After the lesson is finished, or when these answers are the reason that it is not. */
  forget(): Promise<void>;
}

// Everything on a page gets a new random name in each attempt, and the narration is
// asked with these names. They count by their order, and in an answer of before they
// are put in place of the old ones.
const RANDOM_NAMES = /[a-z]+_[A-Za-z0-9_-]{8}(?![A-Za-z0-9_-])/g;

function sign(question: readonly unknown[]): { key: string; names: string[] } {
  const names = new Map<string, number>();
  const byOrder = (name: string) => {
    if (!names.has(name)) names.set(name, names.size);
    return `#${names.get(name)}`;
  };
  const words = JSON.stringify(question, (_field, value) =>
    typeof value === 'string' ? value.replace(RANDOM_NAMES, byOrder) : value,
  );
  return { key: createHash('sha256').update(words).digest('hex'), names: [...names.keys()] };
}

export function keptRepliesFile(jobId: string): string {
  return path.join(CLASSROOM_JOBS_DIR, `${jobId}.replies.jsonl`);
}

type Kept = ModelReply & { key: string; names: string[] };

export async function openKeptReplies(jobId: string): Promise<KeptReplies> {
  const file = keptRepliesFile(jobId);
  const before = new Map<string, Kept[]>();
  for (const line of (await fs.readFile(file, 'utf8').catch(() => '')).split('\n')) {
    try {
      const kept = JSON.parse(line) as Kept;
      before.set(kept.key, [...(before.get(kept.key) ?? []), kept]);
    } catch {
      // An empty line, or one that was not written to its end.
    }
  }
  return {
    async reply(question, ask) {
      const { key, names } = sign(question);
      const kept = before.get(key)?.shift();
      if (kept) {
        const { text, finishReason, outputTokens } = kept;
        const now = new Map(kept.names.map((name, index) => [name, names[index]]));
        return { text: text.replace(RANDOM_NAMES, (name) => now.get(name) ?? name), finishReason, outputTokens };
      }
      const answer = await ask();
      if (answer.text.trim()) {
        await withClassroomJobWrite(jobId, () =>
          fs.appendFile(file, `\n${JSON.stringify({ key, names, ...answer } satisfies Kept)}`),
        ).catch((error) => {
          if ((error as Error)?.name === 'AbortError') throw error;
          log.warn('An answer for this lesson could not be kept', error);
        });
      }
      return answer;
    },
    async forget() {
      before.clear();
      await fs.rm(file, { force: true, maxRetries: 5, retryDelay: 200 }).catch((error) => log.warn('Kept answers are left behind', error));
    },
  };
}

/** Whether a lesson stopped for a reason that lies outside of what the model wrote. */
export function stoppedFromOutside(error: unknown): boolean {
  return (
    APICallError.isInstance(error) ||
    RetryError.isInstance(error) ||
    (error as Error)?.name === 'AbortError' ||
    typeof (error as NodeJS.ErrnoException)?.errno === 'number'
  );
}
