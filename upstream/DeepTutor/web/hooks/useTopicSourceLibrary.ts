'use client'

import { calmActionError } from "@/lib/learner-copy";
import type { LearningOrigin } from '@/lib/learning-library'
import { apiFetch, apiUrl } from '@/lib/api'
import { activeWorkspaceId, scopedUrl } from '@/lib/workspace-scope'
import { deepsteamJSON, deepsteamRequest } from '@/lib/deepsteam-api'
import { listWorkspaces } from '@/lib/workspaces-api'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { SUBAGENT_KB_TYPE } from '@/lib/knowledge-helpers'
import type { TopicSourceInput, TopicSourceKind } from '@/lib/learning-api'
import { listNotebookEntries } from '@/lib/notebook-api'
import { entryVerdict } from '@/lib/quiz-verdict'
import { listPartnerGroups, listPartnerGroupSessions } from '@/lib/partner-groups-api'
import { getPartnerSessions, listPartners } from '@/lib/partners-api'

/**
 * `reading` is a document of the reading library. It is saved as a workspace
 * file with a `material_id`, but unlike one it can be used from anywhere.
 */
export type SourceCandidateKind = Exclude<TopicSourceKind, 'goal'> | 'reading'

/**
 * A row that only exists to be opened: a question-bank category, a study
 * partner, a partner group. It holds no text of its own — its children do —
 * so it renders without a checkbox and never enters the selection.
 */
export type SourceContainerKind = 'category' | 'partner' | 'partner_group_root' | 'workspace_directory'

export interface SourceCandidate extends LearningOrigin {
  key: string
  kind: SourceCandidateKind | SourceContainerKind
  sourceId: string
  label: string
  detail: string
  available: boolean
  /** Said in place of "currently unavailable" where the reason is known, as a translation key. */
  whyUnavailable?: string
  /**
   * False for a container row — one that is opened rather than chosen. The
   * selection and the hydration both skip these, so a partner or a category
   * can never travel to the server as a material.
   */
  selectable?: boolean
  /** Whether opening this row fetches a child list. */
  expandable?: boolean
  /**
   * Prompt context carried from the listing that produced this row, so
   * hydration does not re-fetch what the list already showed. Only the
   * outline generator reads it; tutoring reads the real text server-side.
   */
  excerpt?: string
  /**
   * For a `file` candidate, the knowledge base it lives in.
   *
   * Both halves are needed to read it: the KB resolves access, the path
   * resolves the document inside it. `parentKey` is what lets selecting a
   * whole library and one of its files be mutually exclusive.
   */
  kbName?: string
  path?: string
  parentKey?: string
}

export interface SourceLibrary {
  /** On-disk files in the bound workspace; not uploaded copies. */
  workspaceFiles?: SourceCandidate[]
  /** What was uploaded to the reading library: documents, web pages, videos. */
  readings: SourceCandidate[]
  books: SourceCandidate[]
  notebooks: SourceCandidate[]
  knowledgeBases: SourceCandidate[]
  /** Past conversations — what the learner has already worked through. */
  chats: SourceCandidate[]
  /** Questions from every workspace, each carrying its origin. */
  questionSets: SourceCandidate[]
  /** Co-Writer drafts — the learner's own writing on the subject. */
  drafts: SourceCandidate[]
  /** Study partners and partner groups; their transcripts load on open. */
  partners: SourceCandidate[]
  failures: string[]
  workspaceTruncated?: boolean
  workspaceError?: string
}

/** What one expandable row's child list is doing right now. */
export interface SourceChildren {
  candidates: SourceCandidate[]
  loading: boolean
  error: string
}

/** @deprecated Kept as the old name for {@link SourceChildren}. */
export type KnowledgeBaseFiles = SourceChildren

const EMPTY_LIBRARY: SourceLibrary = {
  readings: [],
  books: [],
  notebooks: [],
  knowledgeBases: [],
  chats: [],
  questionSets: [],
  drafts: [],
  partners: [],
  failures: [],
}

//: Entries listed under one question-bank category.
const MAX_CATEGORY_ENTRIES = 50

type Translate = (sentence: string, values?: Record<string, unknown>) => string

interface ReadingRow {
  material_id: string
  title: string
  filename: string
  render_mode: string
  unit_count: number
  /** Not said of a document that was added just now: then it is ready. */
  status?: string
}

/** Under which a document of the reading library is listed. */
export const readingKey = (workspaceId: string, materialId: string) =>
  JSON.stringify([workspaceId, 'reading', materialId])

