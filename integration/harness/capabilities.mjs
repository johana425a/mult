/** Lazy model-facing surfaces over official, pinned Harness plugins. */
import SessionQuery from '@deepseek-ai/dsh-session-query';
import Subagents from '@deepseek-ai/dsh-subagent';
import * as Spawn from '@deepseek-ai/dsh-subagent-spawn-in-process';
import * as SubagentTools from '@deepseek-ai/dsh-tool-subagent';
import * as SubagentControl from '@deepseek-ai/dsh-tool-subagent-control';
import Skills from '@deepseek-ai/dsh-skill';
import * as FileSkills from '@deepseek-ai/dsh-skill-filesystem';
import * as SkillTools from '@deepseek-ai/dsh-tool-skill';
import Goals from '@deepseek-ai/dsh-goal';
import * as GoalDriver from '@deepseek-ai/dsh-goal-round-driver';
import * as GoalTools from '@deepseek-ai/dsh-tool-goal';
import Schedule from '@deepseek-ai/dsh-schedule';
import * as ScheduleTools from '@deepseek-ai/dsh-tool-schedule';
import BrowserUse from '@deepseek-ai/dsh-browser-use';
import ComputerUse from '@deepseek-ai/dsh-computer-use';
import { readFile, stat } from 'node:fs/promises';
import { join } from 'node:path';
import { setTimeout as wait } from 'node:timers/promises';
import { configurationTransaction } from './configuration_transaction.mjs';
import { backgroundTool, backgroundError, backgroundSchema, observedControls, noTextControl, wholeSchema, wholeTool } from './background_windows.mjs';
import { isExternalMcpTool, blockedBrowserCall, FULL_ACCESS_ONLY } from './permission_policy.mjs';

/** Milliseconds that the end of an answer waits for the driver. A window that hangs can hold it much longer. */
const RELEASE_WAIT = 5000;
const BUSY = 'Another answer is using the desktop, or its last use has not ended yet, for example because a window does not answer. Say so, and ask the user to try again a little later.';

export const CAPABILITY_GROUPS = ['subagents', 'skills', 'goals', 'schedule', 'browser', 'computer', 'mcp'];

