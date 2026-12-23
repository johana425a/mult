/** Public diagnostics retain actionable detail, never credentials or raw headers. */
import { randomUUID } from 'node:crypto';

export function safeMessage(value) {
  return String(value ?? 'Execution did not complete.')
    .replace(/Bearer\s+[^\s"']+/gi, 'Bearer [redacted]')
    .replace(/((?:api[_-]?key|authorization|password|secret|token)\s*[:=]\s*)[^\s,;}]+/gi, '$1[redacted]')
    .replace(/\b(?:sk-|dsexec_)[A-Za-z0-9_-]{12,}\b/g, '[credential-reference]')
    .slice(0, 2400);
}

// Failures that a later attempt can succeed at with the same request. The
// native turn runtime decides how often to retry; this only labels them.
const TRANSIENT_CODES = new Set(['ECONNRESET', 'ETIMEDOUT', 'ECONNREFUSED', 'EPIPE', 'UND_ERR_SOCKET',
  'UND_ERR_CONNECT_TIMEOUT', 'UND_ERR_HEADERS_TIMEOUT', 'UND_ERR_BODY_TIMEOUT', 'MODEL_OVERLOADED',
  'model_connection_interrupted', 'execution_connection_interrupted']);

export function executionError(cause, phase = 'execution', traceId = randomUUID()) {
  const inner = cause?.failure ?? cause?.error ?? cause ?? {};
  const code = /^[A-Za-z0-9_.:-]{1,100}$/.test(inner.code ?? '') ? inner.code : 'EXECUTION_FAILED';
  // The library's own words for it name the route, which says nothing to a reader.
  const message = code === 'EMPTY_RESPONSE' ? 'The model sent back an empty answer. Try again, or choose another model.' : inner.message ?? String(cause);
  return { code, phase, message: safeMessage(message), trace_id: traceId,
    retryable: inner.retryable === true || TRANSIENT_CODES.has(code)
      || code === 'SERVER' && /HTTP (408|429|500|502|503|504)\b/.test(inner.message || ''),
    ...(Number.isInteger(inner.exit_code) ? { exit_code: inner.exit_code } : {}) };
}

export function reasoningDeclaration(route) {
  // The loopback execution adapter already freezes the exact provider settings.
  // Advertise that exact effort to Harness; opaque dsexec model ids have no
  // upstream catalog entry from which pi-ai could infer reasoning support.
  const effort = route?.resolved_model?.reasoning_effort;
  const normalized = ({ none: 'off', minimal: 'minimal', low: 'low', medium: 'medium', high: 'high',
    xhigh: 'xhigh', max: 'xhigh' })[effort] ?? effort;
  const levels = new Set(['off', 'minimal', 'low', 'medium', 'high', 'xhigh']);
  if (!effort || normalized === 'off' || effort === 'adaptive') return { reasoningEfforts: false };
  if (!levels.has(normalized)) throw Object.assign(new Error(`Unsupported reasoning effort: ${effort}`), { code: 'UNSUPPORTED_REASONING_EFFORT' });
  // Only advertise the selected level. A null mapping passes pi-ai's own
  // loose config path but fails Harness profile validation on the next load.
  return { reasoningEfforts: { [normalized]: effort } };
}

export function harnessReasoning(route) {
  const value = route?.resolved_model?.reasoning_effort;
  if (['deepseek-account', 'deepseek-official'].includes(route?.provider)) {
    return value === 'none' ? 'off' : value;
  }
  // Pi-ai does not accept even "off" when the exact route was registered
  // without reasoning levels. The frozen execution endpoint owns those flags.
  if (['none', 'off', 'adaptive'].includes(value)) return undefined;
  return value === 'max' ? 'xhigh' : value;
}