/** A document of the reading library. */
export function readingCandidate(
  row: ReadingRow,
  workspaceId: string,
  t: Translate
): SourceCandidate {
  return {
    key: readingKey(workspaceId, row.material_id),
    kind: 'reading',
    sourceId: row.material_id,
    label: row.title || row.filename || t('Untitled'),
    detail: row.render_mode === 'pdf' && row.unit_count ? t('{{count}} pages', { count: row.unit_count }) : '',
    available: (row.status ?? 'ready') === 'ready',
    whyUnavailable: row.status === 'failed'
      ? 'This could not be prepared. Try again in Immersive Reading.'
      : 'Still being prepared',
    content_workspace_id: workspaceId,
  }
}

//: Coming back to the window asks again, but not at every click into it.
const REFRESH_MS = 3_000

export function useTopicSourceLibrary(t: Translate, workspaceId = activeWorkspaceId()) {
  const [library, setLibrary] = useState<SourceLibrary>(() => ({ ...EMPTY_LIBRARY, workspaceFiles: workspaceId ? [] : undefined }))
  const [loading, setLoading] = useState(true)
  const [round, setRound] = useState(0)
  /** Look again, behind what is shown: a file was added meanwhile. */
  const refresh = useCallback(() => setRound(value => value + 1), [])
  const shown = useRef<string | null>(null)

  // Child lists are fetched per row, only when the learner opens one: a
  // workspace with a dozen libraries, categories and partners would otherwise
  // pay for every listing to answer a question about one of them.
  const [childLists, setChildLists] = useState<Record<string, SourceChildren>>({})

  const openedFolders = useRef(new Map<string, SourceCandidate>())

  const loadChildren = useCallback(
    async (candidate: SourceCandidate) => {
      const parentKey = candidate.key
      if (candidate.kind === 'workspace_directory') openedFolders.current.set(parentKey, candidate)
      setChildLists(previous =>
        previous[parentKey]?.candidates.length
          ? previous
          : {
              ...previous,
              [parentKey]: { candidates: [], loading: true, error: '' },
            }
      )
      try {
        const listed = await fetchChildren(candidate, t)
        setChildLists(previous => ({
          ...previous,
          [parentKey]: { loading: false, error: '', candidates: listed },
        }))
      } catch (reason) {
        setChildLists(previous =>
          previous[parentKey]?.candidates.length
            ? previous
            : {
                ...previous,
                [parentKey]: {
                  candidates: [],
                  loading: false,
                  error: calmActionError(reason, 'load'),
                },
              }
        )
      }
    },
    [t]
  )

  useEffect(() => {
    let disposed = false
    const again = shown.current === workspaceId
    if (again) openedFolders.current.forEach(folder => void loadChildren(folder))
    else {
      openedFolders.current.clear()
      setLoading(true)
    }
    const kinds = ['books', 'notebooks', 'knowledge', 'chats', 'practice', 'drafts', 'materials'] as const
    Promise.all([
      Promise.allSettled(
        kinds.map(kind =>
          sourceRequest<{ items: Record<string, unknown>[]; unavailable_workspaces: string[] }>(
            `/api/dashboard/source-library/${kind}`,
            ''
          )
        )
      ),
      listPartners().catch(() => []),
      listPartnerGroups().catch(() => []),
      workspaceId ? registeredName(workspaceId).then(name => listWorkspaceFiles(workspaceId, '', name)).then(value => ({ ...value, error: '' })).catch(reason => ({ candidates: [], truncated: false, error: calmActionError(reason, "action") })) : Promise.resolve({ candidates: [], truncated: false, error: '' }),
    ]).then(([results, partners, groups, workspace]) => {
      if (disposed) return
      // What is shown stays when looking again does not work.
      if (again && (workspace.error || results.some(result => result.status === 'rejected'))) return
      const failures: string[] = []
      const rows = (index: number) => {
        const result = results[index]
        if (result.status === 'rejected') {
          failures.push(kinds[index])
          return []
        }
        if (result.value.unavailable_workspaces.length) failures.push(kinds[index])
        return result.value.items
      }
      const candidate = (
        row: Record<string, unknown>,
        kind: SourceCandidateKind,
        id: unknown,
        label: unknown,
        detail: unknown = ''
      ): SourceCandidate => ({
        key: JSON.stringify([row.content_workspace_id ?? '', kind, id]),
        kind,
        sourceId: String(id),
        label: String(label || t('Untitled')),
        detail: String(detail || ''),
        content_workspace_id: String(row.content_workspace_id ?? ''),
        content_workspace_name: String(row.content_workspace_name || ''),
        available: row.available !== false && !row.unreadable,
      })
      setLibrary({
        workspaceFiles: workspaceId ? workspace.candidates : undefined,
        workspaceTruncated: workspace.truncated,
        workspaceError: workspace.error,
        readings: rows(6).map(row => ({
          ...readingCandidate(row as unknown as ReadingRow, String(row.content_workspace_id ?? ''), t),
          content_workspace_name: String(row.content_workspace_name || ''),
        })),
        books: rows(0).map(row => candidate(row, 'book', row.id, row.title)),
        notebooks: rows(1).map(row => candidate(row, 'notebook', row.id, row.name)),
        knowledgeBases: rows(2)
          .filter(
            row => (row.metadata as Record<string, unknown> | undefined)?.type !== SUBAGENT_KB_TYPE
          )
          .map(row => ({
            ...candidate(row, 'knowledge_base', row.id || row.name, row.name),
            expandable: true,
          })),
        chats: rows(3).map(row => ({
          ...candidate(row, 'chat', row.session_id, row.title),
          excerpt: String(row.last_message || ''),
        })),
        questionSets: rows(4).map(row => ({
          ...candidate(row, 'question_bank', row.id, row.question),
          excerpt: String(row.question || ''),
        })),
        drafts: rows(5).map(row => ({
          ...candidate(row, 'cowriter', row.id, row.title),
          excerpt: String(row.preview || ''),
        })),
        partners: [
          ...partners.map(row => ({
            key: `partner:${row.partner_id}`,
            kind: 'partner' as const,
            sourceId: row.partner_id,
            label: row.name,
            detail: '',
            available: true,
            selectable: false,
            expandable: true,
          })),
          ...groups.map(row => ({
            key: `partner_group_root:${row.group_id}`,
            kind: 'partner_group_root' as const,
            sourceId: row.group_id,
            label: row.name,
            detail: '',
            available: true,
            selectable: false,
            expandable: true,
          })),
        ],
        failures: workspace.error ? [...failures, workspace.error] : failures,
      })
      shown.current = workspaceId
      setLoading(false)
    })
    return () => {
      disposed = true
    }
  }, [t, workspaceId, round, loadChildren])

  // A file that was saved into the folder, or a document that has been prepared,
  // while this form stood open.
  useEffect(() => {
    let last = Date.now()
    const back = () => {
      if (document.visibilityState !== 'visible' || Date.now() - last < REFRESH_MS) return
      last = Date.now()
      refresh()
    }
    window.addEventListener('focus', back)
    document.addEventListener('visibilitychange', back)
    return () => {
      window.removeEventListener('focus', back)
      document.removeEventListener('visibilitychange', back)
    }
  }, [refresh])

  const candidates = useMemo(
    () =>
      [
        ...(library.workspaceFiles ?? []),
        ...library.readings,
        ...library.books,
        ...library.notebooks,
        ...library.knowledgeBases,
        ...library.chats,
        ...library.questionSets,
        ...library.drafts,
        ...library.partners,
        ...Object.values(childLists).flatMap(entry => entry.candidates),
        // Containers are opened, never chosen — keeping them out here means
        // neither the selection nor hydration has to know about them.
      ].filter(candidate => candidate.selectable !== false),
    [library, childLists]
  )
  return { library, loading, candidates, childLists, loadChildren, refresh }
}