export async function createCapabilities(ctx, options) {
  await ctx.plugin(SessionQuery);
  await ctx.plugin(Subagents);
  await ctx.plugin(Spawn, { providerName: 'spawn' });
  await ctx.plugin(Skills);
  // Default project roots remain available, but user roots belong to DeepSteam.
  await ctx.plugin(FileSkills, { dshHome: options.profile, agentsHome: join(options.profile, 'agents'),
    bundledSkillDir: join(import.meta.dirname, '../../runtime/deeptutor-packages/deeptutor/skills/builtin'),
    customSkillDirs: [join(import.meta.dirname, '../../extensions/skills')], watch: true });
  await ctx.plugin(Goals);
  await ctx.plugin(GoalDriver);
  await ctx.plugin(Schedule);
  await ctx.plugin(BrowserUse);
  await ctx.plugin(ComputerUse);
  const groups = new WeakMap();
  const live = new Map();
  // DeepSteam 2026-12-21. One desktop owner per run, including the
  // intervals between discovery, snapshot and action. Never persist this lease.
  let browserRuntime, desktop;
  const grants = new WeakMap();
  // Stopping the MCP request alone leaves a pending page navigation alive.
  // Close only the isolated browser(s) actually used in this operation. A
  // successful turn keeps its tabs for follow-ups in the same conversation.
  const browserRuns = new WeakMap();
  async function browserCall({agent, signal: callSignal}, next) {
    if (!groups.get(agent)?.has('browser')) return next();
    const signal = options.runSignalFor?.(agent);
    if (!signal) {
      // A scheduler wake can enter the SDK without a workspace turn. Its
      // active tool signal is then the only owner of this navigation.
      callSignal.throwIfAborted();
      try { return await next(); }
      finally { if (callSignal.aborted) await closeBrowsers([agent]); }
    }
    signal.throwIfAborted();
    if (!browserRuns.has(signal)) browserRuns.set(signal, new Set());
    browserRuns.get(signal).add(agent);
    return next();
  }
  async function closeBrowsers(owners) {
    // Wait for the aborted RPC to unwind before asking Playwright to close.
    // Sending close concurrently with cancellation can strand the next tab.
    const outcomes = await Promise.allSettled([...owners].map(async owner => {
      if (ctx.agents.get(owner.id) !== owner) return;
      const close = ctx.tools.get('mcp__playwright-mcp__browser_close', owner);
      if (close) await close.execute({}, {agent: owner, signal: AbortSignal.timeout(5000)});
    }));
    if (outcomes.some(item => item.status === 'rejected'))
      ctx.logger.warn('Could not confirm browser shutdown after cancellation.');
  }
  async function finishRun(agent, signal) {
    const owners = browserRuns.get(signal);
    browserRuns.delete(signal);
    await Promise.all([release(agent), signal.aborted && owners ? closeBrowsers(owners) : undefined]);
  }
  async function requestDesktop(agent, runSignal, exec) {
    const old = grants.get(runSignal);
    if (old) return old;
    const prompt = (async () => {
      const zh = /^zh/i.test(options.languageFor?.(agent) || options.language || '');
      const approve = zh ? '允许本次任务' : 'Allow this task';
      const deny = zh ? '不允许' : 'Keep desktop off';
      const background = zh ? '仅允许后台窗口操作' : 'Background window actions only';
      const key = 'desktop_permission';
      const questions = [{id:key, header:zh?'桌面操作':'Desktop control',
        question:zh?'允许当前任务查看和操作真实窗口吗？窗口内容可能发给当前模型。“允许本次任务”开放完整桌面工具，包括前台操作。“仅允许后台窗口操作”限于列出窗口、读取控件、后台点击和输入。应用本身仍可能弹窗。此选择只限制桌面工具，不改变文件和命令权限。停止或任务结束后授权失效。':
          'Let this task view and operate real windows? Content may be sent to the selected model. “Allow this task” enables all desktop tools, including foreground input. Background actions only list windows, read controls, click and enter text. Apps may still open dialogs. File and command permissions are separate. Desktop permission ends on stop or completion.',
        options:[{label:deny},{label:approve},{label:background}],multiSelect:false}];
      try {
        const response = await ctx.userQuestions.ask({agent, questions, wait:{callId:exec.callId},
          signal:AbortSignal.any([exec.signal,runSignal])});
        const reply = response?.answers?.[0];
        if (runSignal.aborted || exec.signal.aborted || response?.answers?.length !== 1 ||
            reply?.id !== key || !Array.isArray(reply.selected) || reply.selected.length !== 1 ||
            reply.custom !== undefined) return false;
        return reply.selected[0] === approve ? 'full' : reply.selected[0] === background ? 'background' : false;
      } catch { return false; }
    })();
    grants.set(runSignal,prompt);
    return prompt;
  }
  const native = name => name.startsWith('cua_driver_native__');
  const owns = agent => desktop?.agent === agent && desktop?.ready === true
    && !desktop.closing && !desktop.signal.aborted && options.allowDesktop?.(agent) === true;
  // The MCP text projection displays control indices but can omit their
  // required snapshot ID. Expose only validated IDs from this live grant.
  function windowHint(agent) {
    if (!owns(agent) || !desktop.snapshot) return '';
    const {pid,window_id,snapshot_id} = desktop.snapshot;
    return 'Current native window snapshot: pid=' + pid + ', window_id=' + window_id +
      ', snapshot_id="' + snapshot_id + '". For an enabled button use its element_index and this snapshot_id ' +
      'together with pid and window_id, without x/y. A posted mouse message may have no effect. ' +
      'Inspect a fresh window state before reporting success or considering another action.' +
      (desktop.snapshot.editable?.size === 0 ? ' ' + noTextControl : '');
  }
  const fullDesktop = agent => owns(agent) && desktop.mode === 'full';
  function projectTools(agent, tools) {
    const [offered, schema] = fullDesktop(agent) ? [wholeTool, wholeSchema] : [backgroundTool, backgroundSchema];
    return tools.filter(t => !native(t.name) || (owns(agent) && offered(t.name)))
      .map(t => native(t.name) ? schema(t) : t);
  }
  // A service loaded in an earlier Full computer turn stays registered on the
  // agent. Its tools run only while the task still has Full computer access.
  ctx.tools.guard(exec => {
    if (isExternalMcpTool(exec.name) && options.allowMcp?.(exec.agent) !== true) return FULL_ACCESS_ONLY.mcp;
  });
  ctx.tools.guard(exec => {
    if (!native(exec.name)) return;
    if (!owns(exec.agent)) return 'Desktop access is not active in this turn.';
    if (desktop.mode !== 'full') return backgroundError(exec.name,exec.arguments,desktop.snapshot);
    if (!wholeTool(exec.name)) return 'This desktop tool is not available in DeepSteam.';
  });
  async function release(agent) {
    const held = desktop;
    if (!held || held.agent !== agent) return;
    if (held.closing) return Promise.race([held.closing, wait(RELEASE_WAIT, undefined, {ref: false})]);
    held.ready = false;
    live.delete(`${agent.id}:computer`);
    groups.get(agent)?.delete('computer');
    held.closing = (async () => {
      try { if (held.fiber) await held.fiber.dispose(); }
      catch (error) { ctx.logger.warn('The driver of the desktop did not shut down.', error); }
      finally { if (desktop === held) desktop = undefined; }
    })();
    return Promise.race([held.closing, wait(RELEASE_WAIT, undefined, {ref: false})]);
  }
  let desktopQueue = Promise.resolve();
  ctx.on('tools/execute', async (execution, next) => {
    if (execution.name.startsWith('mcp__playwright-mcp__')) {
      // The agent's browser must never reach DeepSteam's own loopback
      // services, the private network or local files (ADR-0017).
      const blocked = await blockedBrowserCall(execution.arguments);
      if (blocked) throw Object.assign(new Error(blocked), {code:'BROWSER_DESTINATION_BLOCKED'});
      if (execution.name.startsWith('mcp__playwright-mcp__browser_')) return browserCall(execution, next);
      return next();
    }
    if (!execution.name.startsWith('cua_driver_native__')) return next();
    const previous = desktopQueue;
    let release; desktopQueue = new Promise(resolve => { release = resolve; });
    try {
      await previous;
      execution.signal.throwIfAborted();
      if (!owns(execution.agent)) throw new Error('desktop_turn_inactive');
      const owner = desktop;
      const prior = owner.snapshot;
      if (owner.mode !== 'full') {
        const error = backgroundError(execution.name, execution.arguments, prior);
        if (error) throw new Error(error);
      }
      owner.snapshot = undefined;
      const args = execution.arguments;
      if (args && (args.snapshot_id != null || args.element_index != null || args.element_token != null)) {
        // Session history may still contain an earlier window and index.
        // Neither a historical ID nor an element number alone grants input.
        const target = args.target ?? args;
        const token = args.element_token;
        const known = token != null && prior?.tokens.has(token);
        const mismatch = !prior || (args.target != null && (target.kind !== 'window' ||
          args.pid != null || args.window_id != null)) ||
          (target.pid != null ? target.pid !== prior.pid : !known) ||
          (target.window_id != null ? target.window_id !== prior.window_id : !known) ||
          (args.snapshot_id != null ? args.snapshot_id !== prior.snapshot_id : !known) ||
          (args.element_index != null && !prior.indices.has(args.element_index)) ||
          (token != null && (!known ||
            (args.element_index != null && prior.tokens.get(token) !== args.element_index)));
        if (mismatch) throw new Error('Stale or mismatched desktop target. Take a new get_window_state snapshot before acting.');
      }
      const result = await next();
      if (execution.name === 'cua_driver_native__get_window_state' && !result.isError &&
          owner === desktop && owns(execution.agent) && !execution.signal.aborted) {
        const {pid, window_id, snapshot_id} = result.value?.structuredContent ?? {};
        if (Number.isSafeInteger(pid) && pid > 0 && pid === execution.arguments.pid &&
            Number.isSafeInteger(window_id) && window_id > 0 && window_id === execution.arguments.window_id &&
            typeof snapshot_id === 'string' && /^s[0-9a-f]{8}$/.test(snapshot_id)) {
          const elements = result.value.structuredContent.elements;
          const {indices,editable} = observedControls(elements);
          const tokens = new Map();
          for (const e of Array.isArray(elements) ? elements : []) {
            const index = e?.element_index ?? e?.index;
            if (indices.has(index) && e.enabled !== false && e.disabled !== true &&
                typeof e.element_token === 'string' && e.element_token.length)
              tokens.set(e.element_token, index);
          }
          owner.snapshot = {pid, window_id, snapshot_id, tokens, indices,
            ...(owner.mode === 'background' ? {editable} : {})};
        }
      }
      return result;
    }
    finally { release(); }
  });
  async function mcpServers() {
    await configurationTransaction(join(options.profile,'extension-transaction.json'),
      [join(options.profile,'mcp-servers.json'),join(import.meta.dirname,'../../extensions/registry.json')]).recover();
    try { return JSON.parse(await readFile(join(options.profile, 'mcp-servers.json'), 'utf8')).servers ?? []; }
    catch (cause) { if (cause.code !== 'ENOENT') throw cause; return []; }
  }
  async function enable(agent, group, runSignal, exec) {
    let mode;
    if (group === 'computer') {
      if (!exec || !runSignal || runSignal.aborted || agent.session.header.parentSession)
        throw new Error('desktop_requires_active_root_turn');
      if (desktop?.closing) await Promise.race([desktop.closing, wait(RELEASE_WAIT, undefined, {ref: false})]);
      if (desktop && (desktop.agent !== agent || desktop.signal !== runSignal || desktop.closing))
        return {capability:group,status:'busy',tools:[],reason:BUSY};
      mode = await requestDesktop(agent,runSignal,exec);
      if (!mode)
        return {capability:group,status:'denied',tools:[]};
      exec.signal.throwIfAborted();
      runSignal.throwIfAborted();
      if (!options.allowDesktop?.(agent)) return {capability:group,status:'unavailable',tools:[]};
      if (desktop && (desktop.agent !== agent || desktop.signal !== runSignal || desktop.closing))
        return {capability:group,status:'busy',tools:[],reason:BUSY};
    }
    if (!CAPABILITY_GROUPS.includes(group)) throw new Error('capability_unknown');
    let loaded = groups.get(agent);
    if (!loaded) { loaded = new Map(); groups.set(agent, loaded); }
    if (loaded.has(group)) {
      const prior = await loaded.get(group);
      if (!['configuration_required', 'unavailable'].includes(prior.status)) return prior;
      loaded.delete(group);
    }
    const job = (async () => {
      const scope = agent.ctx;
      if (group === 'subagents') {
        await scope.plugin(SubagentTools, { provider: 'spawn' });
        await scope.plugin(SubagentControl);
      } else if (group === 'skills') await scope.plugin(SkillTools);
      else if (group === 'goals') await scope.plugin(GoalTools);
      else if (group === 'schedule') await scope.plugin(ScheduleTools);
      else if (group === 'browser') {
        const executablePath = options.chromium;
        if (!executablePath || !(await stat(executablePath).catch(() => null))?.isFile()) {
          throw Object.assign(new Error('browser_runtime_missing'), { code: 'browser_runtime_missing' });
        }
        const provider = await import('@deepseek-ai/dsh-experimental-browser-use-playwright-mcp');
        // The official browser provider initializes on agent/created. A lazy
        // load happens after that event, so activate its own handler once for
        // this Agent without re-emitting creation to unrelated host services.
        browserRuntime ??= (async () => {
          const activations = [];
          await ctx.plugin({ name: 'deepsteam-session-browser', inject: provider.inject,
          async apply(inner) {
            const adapter = new Proxy(inner, { get(target, name) {
              if (name === 'on') return (event, callback, ...rest) => {
                if (event === 'agent/created') { activations.push(callback); return () => {}; }
                return target.on(event, callback, ...rest);
              };
              return Reflect.get(target, name);
            } });
            await provider.apply(adapter, provider.Config({ mode: 'launch', executablePath, headless: options.browserHeadless !== false, toolCallTimeoutMs: 60000 }));
          } });
          return activations;
        })().catch(cause => { browserRuntime = undefined; throw cause; });
        for (const activate of await browserRuntime) await activate({ agent, source: 'resume', signal: new AbortController().signal });
      } else if (group === 'computer') {
        if (process.platform !== 'win32') throw Object.assign(new Error('computer_platform_unsupported'), { code: 'computer_platform_unsupported' });
        const held = desktop = {agent, signal:runSignal, ready:false, mode};
        try {
          const provider = await import('@deepseek-ai/dsh-experimental-computer-use-cua-driver-native');
          runSignal.throwIfAborted();
          if (desktop !== held) throw new Error('desktop_turn_inactive');
          // Register both the tools and the provider guidance on this Agent only.
          held.fiber = scope.plugin(provider);
          await held.fiber;
          runSignal.throwIfAborted();
          if (desktop !== held || held.closing) throw new Error('desktop_turn_inactive');
          if (!scope.tools.schemas(agent).some(tool => native(tool.name))) throw new Error('desktop_no_tools');
          held.ready = true;
        } catch (error) {
          if (desktop === held) await release(agent);
          throw error;
        }
      } else if (group === 'mcp') {
        if (options.allowMcp?.(agent) !== true) return { capability: group, status: 'unavailable', tools: [] };
        const servers = await mcpServers();
        if (!servers.length) return { capability: group, status: 'configuration_required', tools: [] };
        const mcp = await import('@deepseek-ai/dsh-mcp-client');
        for (const server of servers) await scope.plugin(mcp, { ...server, failOnStartupError: true });
      }
      const result = { capability: group, status: 'ready', ...(mode ? {desktop_mode:mode} : {}),
        tools: scope.tools.schemas(agent).map(tool => tool.name).filter(name => !native(name) ||
          (group === 'computer' && owns(agent) && (mode === 'full' ? wholeTool : backgroundTool)(name))) };
      live.set(`${agent.id}:${group}`, result);
      return result;
    })();
    loaded.set(group, job);
    try { return await job; } catch (cause) { loaded.delete(group); throw cause; }
  }
  return { enable, release, finishRun, mcpServers, owns, fullDesktop, projectTools, windowHint, status: () => ({ available: CAPABILITY_GROUPS, loaded: [...live.values()], mcp_default_servers: 0,
    browser: { provider: 'playwright-mcp', version: '0.0.80', isolated_profile: true },
    computer: { provider: 'cua-driver-native', version: '0.28.0', platform: process.platform, on_demand: true } }) };
}
