/**
 * Which optional tools a chat turn may use while the learner's tool settings
 * are being read.
 *
 * Formerly a text patch on the r11.6 chat page (scripts/patch_chat_controls.py,
 * "optional tool refresh"). A failed or pending read must never widen a turn
 * to every tool of the capability, and must never silently drop the learner's
 * explicit choice either:
 *
 * - confirmed settings: the turn sends exactly them (within the capability);
 * - read still pending or failed: the turn sends no tool list and a scope
 *   (the last confirmed settings, else the capability's allow-list) that the
 *   backend intersects with the saved settings and grants.
 *
 * Dependency-free so `node --test` can load it.
 */

/** Read by scripts/patch_chat_controls.py to recognise a source build. */
export const CHAT_PAGE_SOURCE_MARKER = "DeepSteam chat page controls in source v1";

export interface ToolReadState {
  /** Increments per read; a read older than the newest one is dropped. */
  revision: number;
  /** True until a read succeeds (and again while a new read runs). */
  pending: boolean;
  /** The last successfully read settings, or null when none ever arrived. */
  confirmed: string[] | null;
}

export function initialToolReadState(): ToolReadState {
  return { revision: 0, pending: true, confirmed: null };
}

export type ToolScopeForSend =
  | { kind: "selection"; tools: string[] }
  | { kind: "scope"; scope: string[] };

export function toolScopeForSend(
  read: ToolReadState,
  allowedTools: readonly string[],
): ToolScopeForSend {
  const allowed = new Set(allowedTools);
  const base = read.confirmed ?? [...allowedTools];
  const names = base.filter((name) => allowed.has(name));
  return read.pending ? { kind: "scope", scope: names } : { kind: "selection", tools: names };
}

/**
 * Reads the settings at most twice (the second attempt forced). Returns the
 * list, or null when this read was superseded or both attempts failed; the
 * state then keeps its last confirmed settings.
 */
export async function readToolSettings(
  state: ToolReadState,
  read: (options: { force: boolean }) => Promise<string[]>,
  options: { force?: boolean } = {},
): Promise<string[] | null> {
  const revision = ++state.revision;
  state.pending = true;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      const tools = await read({ force: attempt > 0 || Boolean(options.force) });
      if (revision !== state.revision) return null;
      state.confirmed = tools;
      state.pending = false;
      return tools;
    } catch {
      if (revision !== state.revision) return null;
    }
  }
  return null;
}

/** Marks a request config so the backend applies the scope, not a tool list. */
export const OPTIONAL_TOOL_SCOPE_KEY = "_optional_tool_scope";

export function hasOptionalToolScope(config: Record<string, unknown> | null | undefined): boolean {
  return Array.isArray(config?.[OPTIONAL_TOOL_SCOPE_KEY]);
}
