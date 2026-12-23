import i18n from 'i18next'
import type { TopicSource } from '@/lib/learning-api'
import { masteryTopicRoute } from '@/lib/learning-routes'
import { followMaterials, hasFiles, isUnusable, materialProgress } from '@/lib/materials'
import { notify } from '@/lib/notifications'
import { activeWorkspaceId } from '@/lib/workspace-scope'

//: The first message about a goal waits nearly as long for its files (`OUTLINE_SECONDS`).
const PATIENCE_SECONDS = 60
//: By then a file has said how long it takes, or it is a slow one.
const JUDGED_MS = 10_000

/** Whether an outline made right away would know only the first part of the materials. */
export async function materialsTakeLong(
  pathId: string,
  sources: readonly TopicSource[]
): Promise<boolean> {
  const files = sources.filter(hasFiles)
  if (!files.length) return false
  for (const began = Date.now(); ; await new Promise(resolve => setTimeout(resolve, 1000))) {
    const rows = await materialProgress(files, { whole: true, pathId }).catch(() => [])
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
  const files = sources.filter(hasFiles)
  if (!files.length || followed.has(pathId)) return
  followed.add(pathId)
  const href = masteryTopicRoute(pathId, activeWorkspaceId())
  try {
    const rows = await followMaterials(files, { whole: true, pathId })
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