/** One expandable row's children, by kind. Throws so the caller can show why. */
async function fetchChildren(
  candidate: SourceCandidate,
  t: Translate
): Promise<SourceCandidate[]> {
  const parentKey = candidate.key
  if (candidate.kind === 'workspace_directory') {
    const result = await listWorkspaceFiles(
      candidate.content_workspace_id ?? '', candidate.path ?? '', candidate.content_workspace_name)
    return result.candidates.map(child => ({ ...child, parentKey }))
  }
  if (candidate.kind === 'knowledge_base') {
    const kbName = candidate.sourceId
    const { files: listed } = await sourceRequest<{
      files: import('@/features/knowledge/model/types').KnowledgeBaseFile[]
    }>(
      `/api/knowledge-bases/${encodeURIComponent(kbName)}/files?resource_library=true`,
      candidate.content_workspace_id
    )
    return (
      listed
        // Folders are organisational only — they hold no text to ground an
        // outline in, and their files are listed by full path anyway.
        .filter(entry => entry.type !== 'folder')
        .map(entry => ({
          key: JSON.stringify([candidate.content_workspace_id ?? '', 'file', kbName, entry.name]),
          kind: 'file' as const,
          sourceId: entry.name,
          label: entry.name,
          detail: t('File in {{name}}', { name: candidate.label }),
          available: true,
          kbName,
          path: entry.name,
          parentKey,
          content_workspace_id: candidate.content_workspace_id,
          content_workspace_name: candidate.content_workspace_name,
        }))
    )
  }
  if (candidate.kind === 'category') {
    const { items } = await listNotebookEntries({
      category_id: Number(candidate.sourceId),
      limit: MAX_CATEGORY_ENTRIES,
    })
    return items.map(entry => ({
      key: `question_bank:${entry.id}`,
      kind: 'question_bank' as const,
      sourceId: String(entry.id),
      label: entry.question.slice(0, 80) || t('Untitled question'),
      detail: {
        correct: t('Answered correctly'),
        partial: t('Partly right'),
        incorrect: t('Answered wrong'),
        ungraded: t('Not judged yet'),
        voided: t('Withdrawn, the question was faulty'),
      }[entryVerdict(entry)],
      available: true,
      excerpt: entry.question,
      parentKey,
    }))
  }
  if (candidate.kind === 'partner') {
    const sessions = await getPartnerSessions(candidate.sourceId)
    return sessions.map(session => ({
      key: `chat:partner:${candidate.sourceId}:${session.session_key}`,
      kind: 'chat' as const,
      // The reference form chat's own transcript reader understands.
      sourceId: `partner:${candidate.sourceId}:${session.session_key}`,
      label: session.title || t('Untitled conversation'),
      detail: t('{{count}} messages', { count: session.message_count }),
      available: true,
      excerpt: session.last_message || '',
      parentKey,
    }))
  }
  if (candidate.kind === 'partner_group_root') {
    const sessions = await listPartnerGroupSessions(candidate.sourceId)
    return sessions.map(session => ({
      key: `partner_group:${candidate.sourceId}:${session.session_key}`,
      kind: 'partner_group' as const,
      sourceId: `${candidate.sourceId}:${session.session_key}`,
      label: session.title || t('Untitled discussion'),
      detail: t('{{count}} messages', { count: session.message_count }),
      available: true,
      parentKey,
    }))
  }
  return []
}

