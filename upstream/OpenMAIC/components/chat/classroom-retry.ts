/**
 * DeepSteam: when a classroom dialogue request may be retried once, silently.
 *
 * The classroom never shows a learner raw transport text (see
 * `learnerChatErrorMessage`). A failure that is likely to pass on its own — a
 * dropped connection, a busy or restarting service — is retried exactly once
 * before the calm "interrupted" line appears, and only when nothing of the
 * failed attempt reached the screen, so a partial reply is never repeated or
 * replaced. Dependency-free so `node --test` can load it
 * (tests/classroom-retry.test.mjs).
 */

/** Delay before the one silent retry: long enough for a restarting service. */
export const CLASSROOM_RETRY_DELAY_MS = 1_200;

const PERMANENT_WORDS =
  /unauthori[sz]ed|forbidden|api[ _-]?key|quota|balance|billing|invalid|not configured|whiteboard/i;

/**
 * Is this failure worth one silent retry? `learnerFacing` is true when the
 * message was written for the learner (it explains a change they must act on).
 */
export function classroomFailureRetryable(error: unknown, learnerFacing = false): boolean {
  if (learnerFacing) return false;
  if (
    error &&
    typeof error === 'object' &&
    (error as { name?: unknown }).name === 'AbortError'
  ) {
    return false;
  }
  const message =
    error && typeof error === 'object' && typeof (error as { message?: unknown }).message === 'string'
      ? (error as { message: string }).message
      : typeof error === 'string'
        ? error
        : '';
  const status = /\b(?:failed|status)[:\s]+(\d{3})\b/i.exec(message)?.[1];
  if (status) {
    const code = Number(status);
    return code === 408 || code === 425 || code === 429 || code >= 500;
  }
  return !PERMANENT_WORDS.test(message);
}

interface ProgressSession {
  messages?: readonly { id?: unknown; parts?: readonly unknown[] }[];
  toolCalls?: readonly unknown[];
  status?: unknown;
}

/** What a request has put on screen so far; a change means "keep it, don't retry". */
export function classroomProgressMark(session: ProgressSession | null | undefined): string {
  if (!session) return '';
  const messages = session.messages ?? [];
  const last = messages[messages.length - 1];
  let lastSize = 0;
  try {
    lastSize = JSON.stringify(last?.parts ?? []).length;
  } catch {
    lastSize = -1;
  }
  return `${messages.length}:${String(last?.id ?? '')}:${lastSize}:${session.toolCalls?.length ?? 0}:${String(session.status ?? '')}`;
}

export interface ClassroomRetryInput {
  retryable: boolean;
  /** The server accepted the request (its stream started). */
  accepted: boolean;
  /** Progress marks before the attempt and at the failure. */
  before: string;
  after: string;
  /** This request was stopped or replaced by a newer one. */
  superseded: boolean;
  online: boolean;
  /** Retries already made for this request. */
  attempts: number;
}

export function shouldRetryClassroomRequest(input: ClassroomRetryInput): boolean {
  return (
    input.retryable &&
    !input.accepted &&
    input.before === input.after &&
    !input.superseded &&
    input.online &&
    input.attempts < 1
  );
}
