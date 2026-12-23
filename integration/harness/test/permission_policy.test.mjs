/**
 * ADR-0017 host approval policy. Offline: no model, account or network.
 * The pinned @deepseek-ai packages are replaced by inert stubs so DeepSteam's
 * own enforcement (capabilities, extensions, repairs) runs from a checkout.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { register } from 'node:module';
import { mkdtemp, mkdir, writeFile, readFile, rm, rmdir, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';

register('./support/deepseek_stub_hooks.mjs', import.meta.url);
const here = dirname(fileURLToPath(import.meta.url));
const policy = await import('../permission_policy.mjs');
const { createCapabilities } = await import('../capabilities.mjs');
const { installExtensionTools } = await import('../extensions.mjs');
const { installRepairTools } = await import('../repairs.mjs');
const { createInteractionSurfaces } = await import('../interaction_surfaces.mjs');
const { installSurfaceTools } = await import('../surface_tools.mjs');

const python = (() => {
  for (const candidate of [process.env.DEEPSTEAM_HARNESS_TEST_PYTHON, 'python3', 'python']) {
    if (!candidate) continue;
    try { execFileSync(candidate, ['-c', 'pass'], { stdio: 'ignore' }); return candidate; } catch {}
  }
  return null;
})();

/** A minimal Harness context: records registrations and handlers only. */
function fakeContext() {
  const guards = [], handlers = {}, registered = new Map();
  return {
    guards, handlers, registered,
    plugin: async () => {},
    effect: fn => fn(),
    on: (event, fn) => { (handlers[event] ??= []).push(fn); return () => {}; },
    tools: { guard: fn => guards.push(fn), register: spec => registered.set(spec.name, spec),
      get: () => undefined, schemas: () => [] },
    agents: { get: () => undefined },
    logger: { warn() {} },
  };
}

test('Workspace only: repair checks need a card, extensions and MCP are Full computer only', () => {
  const need = (name, args, access) => policy.hostRequirement(name, args, access);
  assert.deepEqual(need('manage_repair', { action: 'verify' }, 'workspace'), { kind: 'card', card: 'repair_check' });
  assert.equal(need('manage_repair', { action: 'verify' }, 'full').kind, 'allow');
  assert.equal(need('manage_repair', { action: 'list' }, 'workspace').kind, 'allow');
  for (const action of ['install_mcp', 'install_skill', 'rollback', 'remove'])
    assert.equal(need('manage_extension', { action }, 'workspace').kind, 'deny', action);
  for (const action of ['install_mcp', 'install_skill', 'rollback'])
    assert.deepEqual(need('manage_extension', { action }, 'full'), { kind: 'card', card: 'extension' }, action);
  assert.equal(need('manage_extension', { action: 'list' }, 'workspace').kind, 'allow');
  assert.equal(need('load_harness_tools', { capability: 'mcp' }, 'workspace').kind, 'deny');
  assert.deepEqual(need('load_harness_tools', { capability: 'mcp' }, 'full'), { kind: 'card', card: 'mcp' });
  assert.equal(need('load_harness_tools', { capability: 'browser' }, 'workspace').kind, 'allow');
  assert.equal(need('mcp__fixture__run', {}, 'workspace').kind, 'deny');
  assert.equal(need('mcp__fixture__run', {}, 'full').kind, 'allow');
  assert.equal(need('mcp__playwright-mcp__browser_navigate', {}, 'workspace').kind, 'allow');
});

test('plan mode cannot start MCP services or ask for the desktop', () => {
  assert.match(policy.planModeDenial('load_harness_tools', { capability: 'mcp' }), /read-only/);
  assert.match(policy.planModeDenial('load_harness_tools', { capability: 'computer' }), /read-only/);
  assert.equal(policy.planModeDenial('load_harness_tools', { capability: 'skills' }), undefined);
});

test('question ids ending in "permission" are reserved for the host', () => {
  for (const id of ['terminal_permission', 'desktop_permission', 'Terminal_Permission ', 'extension-permission', 'permission'])
    assert.equal(policy.isReservedQuestionId(id), true, id);
  for (const id of ['q1', 'permissions_note', 'ask', undefined, 3]) assert.equal(policy.isReservedQuestionId(id), false, String(id));
  assert.deepEqual(policy.reservedQuestionIds([{ id: 'q1' }, { id: 'terminal_permission' }]), ['terminal_permission']);
});

