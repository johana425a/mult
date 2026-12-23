import i18n from 'i18next'
import { apiFetch, apiUrl } from '@/lib/api'
import { LearnerFacingError } from '@/lib/learner-failure'
import type { TopicSource } from '@/lib/learning-api'
import {
  bookRoute,
  masteryTopicRoute,
  questionBankRoute,
  readingCollectionRoute,
} from '@/lib/learning-routes'
import { sessionRoute } from '@/lib/mastery-session'
import { fileTrouble, followMaterials, isFile, isUnusable, materialProgress } from '@/lib/materials'
import { notify } from '@/lib/notifications'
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
        : { file: { ...(await openFile(pathId, source.id)), page } }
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

async function openFile(pathId: string, sourceId: string) {
  const path = `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/sources/${encodeURIComponent(sourceId)}/open`
  const response = await apiFetch(apiUrl(path), { method: 'POST' })
  const answer = await response.json().catch(() => null)
  if (!response.ok) {
    const code = answer?.detail?.code
    if (typeof code === 'string') throw new LearnerFacingError(String(i18n.t(fileTrouble(code))))
    throw new Error(`Could not open the file (${response.status})`)
  }
  const { filename, mime_type, url, size_bytes } = answer.item
  return { filename, mimeType: mime_type, url, size: size_bytes }
}

//: The first message about a goal waits nearly as long for its files (`OUTLINE_SECONDS`).
const PATIENCE_SECONDS = 60
//: By then a file has said how long it takes, or it is a slow one.
const JUDGED_MS = 10_000

/** Whether an outline made right away would know only the first part of the materials. */
export async function materialsTakeLong(sources: readonly TopicSource[]): Promise<boolean> {
  const files = sources.filter(isFile)
  if (!files.length) return false
  for (const began = Date.now(); ; await new Promise(resolve => setTimeout(resolve, 1000))) {
    const rows = await materialProgress(files, { whole: true }).catch(() => [])
    const left = rows.filter(row => row.state === 'reading').map(row => row.seconds_left)
    if (left.some(seconds => seconds !== null && seconds > PATIENCE_SECONDS)) return true
    if (!left.includes(null)) return false
    if (Date.now() - began > JUDGED_MS) return true
  }
}

const followed = new Set<string>()

/** Tells the learner, wherever they are by then, that the files of a goal have been read. */
export async function tellWhenRead(
  pathId: string,
  name: string,
  sources: readonly TopicSource[]
): Promise<void> {
  const files = sources.filter(isFile)
  if (!files.length || followed.has(pathId)) return
  followed.add(pathId)
  const href = masteryTopicRoute(pathId)
  try {
    const rows = await followMaterials(files, { whole: true })
    // The goal's own page shows how far they are.
    if (window.location.pathname === new URL(href, window.location.origin).pathname) return
    const text = rows.some(isUnusable)
      ? i18n.t('Some materials of “{{name}}” could not be read.', { name })
      : i18n.t('All materials of “{{name}}” have been read.', { name })
    notify(String(text), { link: { label: String(i18n.t('Open')), href } })
  } catch {
    // Nothing is said then: the goal's page asks again when it is opened.
  } finally {
    followed.delete(pathId)
  }
}
