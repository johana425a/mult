const BASE_DELAY_MS = 250;
const MAX_DELAY_MS = 8_000;
const IDLE_ATTEMPT_LIMIT = 5;
/** A queued start/reply must survive a backend restart (~30 s of backoff)
 *  instead of failing the learner's message after ~8 s. */
const PENDING_ATTEMPT_LIMIT = 8;

export function reconnectDelay(
  attempt: number,
  random: () => number = Math.random,
): number {
  const exponential = Math.min(
    MAX_DELAY_MS,
    BASE_DELAY_MS * 2 ** Math.max(0, attempt),
  );
  const jitter = 0.8 + Math.min(1, Math.max(0, random())) * 0.4;
  return Math.round(exponential * jitter);
}

export function shouldReconnect(input: {
  attempt: number;
  activeTurnId: string | null;
  pageVisible: boolean;
  /** Durable commands (start_turn, replies) still waiting to be delivered. */
  pendingCommands?: number;
}): boolean {
  const pending = (input.pendingCommands ?? 0) > 0;
  if (!input.pageVisible && !input.activeTurnId && !pending) return false;
  if (input.activeTurnId) return true;
  return input.attempt < (pending ? PENDING_ATTEMPT_LIMIT : IDLE_ATTEMPT_LIMIT);
}
