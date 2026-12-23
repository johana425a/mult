import { apiFetch, apiUrl } from '@/lib/api'
import type { TopicSourceInput } from '@/lib/learning-api'
import { fileProblem } from '@/lib/reading-notes'
import { activeWorkspaceId, scopedUrl } from '@/lib/workspace-scope'

/**
 * How far one material has been read on this computer. A file is read once,
 * behind everything else; a scanned textbook takes a quarter of an hour for
 * that (`Progress` in deeptutor/learning/whole_documents.py).
 */
export interface MaterialProgress {
  /** `waiting`: it takes long, and only a look at it was taken so far. */
  state: 'ready' | 'reading' | 'waiting' | 'failed'
  units_read: number
  unit_count: number
  /** `documents` for a knowledge base, whose documents are counted. */
  format: string
  /** Its pages are pictures, and their text has to be recognized. */
  recognized: boolean
  /** No text was found. `pictures` tells whether there is something to look at. */
  empty: boolean
  pictures: boolean
  /** For the rest of it, judged by what has been read. */
  seconds_left: number | null
  error: string
}

type Translate = (sentence: string, values?: Record<string, unknown>) => string

const POLL_MS = 2_500
//: Longer than a restart of the local service takes.
const MISSED_POLLS = 8

/** Whether there are files behind a material, which are read first. A notebook is text already. */
export function hasFiles({ kind }: TopicSourceInput): boolean {
  return kind === 'workspace_file' || kind === 'file' || kind === 'knowledge_base'
}

interface Reading {
  /** Read them to their end; without it, long ones are only looked at. */
  whole: boolean
  /** The goal that has them, or what a book is to teach: it decides what is read of a large base. */
  pathId?: string
  goal?: string
  workspaceId?: string
  signal?: AbortSignal
}

/** How far each file has been read. Asking begins the reading. */
export async function materialProgress(
  files: readonly TopicSourceInput[],
  { whole, pathId, goal, workspaceId = activeWorkspaceId(), signal }: Reading
): Promise<MaterialProgress[]> {
  const response = await apiFetch(
    apiUrl(scopedUrl('/api/mastery-paths/materials/progress', workspaceId)),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // Its excerpt is no part of the question, and a stored one may be too long to send.
      body: JSON.stringify({
        sources: files.map(({ excerpt: _excerpt, ...file }) => file),
        whole,
        path_id: pathId,
        goal,
      }),
      signal,
    }
  )
  if (!response.ok) throw new Error(`Could not ask about the materials (${response.status})`)
  return ((await response.json()) as { materials: MaterialProgress[] }).materials
}

/** Whether more can be expected of a file. Without `whole`, one look at a long one is all. */
export function isUnderWay(progress: MaterialProgress, whole: boolean): boolean {
  return progress.state === 'reading' || (whole && progress.state === 'waiting')
}

/**
 * The places of those to ask about. All knowledge bases together have room for
 * so many documents, so as long as one is *open* they are asked about together.
 */
export function toAskAbout(
  files: readonly TopicSourceInput[],
  open: (index: number) => boolean
): number[] {
  const isBase = (index: number) => files[index].kind === 'knowledge_base'
  const places = files.map((_, index) => index)
  const bases = places.some(index => isBase(index) && open(index))
  return places.filter(index => open(index) || (bases && isBase(index)))
}

/** Ask again and again until none of the files is being read any more. */
export async function followMaterials(
  files: readonly TopicSourceInput[],
  options: Reading & { onProgress?: (rows: MaterialProgress[]) => void }
): Promise<MaterialProgress[]> {
  let rows: MaterialProgress[] = []
  // One that is done with is not asked about again: that would try a refused file
  // once more, and its reason would come and go on the screen.
  let open = files.map((_, index) => index)
  let missed = 0
  for (;;) {
    try {
      const said = await materialProgress(open.map(index => files[index]), options)
      missed = 0
      rows = files.map((_, index) => said[open.indexOf(index)] ?? rows[index])
      options.onProgress?.(rows)
      open = toAskAbout(files, index => isUnderWay(rows[index], options.whole))
      if (!open.length) return rows
    } catch (error) {
      if (options.signal?.aborted || ++missed > MISSED_POLLS) throw error
    }
    await pause(options.signal)
  }
}

