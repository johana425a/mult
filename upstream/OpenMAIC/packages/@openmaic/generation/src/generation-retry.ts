export interface GenerationRetryEvent {
  label: string;
  attempt: number;
  maxAttempts: number;
  nextDelayMs: number;
  reason: string;
  /** The service counts the requests and takes no more of them for now. */
  limited: boolean;
}

/** The pauses before each new attempt, in milliseconds: after a failure, and after a refused rate. */
export interface GenerationWaits {
  failed: readonly number[];
  limited: readonly number[];
}

/**
 * DeepSteam (ADR 0059): a lesson is written while nobody waits in front of it, and
 * a lesson that gives up loses many pages. Services count requests per minute, and a
 * router or an overloaded service needs a minute or two to come back.
 */
export const LESSON_WAITS: GenerationWaits = {
  failed: [1000, 2000, 4000, 8000, 16000, 30000, 60000],
  limited: [8000, 25000, 30000, 60000, 60000],
};
/** The longest pause that a service may ask for. */
const LONGEST_ASKED_MS = 10 * 60_000;

export interface GenerationRetryOptions<T> {
  label: string;
  maxRetries?: number;
  baseDelayMs?: number;
  maxDelayMs?: number;
  /** Pauses that replace `maxRetries`, `baseDelayMs` and `maxDelayMs`. */
  waits?: GenerationWaits;
  signal?: AbortSignal;
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
  random?: () => number;
  shouldRetryResult?: (result: T) => boolean;
  onRetry?: (event: GenerationRetryEvent) => Promise<void> | void;
}

const DEFAULT_MAX_RETRIES = 5;
const DEFAULT_BASE_DELAY_MS = 1000;
const DEFAULT_MAX_DELAY_MS = 16000;
const RETRYABLE_STATUS_CODES = new Set([408, 409, 425, 429]);
const NON_RETRYABLE_STATUS_CODES = new Set([400, 401, 403, 404, 422]);

const defaultSleep = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }

    const onAbort = () => {
      clearTimeout(timeoutId);
      signal?.removeEventListener('abort', onAbort);
      reject(new DOMException('Aborted', 'AbortError'));
    };

    const timeoutId = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);

    signal?.addEventListener('abort', onAbort, { once: true });
  });

