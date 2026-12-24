import { activeWorkspaceId, scopedUrl } from "@/lib/workspace-scope";

/**
 * The workspace a route leads to. A link that names none opens in the workspace
 * of the page it stands on, and nothing is found there if it belongs to another.
 *
 * - left out: the workspace of the page;
 * - an id, also "" for the default workspace: that one, named in the URL;
 * - null: not named, for a caller that adds it with `scopedUrl`.
 */
export type RouteWorkspace = string | null;

function inWorkspace(path: string, id?: RouteWorkspace): string {
  if (id === null) return path;
  const workspace = id ?? activeWorkspaceId();
  return workspace || id !== undefined ? scopedUrl(path, workspace) : path;
}

/** Canonical browser routes for personalized learning. Never use these for API requests. */
export const LEARNING_HUB = '/learning'
export const BOOKS_HOME = `${LEARNING_HUB}/books`
export const PRACTICE_HOME = `${LEARNING_HUB}/practice`
export const MASTERY_HOME = `${LEARNING_HUB}/mastery`
export const READING_HOME = `${LEARNING_HUB}/reading`
export const READING_MATERIALS = `${READING_HOME}/materials`
export const WATCHING_HOME = `${LEARNING_HUB}/watching`

const segment = (value: string) => encodeURIComponent(value.trim())

export function bookRoute(bookId?: string | null, pageId?: string | null, workspaceId?: RouteWorkspace): string {
  if (!bookId?.trim()) return inWorkspace(BOOKS_HOME, workspaceId)
  const book = `${BOOKS_HOME}/${segment(bookId)}`
  return inWorkspace(pageId?.trim() ? `${book}/pages/${segment(pageId)}` : book, workspaceId)
}
/** What the form for a new goal or book starts with. */
export interface CreationStart {
  /** Documents of the reading library, already chosen. */
  materials: readonly string[]
  /** What they are about: the title of the document or of the collection. */
  about: string
  course?: string
}
/** The page of the goals or of the books with its form open. */
export function creationRoute(home: string, start: CreationStart, workspaceId?: RouteWorkspace): string {
  const query = new URLSearchParams({ create: '1' })
  if (start.materials.length) query.set('materials', start.materials.join(','))
  if (start.about) query.set('about', start.about)
  if (start.course) query.set('course', start.course)
  return inWorkspace(`${home}?${query}`, workspaceId)
}
export function masteryTopicRoute(pathId: string, workspaceId?: RouteWorkspace): string {
  return inWorkspace(`${MASTERY_HOME}/${segment(pathId)}`, workspaceId)
}
export function masterySessionsRoute(pathId: string, query?: URLSearchParams, workspaceId?: RouteWorkspace): string {
  const suffix = query?.toString()
  return inWorkspace(`${masteryTopicRoute(pathId, null)}/sessions${suffix ? `?${suffix}` : ''}`, workspaceId)
}
export function masterySessionRoute(pathId: string, sessionId: string, workspaceId?: RouteWorkspace): string {
  return inWorkspace(`${masterySessionsRoute(pathId, undefined, null)}/${segment(sessionId)}`, workspaceId)
}
export function readingCollectionRoute(workspaceId: string, contentWorkspaceId?: RouteWorkspace): string {
  return inWorkspace(`${READING_HOME}/${segment(workspaceId)}`, contentWorkspaceId)
}
/** A collection seen as a folder: its files, its conversations, and the way into reading. */
export function readingFolderRoute(workspaceId: string, contentWorkspaceId?: RouteWorkspace): string {
  return inWorkspace(`${READING_HOME}/folders/${segment(workspaceId)}`, contentWorkspaceId)
}
export function readingSessionRoute(workspaceId: string, sessionId: string, contentWorkspaceId?: RouteWorkspace): string {
  return inWorkspace(`${readingCollectionRoute(workspaceId, null)}/sessions/${segment(sessionId)}`, contentWorkspaceId)
}
export function watchingRoute(sessionId?: string | null, workspaceId?: RouteWorkspace): string {
  return inWorkspace(sessionId?.trim() ? `${WATCHING_HOME}/${segment(sessionId)}` : WATCHING_HOME, workspaceId)
}
/** Follows native history binding as well as router navigation; rejects malformed URLs. */
export function readingSessionIdFromPath(pathname: string): string | null {
  const path = pathname.split(/[?#]/, 1)[0]
  if (!path.startsWith(`${READING_HOME}/`)) return null
  const parts = path.slice(READING_HOME.length + 1).split('/')
  if (!parts[0] || parts[1] !== 'sessions' || !parts[2] || parts.slice(3).some(Boolean)) return null
  try {
    return decodeURIComponent(parts[2]).trim() || null
  } catch {
    return null
  }
}

export function practiceRoute(query?: URLSearchParams, workspaceId?: RouteWorkspace): string {
  const suffix = query?.toString();
  return inWorkspace(`${PRACTICE_HOME}${suffix ? `?${suffix}` : ""}`, workspaceId);
}

export function questionBankRoute(query?: URLSearchParams, workspaceId?: RouteWorkspace): string {
  const suffix = query?.toString();
  return inWorkspace(`/space/questions${suffix ? `?${suffix}` : ""}`, workspaceId);
}
