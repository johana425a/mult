import { activeWorkspaceId } from './workspace-scope'
import { fetchAuthStatus } from './auth'

/** What the learner set in the message box, by name. Only its page can read it. */
export type DraftChoices = {
  /** Chosen for the message itself, so it is worth keeping without a text. */
  material?: Record<string, unknown>
  /** Settings of a chat that has not started. They stay with its first message. */
  setup?: Record<string, unknown>
}

export type WorkspaceDraft = {
  text: string
  attachments: { filename: string; base64?: string; mimeType?: string }[]
  choices?: DraftChoices
}

export function isEmptyDraft(draft: WorkspaceDraft): boolean {
  return !draft.text && !draft.attachments.length && !draft.choices?.material
}

/**
 * What the composers of this window hold for a conversation, up to the last
 * key. The database answers too late for a composer that replaces another one
 * between two keys.
 */
export type HeldDraft = WorkspaceDraft & {
  /** The cursor was in it. */
  focused: boolean
  /** An older text was still on its way from the database. */
  storedToo: boolean
}
export const heldDrafts = new Map<string, HeldDraft>()

/** A conversation keeps its unsent message wherever it is shown. */
export function conversationDraftPath(conversationId: string): string {
  return `/conversation/${encodeURIComponent(conversationId)}`
}

async function key(workspaceId: string, pathname: string): Promise<string> {
  const location = `${workspaceId}:${pathname}`
  const status = await fetchAuthStatus()
  if (!status || (status.enabled && (!status.authenticated || !status.user_id)))
    throw new Error('Account identity is unavailable for saving drafts.')
  return `${status.user_id || 'local-admin'}:${location}`
}

async function database(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('deeptutor-workspace-drafts', 1)
    request.onupgradeneeded = () => request.result.createObjectStore('drafts')
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}

async function writeDraft(draftKey: string, draft: WorkspaceDraft, expectedText?: string): Promise<void> {
  const db = await database()
  try {
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction('drafts', 'readwrite')
      const store = tx.objectStore('drafts')
      if (expectedText !== undefined) {
        // An older response must not remove a newer pending answer.
        const request = store.get(draftKey)
        request.onsuccess = () => {
          if (request.result?.text === expectedText) store.delete(draftKey)
        }
      } else if (!isEmptyDraft(draft)) store.put(draft, draftKey)
      else store.delete(draftKey)
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error)
      tx.onabort = () => reject(tx.error)
    })
  } finally {
    db.close()
  }
}

async function readDraft(draftKey: string): Promise<WorkspaceDraft | undefined> {
  const db = await database()
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction('drafts', 'readonly')
      const store = tx.objectStore('drafts')
      const request = store.get(draftKey)
      tx.oncomplete = () => resolve(request.result)
      tx.onerror = () => reject(tx.error)
      tx.onabort = () => reject(tx.error)
    })
  } finally {
    db.close()
  }
}

// One after the other: a text that was just sent must not come back because
// its earlier save took longer than the removal.
let settled: Promise<unknown> = Promise.resolve()
function inOrder<T>(work: () => Promise<T>): Promise<T> {
  const next = settled.then(work, work)
  settled = next.catch(() => undefined)
  return next
}

export function saveWorkspaceDraft(
  draft: WorkspaceDraft,
  workspaceId = activeWorkspaceId(),
  pathname = window.location.pathname,
): Promise<void> {
  return inOrder(async () => writeDraft(await key(workspaceId, pathname), draft))
}

export function readWorkspaceDraft(
  workspaceId = activeWorkspaceId(),
  pathname = window.location.pathname,
): Promise<WorkspaceDraft | undefined> {
  return inOrder(async () => readDraft(await key(workspaceId, pathname)))
}

/** A deleted conversation takes its unsent message along. */
export async function forgetConversationDraft(conversationId: string): Promise<void> {
  heldDrafts.delete(conversationId)
  await saveWorkspaceDraft({ text: '', attachments: [] }, '', conversationDraftPath(conversationId))
}

/** Bind identity while online, so an outage cannot change a pending write's owner. */
export async function openWorkspaceDraft(workspaceId: string, pathname: string) {
  const draftKey = await key(workspaceId, pathname)
  return {
    read: () => readDraft(draftKey),
    save: (draft: WorkspaceDraft) => writeDraft(draftKey, draft),
    clearIf: (text: string) => writeDraft(draftKey, { text: '', attachments: [] }, text),
  }
}

/** Move the current unsent message with an explicit composer assignment. */
export async function transferWorkspaceDraft(destination: string): Promise<void> {
  const source = activeWorkspaceId()
  if (source === destination) return
  const draft = await readWorkspaceDraft()
  if (!draft || isEmptyDraft(draft)) return
  const prior = await readWorkspaceDraft(destination, '/chat')
  await saveWorkspaceDraft({
    text: [prior?.text, draft.text].filter(Boolean).join('\n\n'),
    attachments: [...(prior?.attachments || []), ...draft.attachments],
    choices: draft.choices ?? prior?.choices,
  }, destination, '/chat')
  await saveWorkspaceDraft({ text: '', attachments: [] })
}