/**
 * Add or remove one source from the selection.
 *
 * The rule that needs stating: selecting a whole knowledge base drops the
 * individual documents picked out of it. Sending both means the same material
 * arrives twice — once as retrieval over the library, once as extracted file
 * text — and is counted twice when the outline's coverage is measured.
 *
 * Pure, and exported, so the wizard and its test cannot disagree about it.
 */
export function toggleSourceSelection(
  selected: Set<string>,
  key: string,
  candidates: readonly SourceCandidate[]
): Set<string> {
  const next = new Set(selected)
  if (next.has(key)) {
    next.delete(key)
    return next
  }
  next.add(key)
  for (const candidate of candidates) {
    if (candidate.parentKey === key) next.delete(candidate.key)
  }
  return next
}

/** A file as the server knows it: its text is read there, so nothing is fetched for it here. */
export function fileSource(candidate: SourceCandidate): TopicSourceInput | null {
  const { kind, sourceId, label, available, content_workspace_id: origin } = candidate
  if (kind !== 'workspace_file' && kind !== 'reading') return null
  const path = kind === 'reading' ? label : candidate.path || sourceId
  return {
    kind: 'workspace_file',
    source_id: kind === 'reading' ? sourceId : path,
    label,
    excerpt: '',
    available,
    metadata: {
      ...(kind === 'reading' ? { material_id: sourceId } : { workspace_id: origin ?? '' }),
      path,
      ...(origin === undefined ? {} : { content_workspace_id: origin }),
    },
  }
}

/** Resolve a selected source to bounded prompt context; failures stay visible. */
export async function hydrateTopicSource(candidate: SourceCandidate): Promise<TopicSourceInput> {
  const source = fileSource(candidate) ?? (await hydrateSource(candidate))
  return candidate.content_workspace_id === undefined
    ? source
    : {
        ...source,
        metadata: { ...source.metadata, content_workspace_id: candidate.content_workspace_id },
      }
}

