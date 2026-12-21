/** Step-level recovery for the Host's own DeepSeek routes.
 *
 * The official llm-retry plugin retries one failed model step inside the
 * running task (the agent loop's request-error extension point). It honours
 * the provider's Retry-After up to `maxDelayMs`, records each retry durably
 * in the session before waiting, and stops at once on Stop. Without it a
 * single 429/503/timeout ended the whole Host task.
 *
 * Only the account and API-key routes use this policy. Custom routes served
 * by the frozen loopback endpoint (`dsexec_` models) keep `maxRetries: 0`:
 * that endpoint already retries before any output (integration/
 * model_failures.py), and stacking both would multiply the attempts.
 */
export const STEP_RETRY_POLICY = Object.freeze({
  mode: 'normal',
  maxRetries: 3,
  // RATE_LIMIT, SERVER, TIMEOUT, TRANSPORT and an empty response: failures
  // that a later attempt can succeed at. Quota, sign-in and invalid requests
  // are never retried here.
  retryableCodes: Object.freeze(['EMPTY_RESPONSE', 'RATE_LIMIT', 'SERVER', 'TIMEOUT', 'TRANSPORT']),
  backoff: Object.freeze({ initialDelayMs: 1000, maxDelayMs: 20000, jitterRatio: 0.2 }),
});

/** A mutable copy for a provider registration (configs are validated, not frozen). */
export function stepRetryPolicy() {
  return { ...STEP_RETRY_POLICY, retryableCodes: [...STEP_RETRY_POLICY.retryableCodes],
    backoff: { ...STEP_RETRY_POLICY.backoff } };
}
