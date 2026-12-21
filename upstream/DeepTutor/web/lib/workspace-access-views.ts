/**
 * Per-turn computer access, decided when a turn is sent.
 *
 * Every rendered access selector registers its level in one registry. A turn
 * may use the whole computer only when at least one selector is shown and
 * every one of them reads "full". Hidden, loading or unconfirmed selectors
 * register nothing or null, so anything uncertain sends "workspace". The
 * registry is the same global the desktop management controls use
 * (integration/frontend/management_controls.js), so both can coexist.
 *
 * Once a submission went out with "workspace", none of its retries can widen
 * it again (also across reload, through the stored request snapshot).
 *
 * Dependency-free so `node --test` can load it.
 */

export type WorkspaceAccess = "full" | "workspace";

const VIEWS = "__deepSteamAccessViews";
const SENT = "__deepSteamSubmissionAccess";
const SENT_LIMIT = 512;

type Views = Map<unknown, unknown>;

function views(): Views | undefined {
  return (globalThis as Record<string, unknown>)[VIEWS] as Views | undefined;
}

/** Register one rendered selector; returns the unregister function. */
export function registerAccessView(id: unknown, level: WorkspaceAccess | null): () => void {
  const scope = globalThis as Record<string, unknown>;
  const map = (scope[VIEWS] as Views | undefined) ?? new Map();
  scope[VIEWS] = map;
  map.set(id, level);
  return () => {
    map.delete(id);
  };
}

/** The widest access the visible selectors allow right now. */
export function currentAccessCeiling(registry: Views | undefined = views()): WorkspaceAccess {
  if (!registry?.size) return "workspace";
  for (const value of registry.values()) if (value !== "full") return "workspace";
  return "full";
}

/** Narrow two levels: full only when both are full. */
export function narrowAccess(...levels: Array<unknown>): WorkspaceAccess {
  return levels.every((level) => level === "full") ? "full" : "workspace";
}

/**
 * The access a draft (new or retried) may carry. `requested` is what the
 * snapshot or command asked for; `stored`, when a durable record is named,
 * is that record's saved access: a missing record or a record without an
 * access receipt never acquires "full".
 */
export function draftAccess(
  requested: unknown,
  stored?: { named: boolean; access?: unknown },
  registry: Views | undefined = views(),
): WorkspaceAccess {
  if (requested !== "full" || currentAccessCeiling(registry) !== "full") return "workspace";
  if (stored?.named && stored.access !== "full") return "workspace";
  return "full";
}

/**
 * Remember the level a submission was first sent with; a later attempt of
 * the same submission can only narrow it.
 */
export function rememberSubmissionAccess(
  submissionId: string | null | undefined,
  level: WorkspaceAccess,
): WorkspaceAccess {
  if (!submissionId) return level;
  const scope = globalThis as Record<string, unknown>;
  const sent = (scope[SENT] as Map<string, WorkspaceAccess> | undefined) ?? new Map();
  scope[SENT] = sent;
  const effective = sent.get(submissionId) === "workspace" ? "workspace" : level;
  sent.delete(submissionId);
  sent.set(submissionId, effective);
  while (sent.size > SENT_LIMIT) sent.delete(sent.keys().next().value as string);
  return effective;
}