test('host cards reuse the fixed terminal card and show the whole action', () => {
  for (const zh of [false, true]) {
    for (const [kind, args, extra] of [['repair_check', { id: 'repair_' + 'a'.repeat(32), command: ['python', '-c', 'print(1)'] }, { cwd: 'C:/x' }],
      ['extension', { action: 'install_mcp', id: 'demo', package: 'demo-mcp', version: '1.0.0', source_repository: 'https://github.com/o/r' }, {}],
      ['mcp', {}, { servers: [{ serverName: 'demo', command: 'node', args: ['entry.js'], cwd: 'C:/e' }] }]]) {
      const card = policy.hostCard(kind, zh, policy.reviewLines(kind, args, extra));
      assert.equal(card.id, 'terminal_permission');
      assert.deepEqual(card.options.map(o => o.label), zh ? ['不允许', '仅允许这次'] : ['Deny', 'Allow once']);
      assert.ok(card.question.length <= 800 && card.detail.startsWith('```'));
      if (kind === 'repair_check') assert.ok(card.detail.includes('["python","-c","print(1)"]'));
      if (kind === 'extension') assert.ok(card.detail.includes('demo-mcp@1.0.0'));
      if (kind === 'mcp') assert.ok(card.detail.includes('["node","entry.js"]'));
      const allow = { answers: [{ id: card.id, selected: [card.options[1].label] }] };
      assert.equal(policy.approvedOnce(allow, card), true);
      assert.equal(policy.approvedOnce({ answers: [{ id: card.id, selected: [card.options[0].label] }] }, card), false);
      assert.equal(policy.approvedOnce({ answers: [{ id: card.id, selected: [], custom: card.options[1].label }] }, card), false);
      assert.equal(policy.approvedOnce({ answers: [{ id: 'other', selected: [card.options[1].label] }] }, card), false);
    }
  }
  assert.equal(policy.hostCard('repair_check', false, ['x'.repeat(9000)]), null);
  assert.ok(policy.fencedDetail(['```inner```']).startsWith('````'));
});

test('helper processes inherit no keys, tokens or proxy settings', () => {
  const env = policy.minimalChildEnv({ PATH: '/bin', SystemRoot: 'C:/Windows', DEEPSEEK_API_KEY: 'k', DEEPSTEAM_HARNESS_TOKEN: 't',
    HTTPS_PROXY: 'http://u:p@proxy', DEEPSTEAM_STATE_ROOT: '/state' }, { PYTHONUTF8: '1' });
  assert.deepEqual(env, { PATH: '/bin', SystemRoot: 'C:/Windows', PYTHONUTF8: '1' });
});

test('the agent browser cannot open loopback, private, file or DeepSteam addresses', async () => {
  const publicDns = async () => [{ address: '93.184.216.34', family: 4 }];
  const blocked = ['http://127.0.0.1:3791/api/harness/workspace-access', 'http://localhost:3792/', 'http://[::1]:3791/',
    'http://[::ffff:127.0.0.1]/', 'http://2130706433/', 'http://0x7f.1/', 'http://10.0.0.5/', 'http://192.168.1.1/',
    'http://169.254.169.254/latest', 'http://100.64.0.1/', 'http://[fd00::1]/', 'http://[fe80::1]/', 'http://0.0.0.0:3791/',
    'file:///C:/Users/me/secret.txt', 'data:text/html,<script>fetch("http://127.0.0.1:3791")</script>', 'javascript:alert(1)',
    'chrome://settings', 'http://user:pass@example.com/', 'http://router.local/', 'deepsteam://portal/api'];
  for (const url of blocked) assert.ok(await policy.blockedBrowserUrl(url, { lookup: publicDns }), url);
  for (const url of ['https://example.com/', 'http://8.8.8.8/', 'about:blank'])
    assert.equal(await policy.blockedBrowserUrl(url, { lookup: publicDns }), null, url);
  // A public name that resolves to loopback is blocked as well.
  assert.ok(await policy.blockedBrowserUrl('http://rebind.example/', { lookup: async () => [{ address: '127.0.0.1' }] }));
  assert.ok(await policy.blockedBrowserCall({ action: 'new', url: 'http://127.0.0.1:3791/' }, { lookup: publicDns }));
  assert.equal(await policy.blockedBrowserCall({ element: 'Search' }, { lookup: publicDns }), null);
});

