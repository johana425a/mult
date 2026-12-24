/** Compose official Cordis, account PKCE, LLM adapters, tools, agent loop and durable sessions. */
import { AsyncLocalStorage } from 'node:async_hooks';
import { Context } from '@deepseek-ai/cordis';
import LlmRuntime from '@deepseek-ai/dsh-llm';
import * as PiAi from '@deepseek-ai/dsh-llm-pi-ai';
import AccountPlatform from '@deepseek-ai/dsh-deepseek-account-platform';
import * as AccountLlm from '@deepseek-ai/dsh-llm-deepseek-account';
import * as ApiKeyLlm from '@deepseek-ai/dsh-llm-deepseek-api-key';
import WebServer from '@deepseek-ai/dsh-host-webserver';
import Authorization from '@deepseek-ai/dsh-authorization';
import AttachmentLocal from '@deepseek-ai/dsh-attachment-local';
import AgentRegistry from '@deepseek-ai/dsh-agent';
import AgentLoop from '@deepseek-ai/dsh-agent-loop';
import SessionStore from '@deepseek-ai/dsh-session';
import SessionProjection from '@deepseek-ai/dsh-session-projection';
import SessionJsonl from '@deepseek-ai/dsh-session-persistence-jsonl';
import SystemPrompt from '@deepseek-ai/dsh-system-prompt';
import Tools from '@deepseek-ai/dsh-tools';
import { join } from 'node:path';
import { DeepSteamCredentials, requestCredential } from './credentials.mjs';
import { createWorkspaceAdapter } from './workspaces.mjs';
import { createExecutionTasks } from './execution_tasks.mjs';
import { createInteractionSurfaces } from './interaction_surfaces.mjs';
import { checkedDeepSeekStream } from './protocol.mjs';
import { connectionName, modelSeats, seatedStream } from './model_seats.mjs';
import { loadStepRetryPlugin, routeRetryPolicy } from './step_retry.mjs';
import { fileJobStore } from './workspace_jobs.mjs';
import { installQuestionLast } from './question_last.mjs';
import { installRepeatedSteps } from './repeated_steps.mjs';
import { installToolTimeLimits } from './tool_time_limits.mjs';
import { putConversationsInPlace } from './session_folders.mjs';

export const COMMIT = 'd743267388641bc76f17c45ce8b4c231aed1d32c';
export const TOOL_DESCRIPTIONS = Object.freeze({});
const PERSONA = 'You are DeepSteam. Complete tasks using the user\'s selected model and tools.';

export const deepSeekConnection = provider => provider === 'deepseek-account' ? 'https://account.deepseek.com'
  : connectionName('https://api.deepseek.com', requestCredential.getStore()?.apiKey);

