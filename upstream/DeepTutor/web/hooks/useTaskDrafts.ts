import { useCallback, useEffect, useLayoutEffect, useReducer, useRef } from 'react'
import { workspaceDraftKey } from '@/lib/workspace-agent-tasks'
import { conversationDraftPath, readWorkspaceDraft, saveWorkspaceDraft } from '@/lib/workspace-drafts'

/** How long the box is still before its text is stored. */
const SAVE_AFTER_MS = 400

/** What this window holds for each session, up to the last key. '' means: known to be empty. */
const heldTasks = new Map<string, string>()

/** A session keeps its unsent task like any conversation; a workspace without one keeps it itself. */
function place(owner: string): [workspaceId: string, pathname: string] {
  const [workspaceId, sessionId] = JSON.parse(owner) as [string, string | null]
  return ['', sessionId ? conversationDraftPath(sessionId) : `/workspace-agent/${encodeURIComponent(workspaceId)}`]
}

const joined = (first?: string, second?: string) => [first, second].filter(Boolean).join('\n')

/**
 * The unsent task of each session of the workspace assistant (ADR 0071). It is
 * there again after a look at another page or session, a reload and a restart.
 */
export function useTaskDrafts(workspaceId: string, sessionId?: string) {
  const owner = workspaceDraftKey(workspaceId, sessionId)
  const beforeSession = workspaceDraftKey(workspaceId, null)
  const [, redraw] = useReducer((count: number) => count + 1, 0)
  const waiting = useRef(new Map<string, ReturnType<typeof setTimeout>>())

  const store = useCallback((target: string) => {
    clearTimeout(waiting.current.get(target))
    waiting.current.delete(target)
    void saveWorkspaceDraft({ text: heldTasks.get(target) || '', attachments: [] }, ...place(target)).catch(() => {})
  }, [])
  const write = useCallback((target: string | null, text: string) => {
    if (!target || heldTasks.get(target) === text) return
    heldTasks.set(target, text)
    redraw()
    clearTimeout(waiting.current.get(target))
    // A text that was just sent must not come back.
    if (!text) store(target)
    else waiting.current.set(target, setTimeout(() => store(target), SAVE_AFTER_MS))
  }, [store])

  useEffect(() => {
    if (!owner || heldTasks.has(owner)) return
    let current = true
    readWorkspaceDraft(...place(owner)).then(draft => {
      const typed = heldTasks.get(owner)
      if (draft?.text) write(owner, joined(draft.text, typed))
      else if (typed === undefined) heldTasks.set(owner, '')
      if (current) redraw()
    }, () => {})
    return () => { current = false }
  }, [owner, write])
  // What was typed before there was a session goes along to the first one,
  // before the screen is drawn: the box is never seen empty.
  useLayoutEffect(() => {
    const early = beforeSession && heldTasks.get(beforeSession)
    if (!early || owner === beforeSession) return
    write(owner, joined(heldTasks.get(owner!), early))
    write(beforeSession, '')
  }, [beforeSession, owner, write])
  useEffect(() => {
    const pending = waiting.current
    const storeAll = () => { for (const target of [...pending.keys()]) store(target) }
    window.addEventListener('pagehide', storeAll)
    return () => { window.removeEventListener('pagehide', storeAll); storeAll() }
  }, [store])

  return { task: (owner && heldTasks.get(owner)) || '', owner, write }
}