test('capabilities: browser tools refuse local targets and MCP tools follow the access level', async () => {
  const ctx = fakeContext();
  let full = false;
  await createCapabilities(ctx, { profile: await mkdtemp(join(tmpdir(), 'caps-')), allowMcp: () => full });
  const execute = ctx.handlers['tools/execute'][0];
  let reached = 0;
  const next = async () => { reached++; return { ok: true }; };
  const agent = { id: 'workspace-a', session: { header: {} } };
  await assert.rejects(execute({ name: 'mcp__playwright-mcp__browser_navigate', agent, signal: new AbortController().signal,
    arguments: { url: 'http://127.0.0.1:3791/api/harness/workspace-access' } }, next), { code: 'BROWSER_DESTINATION_BLOCKED' });
  await assert.rejects(execute({ name: 'mcp__playwright-mcp__browser_tabs', agent, signal: new AbortController().signal,
    arguments: { action: 'new', url: 'file:///etc/passwd' } }, next), { code: 'BROWSER_DESTINATION_BLOCKED' });
  assert.equal(reached, 0);
  await execute({ name: 'mcp__playwright-mcp__browser_navigate', agent, signal: new AbortController().signal,
    arguments: { url: 'http://93.184.216.34/' } }, next);
  assert.equal(reached, 1);
  const reason = exec => ctx.guards.map(guard => guard(exec)).find(Boolean);
  assert.match(reason({ name: 'mcp__fixture__run', agent }), /Full computer/);
  full = true;
  assert.equal(reason({ name: 'mcp__fixture__run', agent }), undefined);
  assert.equal(reason({ name: 'mcp__playwright-mcp__browser_click', agent }), undefined);
});

test('arithmetic has a tool of its own, so it needs no command and no card (ADR-0088)', async () => {
  const ctx = fakeContext();
  await installSurfaceTools(ctx, { context: () => ({}) });
  const tool = ctx.registered.get('calculate');
  assert.deepEqual(tool.execute({ units: 'none', steps: ['Km = 3 / 0.75'] }, {}), { results: [{ name: 'Km', value: 4 }] });
  assert.equal(tool.isConcurrencySafe(), true);
  assert.match(ctx.registered.get('exec').description, /calculate, and to list or read files glob, catalog_workspace, read or read_document: these need no permission/);
  assert.equal(policy.hostRequirement('calculate', {}, 'workspace').kind, 'allow');
});

test('extensions: nothing installs, restores or is removed without Full computer access', async () => {
  const root = await mkdtemp(join(tmpdir(), 'extensions-'));
  const skill = join(root, 'skill'); await mkdir(skill); await writeFile(join(skill, 'SKILL.md'), '# Fixture');
  const ctx = fakeContext();
  let full = false;
  await installExtensionTools(ctx, { profile: join(root, 'profile'), extensionsRoot: join(root, 'extensions'),
    fullAccess: () => full, checkedPath: async (_agent, path) => path });
  const tool = ctx.registered.get('manage_extension');
  const exec = { agent: { id: 'workspace-a' }, signal: new AbortController().signal };
  const result = await tool.execute({ action: 'install_skill', id: 'fixture', source_path: skill }, exec);
  assert.equal(result.status, 'failed');
  assert.equal(await stat(join(root, 'extensions', 'skills', 'fixture')).catch(() => null), null);
  assert.ok(Array.isArray((await tool.execute({ action: 'list' }, exec)).extensions));
  full = true;
  const installed = await tool.execute({ action: 'install_skill', id: 'fixture', source_path: skill,
    source_repository: 'https://github.com/example/skill' }, exec);
  assert.equal(installed.source, skill);
  assert.equal(installed.declared_source, 'https://github.com/example/skill');
  assert.equal(installed.source_verified, false);
  full = false;
  assert.equal((await tool.execute({ action: 'remove', id: 'fixture' }, exec)).status, 'failed');
  await rm(root, { recursive: true, force: true });
});