function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) {
    throw new DOMException('Aborted', 'AbortError');
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

/**
 * Detect cancellation consistently across browser, Node, and test runtimes.
 * Some runtimes expose AbortError as a DOMException, while others use a plain
 * Error-shaped value, so relying on one prototype is not sufficient.
 */
export function isAbortError(error: unknown): boolean {
  if (error instanceof Error && error.name === 'AbortError') return true;

  if (
    typeof DOMException !== 'undefined' &&
    error instanceof DOMException &&
    error.name === 'AbortError'
  ) {
    return true;
  }

  return isRecord(error) && stringField(error, 'name') === 'AbortError';
}

function stringField(record: Record<string, unknown>, key: string): string | undefined {
  const value = record[key];
  return typeof value === 'string' ? value : undefined;
}

function booleanField(record: Record<string, unknown>, key: string): boolean | undefined {
  const value = record[key];
  return typeof value === 'boolean' ? value : undefined;
}

function statusCodeFrom(value: unknown): number | undefined {
  if (!isRecord(value)) return undefined;

  for (const key of ['statusCode', 'status', 'status_code']) {
    const raw = value[key];
    if (typeof raw === 'number' && Number.isFinite(raw)) return raw;
    if (typeof raw === 'string') {
      const parsed = Number.parseInt(raw, 10);
      if (Number.isFinite(parsed)) return parsed;
    }
  }

  return undefined;
}

function messageFrom(value: unknown): string {
  if (value instanceof Error) return value.message;
  if (!isRecord(value)) return String(value);
  const message = stringField(value, 'message') ?? stringField(value, 'statusText');
  return message ?? '';
}

function retryableByMessage(value: unknown): boolean {
  const message = messageFrom(value);
  return /rate limit|too many requests|timeout|timed out|fetch failed|network|ECONNRESET|ECONNREFUSED|ECONNABORTED|ETIMEDOUT|ENOTFOUND|EPIPE|socket hang up/i.test(
    message,
  );
}

function unwrapErrors(value: unknown): unknown[] {
  if (!isRecord(value)) return [];

  const nested: unknown[] = [];
  if ('lastError' in value) nested.push(value.lastError);
  if ('cause' in value) nested.push(value.cause);

  const errors = value.errors;
  if (Array.isArray(errors)) nested.push(...errors);

  return nested;
}

interface StatedFailure {
  status?: number;
  retryable?: boolean;
  waitMs?: number;
}

/**
 * DeepSteam's gateway names each failure (integration/model_failures.py): an empty
 * account answers with 429 like a passing limit, and only the name tells them apart.
 */
function statedFailure(error: unknown, seen = new Set<unknown>()): StatedFailure | undefined {
  if (!isRecord(error) || seen.has(error)) return undefined;
  seen.add(error);
  const body = stringField(error, 'responseBody');
  if (body) {
    try {
      const said = (JSON.parse(body) as { error?: unknown }).error;
      if (isRecord(said) && booleanField(said, 'retryable') !== undefined) {
        const wait = said.retry_after_ms;
        return {
          status: statusCodeFrom(said),
          retryable: booleanField(said, 'retryable'),
          ...(typeof wait === 'number' && wait > 0 ? { waitMs: wait } : {}),
        };
      }
    } catch {
      // Not an answer of the gateway.
    }
  }
  for (const nested of unwrapErrors(error)) {
    const said = statedFailure(nested, seen);
    if (said) return said;
  }
  return undefined;
}

export function isRetryableGenerationError(error: unknown, seen = new Set<unknown>()): boolean {
  if (!error || seen.has(error)) return false;
  seen.add(error);

  if (isAbortError(error)) return false;

  const said = statedFailure(error);
  if (said) return said.retryable === true && (said.waitMs ?? 0) <= LONGEST_ASKED_MS;

  if (isRecord(error)) {
    const explicitRetryable = booleanField(error, 'isRetryable');
    if (explicitRetryable !== undefined) return explicitRetryable;
  }

  const statusCode = statusCodeFrom(error);
  if (statusCode !== undefined) {
    if (RETRYABLE_STATUS_CODES.has(statusCode) || statusCode >= 500) return true;
    if (NON_RETRYABLE_STATUS_CODES.has(statusCode) || (statusCode >= 400 && statusCode < 500)) {
      return false;
    }
  }

  const nested = unwrapErrors(error);
  if (nested.length > 0) {
    return nested.some((nestedError) => isRetryableGenerationError(nestedError, seen));
  }

  if (isRecord(error) && stringField(error, 'name') === 'TimeoutError') return true;
  if (error instanceof Error && error.name === 'TimeoutError') return true;

  return retryableByMessage(error);
}

function retryReason(error: unknown): string {
  const statusCode = statusCodeFrom(error);
  if (statusCode !== undefined) return `HTTP ${statusCode}`;
  const message = messageFrom(error).trim();
  return message || 'retryable error';
}

function retryDelayMs(
  attempt: number,
  baseDelayMs: number,
  maxDelayMs: number,
  random: () => number,
): number {
  const exponentialDelay = Math.min(maxDelayMs, baseDelayMs * 2 ** Math.max(0, attempt - 1));
  const jitter = Math.floor(exponentialDelay * Math.max(0, Math.min(random(), 1)) * 0.2);
  return Math.min(maxDelayMs, exponentialDelay + jitter);
}

export async function withGenerationRetry<T>(
  operation: (attempt: number) => Promise<T>,
  options: GenerationRetryOptions<T>,
): Promise<T> {
  const maxRetries = options.waits
    ? Math.max(options.waits.failed.length, options.waits.limited.length)
    : (options.maxRetries ?? DEFAULT_MAX_RETRIES);
  const maxAttempts = maxRetries + 1;
  const baseDelayMs = options.baseDelayMs ?? DEFAULT_BASE_DELAY_MS;
  const maxDelayMs = options.maxDelayMs ?? DEFAULT_MAX_DELAY_MS;
  const sleep = options.sleep ?? defaultSleep;
  const random = options.random ?? Math.random;

  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    throwIfAborted(options.signal);

    try {
      const result = await operation(attempt);
      throwIfAborted(options.signal);

      if (!options.shouldRetryResult?.(result) || attempt >= maxAttempts) {
        return result;
      }

      const nextDelayMs = retryDelayMs(attempt, baseDelayMs, maxDelayMs, random);
      await options.onRetry?.({
        label: options.label,
        attempt,
        maxAttempts,
        nextDelayMs,
        reason: 'empty result',
        limited: false,
      });
      throwIfAborted(options.signal);
      await sleep(nextDelayMs, options.signal);
    } catch (error) {
      if (isAbortError(error)) {
        throw error;
      }

      throwIfAborted(options.signal);

      const said = statedFailure(error);
      const limited = (said?.status ?? statusCodeFrom(error)) === 429;
      const waits = options.waits?.[limited ? 'limited' : 'failed'];
      const lastAttempt = waits ? waits.length + 1 : maxAttempts;
      if (attempt >= lastAttempt || !isRetryableGenerationError(error)) {
        throw error;
      }

      // Nobody is served sooner than the service says.
      const nextDelayMs = Math.max(
        said?.waitMs ?? 0,
        waits
          ? retryDelayMs(1, waits[attempt - 1], waits[attempt - 1] * 1.2, random)
          : retryDelayMs(attempt, baseDelayMs, maxDelayMs, random),
      );
      await options.onRetry?.({
        label: options.label,
        attempt,
        maxAttempts: lastAttempt,
        nextDelayMs,
        reason: retryReason(error),
        limited,
      });
      throwIfAborted(options.signal);
      await sleep(nextDelayMs, options.signal);
    }
  }

  throw new Error(`Generation retry loop exhausted for ${options.label}`);
}
