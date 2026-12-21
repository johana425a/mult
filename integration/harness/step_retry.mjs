/** Step-level recovery for the Host's own DeepSeek routes.
 *
 * The official llm-retry plugin retries one failed model step inside the
 * running task (the agent loop's request-error extension point). It honours
 * the provider's Retry-After up to `maxDelayMs`, records each retry durably
 * in the session before waiting, and stops at once on Stop. Without it a
 * single 429/503/timeout ended the whole Host task.
 *
 * The plugin executes every registered provider's policy, and a provider
 * without one defaults to five retries. So each route states its policy
 * explicitly: only the account and API-key routes retry a step. Every other
 * route (custom workspace models, `dsexec_` models on the frozen loopback
 * endpoint, legacy direct endpoints) uses `maxRetries: 0`: the Python side
 * already retries before any output (integration/model_failures.py), and a
 * step retry there would multiply attempts or replay a partially delivered
 * stream.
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

/** The only provider routes that retry a failed step inside the Host. */
export const STEP_RETRY_ROUTES = Object.freeze(['deepseek-account', 'deepseek-official']);

/** A mutable copy for a provider registration (configs are validated, not frozen). */
export function stepRetryPolicy() {
  return { ...STEP_RETRY_POLICY, retryableCodes: [...STEP_RETRY_POLICY.retryableCodes],
    backoff: { ...STEP_RETRY_POLICY.backoff } };
}

/** An explicit "never retry a step" policy (the plugin's default would be 5). */
export function noStepRetryPolicy() {
  return { mode: 'normal', maxRetries: 0 };
}

/** The policy a provider route registers with. */
export function routeRetryPolicy(provider) {
  return STEP_RETRY_ROUTES.includes(provider) ? stepRetryPolicy() : noStepRetryPolicy();
}

/** Load the official step-retry plugin. A missing or broken package must not
 * stop the Host from starting: it then runs without step retry (the Python
 * side still recovers failed turns) and says so once in the log. */
export async function loadStepRetryPlugin({ load = () => import('@deepseek-ai/dsh-llm-retry'), logger = console } = {}) {
  try {
    const plugin = await load();
    if (typeof plugin?.apply !== 'function') throw Object.assign(new Error('dsh-llm-retry has no apply()'), { code: 'STEP_RETRY_INVALID' });
    return plugin;
  } catch (cause) {
    logger?.warn?.(`[deepsteam] step retry unavailable; continuing without it (${cause?.code || cause?.message || 'unknown'})`);
    return null;
  }
}