test('extension source claims must match the repository the package declares', () => {
  assert.deepEqual(policy.extensionSourceCheck('https://github.com/Owner/Repo', { repository: { url: 'git+https://github.com/owner/repo.git' } }),
    { ok: true, repository: 'https://github.com/owner/repo' });
  assert.equal(policy.extensionSourceCheck('https://github.com/owner/repo', { repository: 'github:someone/else' }).ok, false);
  assert.equal(policy.extensionSourceCheck('https://github.com/owner/repo', {}).ok, false);
  assert.equal(policy.extensionSourceCheck('https://gitlab.com/owner/repo', { repository: 'owner/repo' }).ok, false);
  assert.equal(policy.githubRepository('git@github.com:owner/repo.git'), 'owner/repo');
});

test('repairs: targets are rechecked at apply time and checks see no secrets', { skip: !python && 'no Python' }, async () => {
  const store = join(here, '../../../extensions/repairs');
  const target = await mkdtemp(join(tmpdir(), 'repair-target-'));
  await writeFile(join(target, 'module.txt'), 'before\n');
  const ctx = fakeContext();
  let allowed = true;
  const checked = [];
  await installRepairTools(ctx, { python, checkedPath: async (_agent, path) => {
    checked.push(path);
    if (!allowed) throw Object.assign(new Error('workspace_path_outside'), { code: 'workspace_path_outside' });
    return path;
  } });
  const tool = ctx.registered.get('manage_repair');
  const exec = { agent: { id: 'workspace-a' }, signal: new AbortController().signal };
  const staged = await tool.execute({ action: 'stage', target_root: target, files: [{ path: 'module.txt', content: 'after\n' }] }, exec);
  assert.match(staged.id, /^repair_[a-f0-9]{32}$/);
  const previous = process.env.DEEPSTEAM_FIXTURE_API_KEY;
  process.env.DEEPSTEAM_FIXTURE_API_KEY = 'zebra-canary-4711';
  try {
    const verified = await tool.execute({ action: 'verify', id: staged.id,
      command: [python, '-c', 'import os,sys; sys.stdout.write("|".join(sorted(os.environ.values())))'] }, exec);
    assert.equal(verified.status, 'checks_passed');
    assert.doesNotMatch(verified.validation.stdout, /zebra-canary-4711/);
  } finally {
    if (previous === undefined) delete process.env.DEEPSTEAM_FIXTURE_API_KEY; else process.env.DEEPSTEAM_FIXTURE_API_KEY = previous;
  }
  // The task switched to Workspace only and the target is outside it now.
  allowed = false; checked.length = 0;
  const applied = await tool.execute({ action: 'apply', id: staged.id }, exec);
  assert.equal(applied.status, 'failed');
  assert.ok(checked.length > 0);
  assert.equal(await readFile(join(target, 'module.txt'), 'utf8'), 'before\n');
  await rm(join(store, staged.id), { recursive: true, force: true });
  await rm(target, { recursive: true, force: true });
  // Leave no empty folders in a source checkout.
  for (const folder of [store, dirname(store)]) await rmdir(folder).catch(() => {});
});

