/**
 * DeepSteam 2026-12-21 (ADR-0017): the single owner of the host approval policy.
 *
 * This module decides which tool calls need DeepSteam's own approval card,
 * which are refused for the current access level, which question ids belong
 * to the host, which browser destinations the agent may open and which
 * environment a helper process may inherit. It has no Harness imports, so
 * every rule here is unit-tested directly. Callers (workspaces.mjs,
 * interaction_surfaces.mjs, capabilities.mjs, repairs.mjs) only enforce it.
 */
import { isIP } from 'node:net';
import { lookup as dnsLookup } from 'node:dns/promises';
import { readFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';

/** The only ids the host itself uses for approval cards. */
export const HOST_PERMISSION_IDS = Object.freeze(['terminal_permission', 'desktop_permission']);
/** Tools through which the model asks the user directly. */
export const MODEL_QUESTION_TOOLS = Object.freeze(new Set(['ask_user_question', 'exit_plan_mode']));

/** Any id ending in "permission" is reserved, in any case or spacing. */
export function isReservedQuestionId(id) {
  return typeof id === 'string' && /permission$/i.test(id.trim());
}

export function reservedQuestionIds(questions) {
  return Array.isArray(questions) ? questions.filter(q => isReservedQuestionId(q?.id)).map(q => q.id) : [];
}

export const RESERVED_QUESTION_REASON = 'Question ids ending in "permission" are reserved for DeepSteam\'s own approval cards. Ask again with a different id.';

/** Tools of MCP services the user installed (not the bundled isolated browser). */
export function isExternalMcpTool(name) {
  return typeof name === 'string' && name.startsWith('mcp__') && !name.startsWith('mcp__playwright-mcp__');
}

export const FULL_ACCESS_ONLY = {
  extension: 'Installing, restoring or removing extensions is available only with Full computer access. Ask the user to switch the access level if this is needed.',
  mcp: 'MCP services run their own programs and are available only with Full computer access. Ask the user to switch the access level if this is needed.',
};

const allow = Object.freeze({ kind: 'allow' });
const deny = reason => ({ kind: 'deny', reason });
const card = kind => ({ kind: 'card', card: kind });

/**
 * What a tool call needs, apart from file path checks and the terminal card
 * that workspaces.mjs already owns for pwsh/exec.
 *   access: 'workspace' | 'full'
 */
export function hostRequirement(name, args, access) {
  args = args && typeof args === 'object' ? args : {};
  if (name === 'manage_repair') {
    // A check runs any program the model names. It is a command, so it follows
    // the same rule as pwsh/exec: one card per run in Workspace only.
    if (args.action === 'verify') return access === 'full' ? allow : card('repair_check');
    return allow;
  }
  if (name === 'manage_extension') {
    if (args.action === 'list') return allow;
    if (access !== 'full') return deny(FULL_ACCESS_ONLY.extension);
    // Installing or restoring an activation adds code that later sessions can
    // run. Removal only disables an extension.
    if (['install_mcp', 'install_skill', 'rollback'].includes(args.action)) return card('extension');
    return allow;
  }
  if (name === 'load_harness_tools' && args.capability === 'mcp') {
    return access === 'full' ? card('mcp') : deny(FULL_ACCESS_ONLY.mcp);
  }
  if (isExternalMcpTool(name) && access !== 'full') return deny(FULL_ACCESS_ONLY.mcp);
  return allow;
}

/** Plan mode is read-only. Loading these groups starts programs or asks for the desktop. */
export const PLAN_MODE_DENIED_CAPABILITIES = Object.freeze(new Set(['mcp', 'computer']));
export function planModeDenial(name, args) {
  if (name === 'load_harness_tools' && PLAN_MODE_DENIED_CAPABILITIES.has(args?.capability))
    return 'Plan mode is read-only. MCP services and desktop control can be loaded only after the plan is approved.';
  return undefined;
}

const CARD_TEXT = {
  terminal: {
    header: ['Terminal', '终端执行'],
  },
  repair_check: {
    header: ['Repair check', '修复检查'],
    question: ['This repair check runs a program without a workspace sandbox. It can access other folders and uses your account\'s permissions. Review the full command. Run it once?',
      '此修复检查会在没有工作区沙箱的情况下运行程序，可能访问其他文件夹，并使用你的系统账户权限。核对完整内容后，是否允许执行一次？'],
  },
  extension: {
    header: ['Install extension', '安装扩展'],
    question: ['Add this extension to DeepSteam? DeepSteam has not reviewed its code. MCP extensions run as programs with your account\'s permissions when a Full computer task loads them. Allow once?',
      '要把这个扩展加入 DeepSteam 吗？DeepSteam 没有审查其代码。MCP 扩展在“整机访问”任务加载时会以你的系统账户权限作为程序运行。是否允许这一次？'],
  },
  mcp: {
    header: ['MCP services', 'MCP 服务'],
    question: ['Start these MCP services for this task? Each one runs its own program with your account\'s permissions, outside the workspace. Review the list. Allow once?',
      '要为当前任务启动这些 MCP 服务吗？每个服务都会以你的系统账户权限运行自己的程序，不受工作区限制。核对列表后，是否允许这一次？'],
  },
};

/** The fixed labels harness_turn.py and the standalone page accept for this card id. */
export function onceLabels(zh) {
  return zh ? { deny: '不允许', allow: '仅允许这次' } : { deny: 'Deny', allow: 'Allow once' };
}

/** A fenced block that shows the whole action literally, or null when too long to review. */
export function fencedDetail(lines) {
  const review = lines.join('\n');
  if (review.length > 8000) return null;
  const fence = '`'.repeat(Math.max(3, ...Array.from(review.matchAll(/`+/g), m => m[0].length + 1)));
  const detail = [fence, review, fence].join('\n');
  return detail.length > 8000 ? null : detail;
}

/**
 * A one-time host card. It reuses the terminal_permission card, which both
 * the DeepTutor chat and the standalone page already render as a host card
 * with exactly two fixed choices and the full detail.
 */
export function hostCard(kind, zh, lines, question) {
  const detail = fencedDetail(lines);
  if (!detail) return null;
  const text = CARD_TEXT[kind];
  const labels = onceLabels(zh);
  const pick = pair => pair[zh ? 1 : 0];
  return { id: 'terminal_permission', header: pick(text.header), detail, multiSelect: false,
    question: question ?? pick(text.question), options: [{ label: labels.deny }, { label: labels.allow }] };
}

/** True only for one explicit choice of the allow label on this exact card. */
export function approvedOnce(response, question) {
  const reply = response?.answers?.[0];
  const allowLabel = question?.options?.[1]?.label;
  return response?.answers?.length === 1 && reply?.id === question.id && reply.custom === undefined
    && Array.isArray(reply.selected) && reply.selected.length === 1 && typeof allowLabel === 'string'
    && reply.selected[0] === allowLabel;
}

/** Review lines for a non-terminal host card. */
export function reviewLines(kind, args, extra = {}) {
  const literal = value => JSON.stringify(value);
  if (kind === 'repair_check') {
    return ['manage_repair verify', 'Repair ' + String(args.id ?? ''), ...(extra.cwd ? ['Working directory ' + extra.cwd] : []),
      'Timeout ' + Math.min(600, Number.isFinite(Number(args.timeout)) ? Number(args.timeout) : 120) + 's', '',
      literal(args.command ?? null)];
  }
  if (kind === 'extension') {
    if (args.action === 'install_mcp') return ['manage_extension install_mcp', 'Extension id ' + String(args.id ?? ''),
      'npm package ' + String(args.package ?? '') + '@' + String(args.version ?? ''),
      'Declared source ' + String(args.source_repository ?? '(none)'), 'Entry ' + String(args.entry ?? '(package default)'),
      'Environment ' + literal(args.environment ?? {})];
    if (args.action === 'install_skill') return ['manage_extension install_skill', 'Extension id ' + String(args.id ?? ''),
      'Skill folder ' + String(args.source_path ?? ''), 'Declared source ' + String(args.source_repository ?? '(none)')];
    return ['manage_extension ' + String(args.action), 'Extension id ' + String(args.id ?? ''),
      'Restores the previous activation of this extension.'];
  }
  if (kind === 'mcp') {
    const servers = Array.isArray(extra.servers) ? extra.servers : [];
    return ['load_harness_tools mcp', ...servers.map(server => [String(server.serverName), literal([server.command, ...(server.args ?? [])]),
      'cwd ' + String(server.cwd ?? '')].join('  '))];
  }
  return [];
}

const ENV_KEYS = new Set(['systemroot', 'windir', 'comspec', 'pathext', 'path', 'temp', 'tmp', 'userprofile',
  'homedrive', 'homepath', 'home', 'lang', 'lc_all', 'os', 'processor_architecture', 'number_of_processors',
  'programdata', 'programfiles', 'programfiles(x86)', 'commonprogramfiles', 'localappdata', 'appdata']);
/**
 * A helper or check process inherits only what locates the system and its
 * own runtime: no API keys, tokens, proxy credentials or DeepSteam settings.
 */
export function minimalChildEnv(env = process.env, extra = {}) {
  const result = {};
  for (const [key, value] of Object.entries(env ?? {})) if (ENV_KEYS.has(key.toLowerCase()) && typeof value === 'string') result[key] = value;
  return { ...result, ...extra };
}

function ipv4Private(address) {
  const parts = address.split('.').map(Number);
  if (parts.length !== 4 || parts.some(n => !Number.isInteger(n) || n < 0 || n > 255)) return true;
  const [a, b] = parts;
  return a === 0 || a === 10 || a === 127 || (a === 100 && b >= 64 && b <= 127) || (a === 169 && b === 254)
    || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 192 && b === 0 && parts[2] === 0)
    || (a === 198 && (b === 18 || b === 19)) || a >= 224;
}

/** Loopback, private, link-local, unspecified, multicast and reserved addresses. */
export function isPrivateAddress(address) {
  const value = String(address ?? '').replace(/^\[|\]$/g, '').split('%')[0].toLowerCase();
  const family = isIP(value);
  if (family === 4) return ipv4Private(value);
  if (family !== 6) return true;
  const mapped = /^(?:0{0,4}:){0,5}(?:0{0,4}:)?ffff:(\d+\.\d+\.\d+\.\d+)$/.exec(value) ?? /^::(\d+\.\d+\.\d+\.\d+)$/.exec(value)
    ?? /^64:ff9b::(\d+\.\d+\.\d+\.\d+)$/.exec(value);
  if (mapped) return ipv4Private(mapped[1]);
  const hex = /^(?:0{0,4}:){0,5}(?:0{0,4}:)?ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/.exec(value);
  if (hex) {
    const n = (parseInt(hex[1], 16) << 16 >>> 0) + parseInt(hex[2], 16);
    return ipv4Private([n >>> 24, (n >>> 16) & 255, (n >>> 8) & 255, n & 255].join('.'));
  }
  if (value === '::' || value === '::1') return true;
  const first = parseInt(value.split(':')[0] || '0', 16);
  return (first & 0xfe00) === 0xfc00 || (first & 0xffc0) === 0xfe80 || (first & 0xff00) === 0xff00;
}

export const BROWSER_LOCAL_REASON = 'The isolated browser opens only public http and https websites. Local, private-network and file addresses, including DeepSteam\'s own services, are blocked.';

/** Reason string when the agent's browser must not open this URL, otherwise null. */
export async function blockedBrowserUrl(raw, { lookup = dnsLookup } = {}) {
  let url;
  try { url = new URL(String(raw)); } catch { return BROWSER_LOCAL_REASON; }
  if (url.href === 'about:blank') return null;
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return BROWSER_LOCAL_REASON;
  const host = url.hostname.replace(/^\[|\]$/g, '').replace(/\.$/, '').toLowerCase();
  if (!host || host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.local') || host.endsWith('.internal')) return BROWSER_LOCAL_REASON;
  if (isIP(host)) return isPrivateAddress(host) ? BROWSER_LOCAL_REASON : null;
  let addresses;
  try { addresses = await lookup(host, { all: true, verbatim: true }); }
  catch { return null; } // The browser itself cannot reach an unresolvable name either.
  return (Array.isArray(addresses) ? addresses : [addresses]).some(item => isPrivateAddress(item?.address ?? item))
    ? BROWSER_LOCAL_REASON : null;
}

/** Every URL a browser tool call may open: navigation targets and new tabs. */
export function browserCallUrls(args) {
  const urls = [];
  const visit = (value, depth) => {
    if (!value || typeof value !== 'object' || depth > 2) return;
    for (const [key, item] of Object.entries(value)) {
      if (typeof item === 'string' && /^(?:url|href|target_url|link)$/i.test(key)) urls.push(item);
      else if (item && typeof item === 'object') visit(item, depth + 1);
    }
  };
  visit(args, 0);
  return urls;
}

export async function blockedBrowserCall(args, options) {
  for (const url of browserCallUrls(args)) {
    const reason = await blockedBrowserUrl(url, options);
    if (reason) return reason;
  }
  return null;
}

/**
 * Every path a repair writes must pass the task's current access check, also
 * at verify/apply/rollback time: a repair staged with Full computer access
 * must not touch files outside the workspace after a switch to Workspace only.
 */
export async function checkRepairTargets(args, checkedPath, store) {
  if (args?.action === 'stage') {
    const root = await checkedPath(args.target_root);
    for (const file of args.files || []) await checkedPath(resolve(root, String(file?.path ?? '')));
    return;
  }
  if (!['verify', 'apply', 'rollback'].includes(args?.action)) return;
  if (!/^repair_[a-f0-9]{32}$/.test(String(args.id ?? ''))) throw new Error('Invalid repair identity.');
  const record = JSON.parse(await readFile(join(store, args.id, 'manifest.json'), 'utf8'));
  const root = await checkedPath(record.target_root);
  for (const file of record.files || []) await checkedPath(resolve(root, String(file?.path ?? '')));
}

/** "owner/repo" for a GitHub repository URL in any common npm form, else null. */
export function githubRepository(value) {
  let text = typeof value === 'string' ? value : typeof value?.url === 'string' ? value.url : '';
  text = text.trim();
  const short = /^(?:github:)?([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)$/.exec(text);
  if (short) return (short[1] + '/' + short[2].replace(/\.git$/i, '')).toLowerCase();
  text = text.replace(/^git\+/, '').replace(/^git:\/\//, 'https://').replace(/^git@github\.com:/i, 'https://github.com/')
    .replace(/^ssh:\/\/git@github\.com\//i, 'https://github.com/');
  let url;
  try { url = new URL(text); } catch { return null; }
  if (!['https:', 'http:'].includes(url.protocol) || url.hostname.toLowerCase() !== 'github.com') return null;
  const parts = url.pathname.split('/').filter(Boolean);
  if (parts.length < 2) return null;
  return (parts[0] + '/' + parts[1].replace(/\.git$/i, '')).toLowerCase();
}

/**
 * The declared GitHub source must equal the repository the installed package
 * itself declares. This shows the claim is consistent; it does not prove the
 * published package was built from that repository.
 */
export function extensionSourceCheck(declared, packageMetadata) {
  const claimed = githubRepository(declared);
  if (!claimed) return { ok: false, reason: 'Record the GitHub repository URL of the package, for example https://github.com/owner/repo.' };
  const actual = githubRepository(packageMetadata?.repository);
  if (!actual) return { ok: false, reason: 'The installed package does not declare a GitHub repository, so its source cannot be checked.' };
  if (actual !== claimed) return { ok: false, reason: 'The installed package declares a different repository (' + actual + ') than the one recorded (' + claimed + ').' };
  return { ok: true, repository: 'https://github.com/' + actual };
}
