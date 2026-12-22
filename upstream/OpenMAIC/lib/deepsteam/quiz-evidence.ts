// DeepSteam 2026-12-22 (ADR 0021): the browser side of classroom evidence.
// A graded quiz is kept in a small outbox until the classroom service says it
// was recorded (or can never be), so a closed window or a stopped service does
// not lose the learner's answers.
import type { QuestionResult } from '@/lib/quiz/grading';

export interface QuizEvidenceInput {
  classroomId: string;
  sceneId: string;
  attemptId: string;
  answers: Record<string, string | string[]>;
  results: QuestionResult[];
}

interface Pending extends Omit<QuizEvidenceInput, 'results'> {
  results: { questionId: string; earned: number; aiComment?: string }[];
  answeredAt: number;
}

const OUTBOX_KEY = 'deepsteam.quiz-evidence.v1';
const MAX_PENDING = 50;

export interface EvidenceDeps {
  storage?: Pick<Storage, 'getItem' | 'setItem'>;
  fetch?: typeof fetch;
  now?: () => number;
}

function read(storage: EvidenceDeps['storage']): Pending[] {
  try {
    const value = JSON.parse(storage?.getItem(OUTBOX_KEY) || '[]');
    return Array.isArray(value) ? value : [];
  } catch {
    return [];
  }
}

function write(storage: EvidenceDeps['storage'], items: Pending[]) {
  try {
    storage?.setItem(OUTBOX_KEY, JSON.stringify(items.slice(-MAX_PENDING)));
  } catch {
    // Storage full or blocked: the report is sent once and not kept.
  }
}

const key = (item: Pick<Pending, 'classroomId' | 'sceneId' | 'attemptId'>) =>
  `${item.classroomId}\n${item.sceneId}\n${item.attemptId}`;

function defaults(deps: EvidenceDeps) {
  return {
    storage: deps.storage ?? (typeof window !== 'undefined' ? window.localStorage : undefined),
    fetch: deps.fetch ?? fetch,
    now: deps.now ?? (() => Date.now() / 1000),
  };
}

/** Send every kept report once. Returns how many are still waiting. */
export async function flushQuizEvidence(deps: EvidenceDeps = {}): Promise<number> {
  const { storage, fetch: send } = defaults(deps);
  const pending = read(storage);
  const keep: Pending[] = [];
  for (const item of pending) {
    let done = false;
    try {
      const response = await send('/api/deepsteam/quiz-evidence', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(item),
      });
      // 2xx: recorded or never recordable here. 4xx: never acceptable. Keep 5xx.
      done = response.status < 500;
    } catch {
      done = false;
    }
    if (!done) keep.push(item);
  }
  // Reports added while sending are kept too.
  const added = read(storage).filter((item) => !pending.some((sent) => key(sent) === key(item)));
  write(storage, [...keep, ...added]);
  return keep.length + added.length;
}

/** Keep one graded quiz and try to send it now. */
export async function reportQuizEvidence(
  input: QuizEvidenceInput,
  deps: EvidenceDeps = {},
): Promise<number> {
  const { storage, now } = defaults(deps);
  const item: Pending = {
    classroomId: input.classroomId,
    sceneId: input.sceneId,
    attemptId: input.attemptId,
    answers: input.answers,
    results: input.results.map((result) => ({
      questionId: result.questionId,
      earned: result.earned,
      ...(result.aiComment ? { aiComment: result.aiComment } : {}),
    })),
    answeredAt: now(),
  };
  write(storage, [...read(storage).filter((existing) => key(existing) !== key(item)), item]);
  return flushQuizEvidence(deps);
}