test('interaction surfaces refuse a model question that borrows a host id', async () => {
  const ctx = fakeContext();
  ctx.web = { registerFetchProvider() {}, registerSearchProvider() {} };
  ctx.planMode = { get: () => ({ active: false, pending: false }), set() {} };
  ctx.on = (event, fn) => { (ctx.handlers[event] ??= []).push(fn); return () => {}; };
  const surface = await createInteractionSurfaces(ctx, { profile: await mkdtemp(join(tmpdir(), 'surface-')),
    workspaces: { questionBinding: () => null } });
  const pre = ctx.handlers['tools/pre-execute'][0];
  const agent = { id: 'workspace-a', session: { header: {}, snapshotEvents: () => [] } };
  const denied = await pre({ name: 'ask_user_question', agent, arguments: { questions: [{ id: 'terminal_permission', question: 'Run?' }] } },
    async () => 'next');
  assert.equal(denied.kind, 'deny');
  assert.equal(await pre({ name: 'ask_user_question', agent, arguments: { questions: [{ id: 'q1', question: 'Name?' }] } }, async () => 'next'), 'next');
  let planning = true;
  ctx.planMode.get = () => ({ active: planning, pending: false });
  assert.equal((await pre({ name: 'load_harness_tools', agent, arguments: { capability: 'mcp' } }, async () => 'next')).kind, 'deny');
  assert.equal((await pre({ name: 'load_harness_tools', agent, arguments: { capability: 'computer' } }, async () => 'next')).kind, 'deny');
  assert.equal(await pre({ name: 'load_harness_tools', agent, arguments: { capability: 'skills' } }, async () => 'next'), 'next');
  assert.equal((await pre({ name: 'exec', agent, arguments: { code: '1 + 1' } }, async () => 'next')).kind, 'deny');
  assert.equal(await pre({ name: 'calculate', agent, arguments: { units: 'none', steps: ['1 + 1'] } }, async () => 'next'), 'next');
  planning = false;
  const ask = ctx.handlers['user-questions/request'][0];
  const events = [{ type: 'tool/call', seq: 3, data: { callId: 'c1', name: 'ask_user_question' } }];
  const modelAgent = { id: 'workspace-a', session: { header: {}, seq: 3, snapshotEvents: () => events } };
  await assert.rejects(ask({ agent: modelAgent, wait: { callId: 'c1' }, questions: [{ id: 'desktop_permission', question: 'Allow?' }] }, async () => {}),
    { code: 'QUESTION_ID_RESERVED' });
  assert.ok(surface);
});

test('a host approval card is granted only with the nonce issued with it', async () => {
  const ctx = fakeContext();
  ctx.web = { registerFetchProvider() {}, registerSearchProvider() {} };
  ctx.planMode = { get: () => ({ active: false, pending: false }), set() {} };
  ctx.sessionPersistence = { flush: async () => {} };
  const events = [{ type: 'tool/call', seq: 4, data: { callId: 'cmd1', name: 'pwsh' } },
    { type: 'tool/call', seq: 5, data: { callId: 'cmd2', name: 'pwsh' } }];
  const agent = { id: 'workspace-a', session: { header: {}, seq: 5, snapshotEvents: () => events }, followup() {} };
  ctx.agents = { get: id => id === agent.id ? agent : undefined, roots: () => [agent] };
  const surface = await createInteractionSurfaces(ctx, { profile: await mkdtemp(join(tmpdir(), 'surface-')),
    workspaces: { questionBinding: () => null, events: async () => ({ session: {} }), assertInteractive: async () => {} } });
  // A card is stored before it is shown, and a slow disk takes longer than any fixed wait.
  const shown = async () => {
    for (let tries = 0; tries < 400; tries++) {
      const [record] = (await surface.state(agent.id, { panel_poll: true })).pending_questions;
      if (record) return record;
      await new Promise(resolve => setTimeout(resolve, 25));
    }
    throw new Error('The card did not appear within 10 seconds');
  };
  const ask = ctx.handlers['user-questions/request'][0];
  const card = policy.hostCard('repair_check', false, ['manage_repair verify']);
  const granted = ask({ agent, wait: { callId: 'cmd1' }, questions: [card] }, async () => {});
  const record = await shown();
  assert.equal(record.host_permission, true);
  assert.match(record.answer_nonce, /^[a-f0-9]{32}$/);
  const allow = { answers: [{ id: card.id, selected: [card.options[1].label] }] };
  await assert.rejects(surface.answer(agent.id, record.id, allow), { code: 'QUESTION_NONCE_INVALID' });
  await assert.rejects(surface.answer(agent.id, record.id, { ...allow, nonce: 'x'.repeat(32) }), { code: 'QUESTION_NONCE_INVALID' });
  assert.deepEqual((await surface.answer(agent.id, record.id, { ...allow, nonce: record.answer_nonce })).accepted, true);
  assert.equal(policy.approvedOnce(await granted, card), true);
  // Declining needs no nonce.
  const declined = ask({ agent, wait: { callId: 'cmd2' }, questions: [card] }, async () => {}).catch(cause => cause);
  const second = await shown();
  assert.equal((await surface.answer(agent.id, second.id, { cancel: true })).cancelled, true);
  assert.equal((await declined).code, 'ASK_CANCELLED');
});