async function hydrateSource(candidate: SourceCandidate): Promise<TopicSourceInput> {
  try {
    if (candidate.kind === 'book') {
      const { spine } = await sourceRequest<{
        spine: { chapters: { title: string; learning_objectives: string[]; summary: string }[] }
      }>(
        `/api/books/${encodeURIComponent(candidate.sourceId)}/spine`,
        candidate.content_workspace_id
      )
      return {
        kind: 'book',
        source_id: candidate.sourceId,
        label: candidate.label,
        excerpt: spine.chapters
          .map(
            chapter =>
              `${chapter.title}: ${[...chapter.learning_objectives, chapter.summary]
                .filter(Boolean)
                .join('; ')}`
          )
          .join('\n')
          .slice(0, 8_000),
        available: true,
        metadata: { chapter_count: spine.chapters.length },
      }
    }
    if (candidate.kind === 'notebook') {
      const notebook = await sourceRequest<import('@/lib/notebook-api').NotebookDetail>(
        `/api/notebooks/${encodeURIComponent(candidate.sourceId)}`,
        candidate.content_workspace_id
      )
      return {
        kind: 'notebook',
        source_id: candidate.sourceId,
        label: candidate.label,
        excerpt: notebook.records
          .slice(0, 16)
          .map(
            record =>
              `${record.title}\n${record.summary || record.user_query || ''}\n${record.output || ''}`
          )
          .join('\n\n')
          .slice(0, 8_000),
        available: true,
        metadata: { record_count: notebook.records.length },
      }
    }
    if (candidate.kind === 'file') {
      // No excerpt: the browser cannot read a PDF out of the knowledge base,
      // so the server extracts the text while grounding the outline (see
      // `_ground_file_source`). What travels from here is the address.
      return {
        kind: 'file',
        source_id: candidate.path || candidate.sourceId,
        label: candidate.label,
        excerpt: '',
        available: candidate.available,
        metadata: {
          kb_name: candidate.kbName || '',
          path: candidate.path || candidate.sourceId,
        },
      }
    }
    if (
      candidate.kind === 'chat' ||
      candidate.kind === 'question_bank' ||
      candidate.kind === 'cowriter' ||
      candidate.kind === 'partner_group'
    ) {
      // The listing already showed enough to ground an outline, and the full
      // text is read server-side during tutoring — so hydration here is an
      // address plus what the learner just looked at, not another fetch.
      return {
        kind: candidate.kind,
        source_id: candidate.sourceId,
        label: candidate.label,
        excerpt: (candidate.excerpt || candidate.detail).slice(0, 4_000),
        available: candidate.available,
      }
    }
    return {
      kind: 'knowledge_base',
      source_id: candidate.sourceId,
      label: candidate.label,
      excerpt: candidate.detail,
      available: candidate.available,
    }
  } catch {
    return {
      // Containers never reach hydration (they are filtered out of
      // `candidates`), so the cast is narrowing a type, not a guess.
      kind: candidate.kind as TopicSourceKind,
      source_id: candidate.sourceId,
      label: candidate.label,
      excerpt: '',
      available: false,
      metadata: { unavailable_during_generation: true },
    }
  }
}

export async function sourceRequest<T>(path: string, workspaceId = ''): Promise<T> {
  const response = await apiFetch(apiUrl(scopedUrl(path, workspaceId)), { cache: 'no-store' })
  if (!response.ok) throw new Error(`Could not load source (${response.status})`)
  return response.json() as Promise<T>
}

/** The name the learner gave the folder; without it a row would show an internal id. */
async function registeredName(workspaceId: string): Promise<string> {
  const rows = await listWorkspaces().catch(() => [])
  return rows.find(row => row.workspace_id === workspaceId)?.display_name ?? ''
}

/** Listing only: file contents stay on disk until the trusted reader needs them. */
export async function listWorkspaceFiles(workspaceId: string, path: string, workspaceName = ''): Promise<{ candidates: SourceCandidate[]; truncated: boolean }> {
  const value = await deepsteamRequest<{ ok?: boolean; error?: string; entries: Array<{ path: string; name: string; is_dir: boolean; size_bytes?: number; supported?: boolean }>; truncated?: boolean }>(
    `/workspaces/${encodeURIComponent(workspaceId)}/documents/list`, deepsteamJSON({ path, limit: 200 })
  )
  if (value.ok === false) throw new Error(value.error || 'Workspace files are unavailable')
  const candidates: SourceCandidate[] = (value.entries ?? []).map(entry => ({
    key: JSON.stringify([workspaceId, entry.is_dir ? 'workspace_directory' : 'workspace_file', entry.path]),
    kind: entry.is_dir ? 'workspace_directory' : 'workspace_file',
    sourceId: entry.path,
    path: entry.path,
    label: entry.name,
    // At the top of the folder the path is the name again.
    detail: entry.path === entry.name ? '' : entry.path,
    available: entry.is_dir || entry.supported !== false,
    whyUnavailable: 'This kind of file cannot be read here.',
    selectable: !entry.is_dir,
    expandable: entry.is_dir,
    content_workspace_id: workspaceId,
    content_workspace_name: workspaceName,
  }))
  return { candidates, truncated: value.truncated === true }
}
