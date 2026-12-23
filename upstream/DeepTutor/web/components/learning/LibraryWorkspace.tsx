'use client'

import { useEffect, useRef, useState } from 'react'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import { FolderPlus, Loader2 } from 'lucide-react'
import type { TFunction } from 'i18next'
import { useChatWorkspaces } from '@/hooks/useChatWorkspaces'
import { carryForm, useCarriedState } from '@/hooks/useCarriedState'
import { useHydrated } from '@/hooks/useHydratedState'
import { canPickWorkspaceDirectory, pickWorkspaceDirectory } from '@/lib/deepsteam-desktop'
import { calmActionError } from '@/lib/learner-copy'
import type { CreationStart } from '@/lib/learning-routes'
import { activeWorkspaceId, scopedUrl } from '@/lib/workspace-scope'
import type { LearningOrigin } from '@/lib/learning-library'
import { notify } from '@/lib/notifications'
import { openWorkspaceFolder, type ChatWorkspaceRegistration } from '@/lib/workspaces-api'
import { browserStorage } from '@/shared/storage'

export function workspaceName(row: LearningOrigin, t: TFunction) {
  // The learner names a workspace; the account's own place is named here, in
  // their language. An internal id tells nothing, so a missing name is said as such.
  return row.content_workspace_id
    ? row.content_workspace_name || t('Unnamed workspace')
    : t('Default workspace')
}

export function WorkspaceLabel({ row }: { row: LearningOrigin }) {
  const { t } = useTranslation()
  return <span className="text-xs text-muted-foreground">{workspaceName(row, t)}</span>
}

export function useLibraryFilter<T extends LearningOrigin>(rows: T[]) {
  const [filter, setFilter] = useState('*')
  const { t } = useTranslation()
  const options = new Map(rows.map(row => [row.content_workspace_id ?? '', workspaceName(row, t)]))
  // A workspace that no longer has rows cannot stay selected: its option is
  // gone, so nothing on screen would say why the list is empty.
  const active = filter !== '*' && options.has(filter) ? filter : '*'
  const control = <label className="inline-flex max-w-full shrink-0 flex-wrap items-center gap-2 text-xs text-muted-foreground">
    {t('Show materials from')}
    <select aria-label={t('Filter by workspace')} value={active} onChange={event => setFilter(event.target.value)} className="h-9 min-w-0 max-w-56 rounded-lg border border-border bg-background px-3 text-sm text-foreground">
      <option value="*">{t('All workspaces')}</option>
      {[...options].map(([id, name]) => <option key={id} value={id}>{name}</option>)}
    </select>
  </label>
  // The same choice sized for a page's own toolbar row. With one workspace
  // there is nothing to choose between, so it is not shown at all.
  const picker = options.size > 1
    ? <select aria-label={t('Filter by workspace')} value={active} onChange={event => setFilter(event.target.value)} className="h-8 min-w-0 max-w-44 rounded-lg border border-border bg-background px-2 text-[12px] text-foreground">
      <option value="*">{t('All workspaces')}</option>
      {[...options].map(([id, name]) => <option key={id} value={id}>{name}</option>)}
    </select>
    : null
  return {
    rows: active === '*' ? rows : rows.filter(row => (row.content_workspace_id ?? '') === active),
    control,
    picker,
    // More than one workspace on screen at once: rows need to say whose they are.
    mixed: active === '*' && options.size > 1,
  }
}

/** What the address says only to open the form (`creationRoute`). */
const FORM_START = ['create', 'materials', 'about']

/** Opens creation when a link arrives with `?create=1`, then drops the flag from the URL. */
export function useCreateRequest(open: () => void) {
  const router = useRouter()
  const pathname = usePathname()
  const query = useSearchParams()
  const openRef = useRef(open)
  useEffect(() => { openRef.current = open }, [open])
  const consumed = useRef(false)
  useEffect(() => {
    if (query.get('create') !== '1') { consumed.current = false; return }
    if (consumed.current) return
    consumed.current = true
    openRef.current()
    const next = new URLSearchParams(query.toString())
    for (const name of FORM_START) next.delete(name)
    router.replace(`${pathname}${next.size ? `?${next}` : ''}`, { scroll: false })
  }, [pathname, query, router])
}

/** Where the learner last chose to save new content; null until there was a choice. */
const SAVE_TO = 'deeptutor.learning.save-to'

const canHold = (row: ChatWorkspaceRegistration) => !row.archived && row.status === 'ready'

