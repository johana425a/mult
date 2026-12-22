'use client'

import { useEffect, useRef, useState } from 'react'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { useChatWorkspaces } from '@/hooks/useChatWorkspaces'
import { activeWorkspaceId, scopedUrl } from '@/lib/workspace-scope'
import type { LearningOrigin } from '@/lib/learning-library'
import type { ChatWorkspaceRegistration } from '@/lib/workspaces-api'
import { browserStorage } from '@/shared/storage'

export function workspaceName(row: LearningOrigin, t: TFunction) {
  // An internal id tells the learner nothing, so a missing name is said as such.
  return row.content_workspace_name || t(row.content_workspace_id ? 'Unnamed workspace' : 'Default workspace')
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
    next.delete('create')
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
      router.push(creationUrl(pathname, query, event.target.value))
    }} className="h-8 min-w-0 max-w-64 rounded-lg border border-border bg-background px-2 text-xs text-foreground outline-none focus:border-ring disabled:opacity-50">
      <option value="">{t('Default workspace')}</option>
      {places.map(row => <option key={row.workspace_id} value={row.workspace_id}>{row.display_name}</option>)}
    </select>
  </label>
}

export function requestedLearningCreation() {
  return typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('create') === '1'
}
