import { APICallError, RetryError } from 'ai';
import { apiError, type ApiErrorCode } from '@/lib/server/api-response';

const HTTP_ERROR_MIN = 400;
const HTTP_ERROR_MAX = 599;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function toHttpErrorStatus(value: unknown): number | undefined {
  const parsed =
    typeof value === 'number'
      ? value
      : typeof value === 'string'
        ? Number.parseInt(value, 10)
        : Number.NaN;

  return Number.isInteger(parsed) && parsed >= HTTP_ERROR_MIN && parsed <= HTTP_ERROR_MAX
    ? parsed
    : undefined;
}

/** The provider's HTTP error status carried by an AI SDK (or similar) error, if any. */
export function upstreamHttpStatus(error: unknown): number | undefined {
  return statusFromError(error);
}

function statusFromError(error: unknown, seen = new Set<unknown>()): number | undefined {
  if (!error || seen.has(error)) return undefined;
  seen.add(error);

  if (APICallError.isInstance(error)) {
    return toHttpErrorStatus(error.statusCode);
  }

  if (RetryError.isInstance(error)) {
    return (
      statusFromError(error.lastError, seen) ??
      error.errors
        .map((nested) => statusFromError(nested, seen))
        .find((status): status is number => status !== undefined)
    );
  }

  if (!isRecord(error)) return undefined;

  const status = toHttpErrorStatus(error.statusCode ?? error.status ?? error.status_code);
  if (status !== undefined) return status;

  return statusFromError(error.cause, seen) ?? statusFromError(error.lastError, seen);
}

function messageForStatus(status: number): string {
  if (status === 401 || status === 403) {
    return 'Upstream authentication or authorization failed.';
  }
  if (status === 404) return 'Upstream endpoint not found.';
  if (status === 429) return 'Upstream rate limit reached. Please try again shortly.';
  if (status >= 500) return 'Upstream model provider is temporarily unavailable. Please try again.';
  return 'Upstream provider rejected the request.';
}

/*
 * DeepSteam r9: classroom input and capacity refusals (unverified image input,
 * unknown context window, a complete source that the selected model cannot
 * hold, an output-limit stop) are actionable, not transient. They keep their
 * own code and explanation instead of becoming "please try again".
 */
const CLASSROOM_FAILURES: ReadonlyArray<{ code: ApiErrorCode; status: number }> = [
  { code: 'model_image_unverified', status: 409 },
  { code: 'model_context_unavailable', status: 409 },
  { code: 'SOURCE_CONTEXT_LIMIT', status: 413 },
  { code: 'OUTPUT_LIMIT', status: 422 },
];

function classroomFailure(
  error: unknown,
  seen = new Set<unknown>(),
): { code: ApiErrorCode; status: number; message: string } | undefined {
  if (!error || seen.has(error) || !isRecord(error)) return undefined;
  seen.add(error);
  const message = typeof error.message === 'string' ? error.message : '';
  for (const failure of CLASSROOM_FAILURES) {
    const prefix = `${failure.code}:`;
    if (error.code === failure.code || message.startsWith(prefix)) {
      const explanation = (
        message.startsWith(prefix) ? message.slice(prefix.length) : message
      ).trim();
      return { ...failure, message: explanation || failure.code };
    }
  }
  return classroomFailure(error.cause, seen);
}

/**
 * Preserve a provider's HTTP semantics for client retry classification without
 * exposing provider response bodies, URLs, or credential-adjacent details.
 */
export function llmApiError(error: unknown) {
  const classroom = classroomFailure(error);
  if (classroom) return apiError(classroom.code, classroom.status, classroom.message);

  const status = statusFromError(error);
  if (status === undefined) {
    return apiError('INTERNAL_ERROR', 500, 'Scene generation failed. Please try again.');
  }

  return apiError(
    status === 429 ? 'RATE_LIMITED' : 'UPSTREAM_ERROR',
    status,
    messageForStatus(status),
  );
}