/** The same page with its creation form open, in the workspace all writes should go to. */
function creationUrl(pathname: string, query: URLSearchParams, destination: string) {
  const next = new URLSearchParams(query.toString())
  next.delete('dt_workspace'); next.delete('workspace'); next.set('create', '1')
  return scopedUrl(`${pathname}?${next}`, destination)
}

/**
 * Starts new content where the learner last saved some, else in the workspace
 * of this page. Nothing is asked first: the form that opens names the place and
 * lets it be changed (`SaveDestination`).
 */
export function useLearningCreation(open: () => void) {
  const router = useRouter()
  const pathname = usePathname()
  const query = useSearchParams()
  useCreateRequest(open)
  const { workspaces } = useChatWorkspaces()
  const begin = () => {
    const kept = browserStorage.readRaw('local', SAVE_TO)
    const usable = kept === '' || workspaces.some(row => row.workspace_id === kept && canHold(row))
    // Course-created content inherits the course store so its references stay valid.
    if (kept === null || !usable || query.has('course') || kept === activeWorkspaceId()) open()
    else router.push(creationUrl(pathname, query, kept))
  }
  return { begin }
}

/** Where the content of this form goes. Not shown while there is only one place. */
export function SaveDestination({ disabled = false }: { disabled?: boolean }) {
  const { t } = useTranslation()
  const router = useRouter()
  const pathname = usePathname()
  const query = useSearchParams()
  const { workspaces } = useChatWorkspaces()
  const places = workspaces.filter(canHold)
  if (!places.length || query.has('course')) return null
  return <label className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
    <span className="shrink-0">{t('Save to workspace')}</span>
    <select disabled={disabled} value={query.get('dt_workspace') ?? query.get('workspace') ?? ''} onChange={event => {
      browserStorage.writeRaw('local', SAVE_TO, event.target.value)
      carryForm()
      router.push(creationUrl(pathname, query, event.target.value))
    }} className="h-8 min-w-0 max-w-64 rounded-lg border border-border bg-background px-2 text-xs text-foreground outline-none focus:border-ring disabled:opacity-50">
      <option value="">{t('Default workspace')}</option>
      {places.map(row => <option key={row.workspace_id} value={row.workspace_id}>{row.display_name}</option>)}
    </select>
  </label>
}

/** Textbooks on this computer: takes their folder in and goes on with the same form there. */
export function AddSourceFolder() {
  const { t } = useTranslation()
  const router = useRouter()
  const pathname = usePathname()
  const query = useSearchParams()
  const [busy, setBusy] = useState(false)
  // Whether a folder can be chosen is known in the window only.
  const hydrated = useHydrated()
  if (!hydrated || query.has('course')) return null
  if (!canPickWorkspaceDirectory()) return <p className="text-xs leading-5 text-muted-foreground">
    {t('To use textbooks from this computer, press “Add workspace” in the sidebar, choose their folder, and save the new content to that workspace.')}
  </p>
  const add = async () => {
    setBusy(true)
    try {
      const folder = await pickWorkspaceDirectory()
      if (!folder) return
      const row = await openWorkspaceFolder(folder)
      browserStorage.writeRaw('local', SAVE_TO, row.workspace_id)
      carryForm()
      router.push(creationUrl(pathname, query, row.workspace_id))
    } catch (failure) {
      notify(calmActionError(failure, 'open'), { tone: 'info' })
    } finally {
      setBusy(false)
    }
  }
  return <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
    <button type="button" disabled={busy} onClick={() => void add()} className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-border px-3 text-xs font-medium text-foreground transition hover:bg-accent disabled:opacity-50">
      {busy ? <Loader2 size={14} className="animate-spin" /> : <FolderPlus size={14} />}
      {t('Use a folder on this computer')}
    </button>
    <p className="min-w-0 flex-1 text-xs leading-5 text-muted-foreground">
      {t('Its files can be used without uploading. New content is saved to that folder too.')}
    </p>
  </div>
}

export function requestedLearningCreation() {
  return typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('create') === '1'
}

function requestedStart(): CreationStart {
  const query = new URLSearchParams(typeof window === 'undefined' ? '' : window.location.search)
  return { materials: query.get('materials')?.split(',').filter(Boolean) ?? [], about: query.get('about') ?? '' }
}

/** What the page that opened this form starts it with. It stays when another place to save is chosen. */
export function useCreationStart(form: string) {
  const [start] = useCarriedState(`${form}.start`, requestedStart)
  return start
}
