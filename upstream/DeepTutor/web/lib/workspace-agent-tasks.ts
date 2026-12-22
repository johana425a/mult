/**
 * Rules of the workspace agent composer, kept free of React so they can be
 * tested on their own (tests/workspace-agent-tasks.test.mjs at the repo root).
 */

/** Longest task text sent in one message; longer work belongs in a file. */
export const MAX_WORKSPACE_TASK_CHARS = 24000

export type WorkspaceAccessLevel = 'workspace' | 'full'

export interface WorkspaceListItem {
  id: string
  archived?: boolean
  read_only?: boolean
  native_workspace_id?: string | null
  migrated_workspace_id?: string | null
}

/** Unsent text belongs to one session, or to a workspace that has none yet. */
export function workspaceDraftKey(workspaceId: string, sessionId: string | null | undefined): string | null {
  return workspaceId ? JSON.stringify([workspaceId, sessionId ?? null]) : null
}

/** A workspace stays selectable while archived only as read-only history of a moved folder. */
export function selectableWorkspace(item: WorkspaceListItem): boolean {
  return !item.archived || Boolean(item.read_only)
}

/** The live workspace a moved folder continues in, when it is connected. */
export function migratedLocation<T extends WorkspaceListItem>(workspace: WorkspaceListItem, workspaces: readonly T[]): T | undefined {
  if (!workspace.migrated_workspace_id) return undefined
  return workspaces.find(item => item.native_workspace_id === workspace.migrated_workspace_id && !item.read_only && !item.archived)
}

/**
 * Why a task cannot be sent yet, checked before any request: the access level
 * is still loading or saving, or the text is too long. The draft stays.
 */
export function workspaceTaskProblem({ accessSaving, accessLevel, text }: {
  accessSaving: boolean
  accessLevel: WorkspaceAccessLevel | null | undefined
  text: string
}): 'access' | 'length' | null {
  if (accessSaving || (accessLevel !== 'workspace' && accessLevel !== 'full')) return 'access'
  if (text.trim().length > MAX_WORKSPACE_TASK_CHARS) return 'length'
  return null
}
