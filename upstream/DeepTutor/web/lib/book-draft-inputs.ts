import type { TopicSourceInput } from '@/lib/learning-api'

/**
 * What a book that is still a draft was created from. The server sends it with
 * the book, because the page that created the draft is gone once the book has
 * an address of its own.
 */
export interface BookDraftSource extends TopicSourceInput {
  /** Only the first part of the material was read. */
  partial?: boolean
}

export interface BookDraftInputs {
  user_intent: string
  source_mode: 'materials' | 'general'
  language: string
  sources: BookDraftSource[]
}

/** The key under which the source picker lists the same material. */
export function draftSourceKey(source: TopicSourceInput): string {
  const meta = source.metadata ?? {}
  const id = source.source_id ?? ''
  if (source.kind === 'workspace_file' && meta.material_id)
    return JSON.stringify([meta.content_workspace_id ?? '', 'reading', meta.material_id])
  if (source.kind === 'workspace_file')
    return JSON.stringify([meta.workspace_id ?? '', 'workspace_file', meta.path ?? id])
  if (source.kind === 'file')
    return JSON.stringify([meta.content_workspace_id ?? '', 'file', meta.kb_name ?? '', meta.path ?? id])
  // Talks with a partner belong to no workspace.
  if (meta.content_workspace_id === undefined && ['question_bank', 'chat', 'partner_group'].includes(source.kind))
    return `${source.kind}:${id}`
  return JSON.stringify([meta.content_workspace_id ?? '', source.kind, id])
}

/** Whether a row of the picker is a material the draft already has. */
export function isDraftSource(
  source: TopicSourceInput,
  row: { key: string; kind: string; sourceId: string; path?: string; kbName?: string }
): boolean {
  if (draftSourceKey(source) === row.key) return true
  const meta = source.metadata ?? {}
  return source.kind === row.kind
    && (source.source_id ?? '') === (row.path || row.sourceId)
    && (meta.kb_name ?? '') === (row.kbName ?? '')
}

/** The same material as a request, without what the server found out about it. */
export function asSourceInput({ partial: _partial, ...source }: BookDraftSource): TopicSourceInput {
  return source
}

const LEVELS: Record<string, string> = {
  introductory: 'Introductory',
  intermediate: 'Intermediate',
  advanced: 'Advanced',
  mixed: 'Mixed levels',
}

/** The proposal names its level by one of four English words, or in the learner's own. */
export function levelLabel(level: string, t: (key: string) => string): string {
  const known = LEVELS[level.trim().toLowerCase()]
  return known ? t(known) : level
}
