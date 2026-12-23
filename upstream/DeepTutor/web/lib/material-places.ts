import i18n from 'i18next'
import { apiFetch, apiUrl } from '@/lib/api'
import { LearnerFacingError } from '@/lib/learner-failure'
import type { TopicSource } from '@/lib/learning-api'
import { bookRoute, questionBankRoute, readingCollectionRoute } from '@/lib/learning-routes'
import { sessionRoute } from '@/lib/mastery-session'
import { fileTrouble } from '@/lib/materials'
import { openMaterialForReading } from '@/lib/reading-workspace-api'
import { knowledgeBaseRoute, notebookRoute } from '@/lib/resource-routes'
import type { SessionDetail } from '@/lib/session-api'
import { activeWorkspaceId, scopedUrl } from '@/lib/workspace-scope'

/** A page of the app, or a file to be shown beside the page the learner is on. */
export type MaterialPlace =
  | { route: string }
  | { file: { filename: string; mimeType: string; url: string; size: number; page?: number } }

/** Where the learner can see a material of a goal; a file opens at *page*. */
export async function placeOfMaterial(
  pathId: string,
  source: Omit<TopicSource, 'excerpt'>,
  page?: number
): Promise<MaterialPlace> {
  const { kind, source_id: id, metadata } = source
  const workspaceId = String(metadata.content_workspace_id ?? activeWorkspaceId())
  const at = (route: string) => ({ route: scopedUrl(route, workspaceId) })
  switch (kind) {
    case 'book':
      return at(bookRoute(id, null, ''))
    case 'notebook':
      return at(notebookRoute(id))
    case 'knowledge_base':
      return at(knowledgeBaseRoute(id))
    case 'file':
      return at(knowledgeBaseRoute(String(metadata.kb_name ?? '')))
    case 'cowriter':
      return at(`/co-writer/${encodeURIComponent(id)}`)
    case 'question_bank':
      return at(questionBankRoute(new URLSearchParams({ question: id }), ''))
    case 'partner_group':
      return at(`/partners/groups/${encodeURIComponent(id.split(':')[0])}`)
    case 'chat':
      return id.startsWith('partner:')
        ? at(`/partners/${encodeURIComponent(id.split(':')[1])}`)
        : { route: await routeOfChat(id, workspaceId) }
    default:
      return metadata.material_id
        ? at(await routeOfReading(String(metadata.material_id), source.label, workspaceId))
        : await openOriginal(`/mastery-paths/topics/${encodeURIComponent(pathId)}`, source.id, page)
  }
}

/** A lesson or a talk about a document opens where it was held. */
async function routeOfChat(sessionId: string, workspaceId: string): Promise<string> {
  const path = `/api/sessions/${encodeURIComponent(sessionId)}`
  const response = await apiFetch(apiUrl(scopedUrl(path, workspaceId)), { cache: 'no-store' })
  if (!response.ok) throw new Error(`Could not find the conversation (${response.status})`)
  const session = (await response.json()) as SessionDetail
  return sessionRoute({
    session_id: sessionId,
    preferences: session.preferences,
    content_workspace_id: workspaceId,
  })
}

async function routeOfReading(
  materialId: string,
  title: string,
  workspaceId: string
): Promise<string> {
  const { workspace_id } = await openMaterialForReading({ material_id: materialId, title }, workspaceId)
  return readingCollectionRoute(workspace_id, '')
}

/** Where a file behind a book can be seen; the book knows it by the id of its source. */
export function placeOfBookSource(
  bookId: string,
  sourceId: string,
  page?: number
): Promise<MaterialPlace> {
  return openOriginal(`/books/${encodeURIComponent(bookId)}`, sourceId, page)
}

/** Asks *owner*, a goal or a book, for the original of one of its materials. */
async function openOriginal(owner: string, sourceId: string, page?: number): Promise<MaterialPlace> {
  const path = `/api${owner}/sources/${encodeURIComponent(sourceId)}/open`
  const response = await apiFetch(apiUrl(path), { method: 'POST' })
  const answer = await response.json().catch(() => null)
  if (!response.ok) {
    const code = answer?.detail?.code
    if (typeof code === 'string') throw new LearnerFacingError(String(i18n.t(fileTrouble(code))))
    throw new Error(`Could not open the file (${response.status})`)
  }
  if (answer.reading) {
    const { material_id, title, workspace_id } = answer.reading
    return { route: scopedUrl(await routeOfReading(material_id, title, workspace_id), workspace_id) }
  }
  const { filename, mime_type, url, size_bytes } = answer.item
  return { file: { filename, mimeType: mime_type, url, size: size_bytes, page } }
}