function pause(signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const stop = () => {
      clearTimeout(timer)
      reject(signal?.reason)
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', stop)
      resolve()
    }, POLL_MS)
    if (signal?.aborted) stop()
    else signal?.addEventListener('abort', stop, { once: true })
  })
}

/** Nothing of this file can be used, neither text nor pictures. */
export function isUnusable(progress: MaterialProgress): boolean {
  return progress.state === 'failed'
    ? progress.units_read === 0
    : progress.state === 'ready' && progress.empty && !progress.pictures
}

/** What there is to say about a file; nothing about one that is simply there. */
export function materialNote(
  progress: MaterialProgress,
  t: Translate
): { text: string; tone: 'busy' | 'quiet' | 'problem' } | null {
  if (progress.state === 'failed') return { tone: 'problem', text: whyNot(progress, t) }
  if (progress.state === 'reading') return { tone: 'busy', text: readingLine(progress, t) }
  if (progress.state === 'waiting') {
    const time = progress.seconds_left === null ? t('a while') : aboutTime(progress.seconds_left, t)
    return {
      tone: 'quiet',
      text: progress.recognized
        ? t('Scanned pages. Recognizing their text takes {{time}} the first time they are used.', { time })
        : t('A long document. Reading it takes {{time}} the first time it is used.', { time }),
    }
  }
  if (!progress.empty) {
    // The reading has ended, but not at the end of the document.
    return progress.units_read < progress.unit_count ? { tone: 'problem', text: whyNot(progress, t) } : null
  }
  return {
    tone: 'problem',
    text: progress.pictures
      ? t('No text was found in it. Only its pictures can be used.')
      : t('This file has no text to read.'),
  }
}

/** "Recognizing text · 36 of 300 pages · about 9 min left" */
function readingLine(progress: MaterialProgress, t: Translate): string {
  const parts = [progress.recognized ? t('Recognizing text') : t('Being read')]
  if (progress.units_read && progress.unit_count) parts.push(howFar(progress, t))
  const seconds = progress.seconds_left
  if (seconds !== null) parts.push(t('{{time}} left', { time: aboutTime(seconds, t) }))
  return parts.join(' · ')
}

function howFar(progress: MaterialProgress, t: Translate): string {
  const { units_read: read, unit_count: count, format } = progress
  if (format === 'documents') return t('{{read}} of {{count}} documents', { read, count })
  if (hasPages(progress)) return t('{{read}} of {{count}} pages', { read, count })
  return `${Math.min(99, Math.round((100 * read) / count))}%`
}

function hasPages({ format }: MaterialProgress): boolean {
  return format === 'pdf' || format === 'pptx'
}

function whyNot(progress: MaterialProgress, t: Translate): string {
  if (progress.format === 'documents')
    return t('None of its documents could be read in full. Only a search finds passages in them.')
  if (!progress.units_read) return t(fileTrouble(progress.error))
  return hasPages(progress)
    ? t('Only the first {{read}} of {{count}} pages could be read.', {
        read: progress.units_read,
        count: progress.unit_count,
      })
    : t('Only the first part of it could be read.')
}

/**
 * Why a file cannot be used, as a translation key. The codes come from
 * `workspace_sources.py` and `reading_documents.py` in deeptutor/learning.
 */
export function fileTrouble(code: string): string {
  const reason = code.replace(/^workspace_document_/, '')
  return (
    fileProblem(reason) ??
    {
      gone: 'This file cannot be found. It may have been moved, renamed or deleted.',
      changed_reselect_source: 'This file was changed after it was chosen. Choose it again.',
      scope_mismatch: 'This file belongs to another workspace and cannot be used here.',
    }[reason] ??
    'This file could not be read just now. Try again in a moment.'
  )
}

/** As exact as the guess behind it. */
export function aboutTime(seconds: number, t: Translate): string {
  const minutes = Math.round(seconds / 60)
  if (minutes < 1) return t('less than a minute')
  if (minutes < 60) return t('about {{count}} min', { count: minutes })
  const tens = Math.round(minutes / 10)
  const [hours, rest] = [Math.floor(tens / 6), (tens % 6) * 10]
  return rest
    ? t('about {{hours}} h {{minutes}} min', { hours, minutes: rest })
    : t('about {{hours}} h', { hours })
}