/** Create only this application profile. No global .dsh state or ambient cloud keys are read. */
export async function createHost(options) {
  const { seats = modelSeats() } = options;
  const ctx = new Context();
  await ctx.plugin(DeepSteamCredentials, { python: options.python, helper: options.credentialHelper, path: join(options.profile, 'credentials.dpapi') });
  await ctx.plugin(Authorization);
  await ctx.plugin(LlmRuntime);
  await ctx.plugin(AttachmentLocal, { dshHome: options.profile });
  await ctx.plugin(WebServer, { host: '127.0.0.1', port: options.port, compression: 'none' });
  await ctx.plugin(AccountPlatform, { desktopPlatform: 'win32', requestTimeoutMs: 30000, balanceTimeoutMs: 10000 });
  // The pinned account plugin already cancels running Agents. Also revoke
  // their account's standalone completions, probes and web requests (#1966a5e2).
  let account = new AbortController();
  ctx.on('deepseek-account/signed-out', () => {
    const revoked = account;
    account = new AbortController();
    revoked.abort(Object.assign(new Error('DeepSeek account signed out.'), {code:'ACCOUNT_SIGN_IN_REQUIRED'}));
  });
  const requestSignal = (route, signal) => route === 'account'
    ? (signal ? AbortSignal.any([signal, account.signal]) : account.signal) : signal;
  ctx.on('llm/stream', (request, next) => {
    if (!['deepseek-account','deepseek-official'].includes(request.provider)) return next();
    // The request starts once it has a seat, still with the credential of its own caller.
    const asCaller = AsyncLocalStorage.snapshot();
    return seatedStream(seats, deepSeekConnection(request.provider), { priority: 'now', ...requestCredential.getStore()?.work, model: request.model, signal: request.signal },
      () => asCaller(() => checkedDeepSeekStream(next(), request.signal)));
  });
  // A rate limit, an overloaded server or a timeout retries the one failed
  // step (honouring Retry-After) instead of ending the whole task.
  await ctx.plugin(AccountLlm, { reasoningEffort: 'high', retryPolicy: routeRetryPolicy('deepseek-account') });
  await ctx.plugin(ApiKeyLlm, { apiKeyEnv: 'DEEPSTEAM_REQUEST_KEY', reasoningEffort: 'high', retryPolicy: routeRetryPolicy('deepseek-official') });
  const providerInputs = {};
  let piProviders = PiAi.Config({ providers: providerInputs }).providers.get();
  // A single official pi-ai plugin owns its catalog; route additions use its
  // supported volatile-update path instead of mounting duplicate catalogs.
  const dynamicPiAi = child => PiAi.apply(child, { providers: { get: () => piProviders } });
  dynamicPiAi.inject = PiAi.inject;
  await ctx.plugin(dynamicPiAi);
  const configureWorkspaceProvider = (provider, profile) => {
    // Config.get() returns resolved reactive config, not raw input. Feeding
    // that object back through Config corrupts the nested union schemas when
    // the second workspace/model is registered.
    // Every pi-ai route states its step-retry policy; one left unset would
    // default to five retries once the retry plugin is mounted.
    const input = { ...structuredClone(profile), retryPolicy: routeRetryPolicy(provider) };
    const nextInputs = { ...providerInputs, [provider]: input };
    const next = PiAi.Config({ providers: nextInputs }).providers.get();
    providerInputs[provider] = structuredClone(input);
    piProviders = next; ctx.emit('loader/volatile-update');
  };
  await ctx.plugin(SessionStore);
  await ctx.plugin(SessionProjection);
  // The store refuses to start over one conversation in the wrong folder (ADR 0108).
  await putConversationsInPlace(options.sessions);
  await ctx.plugin(SessionJsonl, { root: options.sessions, compression: 'none' });
  await ctx.plugin(SystemPrompt, { personaPrefix: PERSONA });
  await ctx.plugin(Tools, { mode: 'native' });
  await ctx.plugin(AgentRegistry);
  await ctx.plugin(AgentLoop, { agents: [] });
  installQuestionLast(ctx);
  installRepeatedSteps(ctx);
  installToolTimeLimits(ctx);
  // Executes each provider's retryPolicy on the agent's failed-step hook.
  // Without this plugin the policies above were inert. It is optional: if
  // the package is absent or fails to mount, the Host starts without step
  // retry and the Python side still recovers a failed turn.
  const LlmRetry = await loadStepRetryPlugin({ logger: ctx.logger ?? console });
  if (LlmRetry) {
    try { await ctx.plugin(LlmRetry); }
    catch (cause) { (ctx.logger ?? console).warn?.(`[deepsteam] step retry not mounted; continuing without it (${cause?.message ?? cause})`); }
  }
  // The background-job list outlives an app restart (read by workspaces.mjs
  // as options.jobStore; only sanitised rows, never commands or output).
  const jobStore = options.jobStore ?? fileJobStore(join(options.profile, 'workspace-jobs.json'));
  const workspaces = await createWorkspaceAdapter(ctx, { ...options, configureWorkspaceProvider, jobStore });
  const interactions = await createInteractionSurfaces(ctx, { ...options, workspaces, requestSignal });
  const tasks = await createExecutionTasks({ profile: options.profile, workspaces, interactions });
  ctx.effect(() => () => tasks.close());
  return { ctx, workspaces, tasks, interactions, requestSignal };
}
