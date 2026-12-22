'use client'

import { PageContainer, PageHeader } from '@/components/layout/FeaturePage'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ChevronUp, Database, Loader2, Pencil, Sparkles, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { LearnerFacingError, learnerActionErrorText } from '@/lib/learner-failure'
import { useAppShell } from '@/context/AppShellContext'
import { useFormDraft } from '@/hooks/useFormDraft'
import { SaveDestination } from '@/components/learning/LibraryWorkspace'
import type { Book, BookDepth, BookProposal } from '@/lib/book-types'
import type { TopicSourceInput } from '@/lib/learning-api'
import {
  useTopicSourceLibrary,
  hydrateTopicSource,
  toggleSourceSelection,
} from '@/hooks/useTopicSourceLibrary'
import { SourcesStep } from '@/components/space/learning/TopicWizardSteps'
import Tooltip from '@/shared/ui/Tooltip'
import { UnifiedModelControl } from '@/components/common/UnifiedModelControl'
import type { LLMSelection } from '@/features/chat/model/protocol'
import { WorkspaceSourceStatus } from '@/components/workspaces/WorkspaceSourceStatus'
import { activeWorkspaceId } from '@/lib/workspace-scope'
import { asSourceInput, draftSourceKey, isDraftSource, levelLabel, type BookDraftInputs } from '@/lib/book-draft-inputs'

/**
 * Languages a book can be written in, plus the request-driven default.
 *
 * Mirrors `_LANGUAGE_LABELS` in `deeptutor/services/prompt/language.py`, which
 * has always handled all of these — the picker offered only English and
 * Chinese, so everyone else got a book in a language they didn't ask for
 * (issue #471). Labels are endonyms: someone looking for their own language
 * scans for the word they'd write it in.
 */
const BOOK_LANGUAGES: Array<{ code: string; label: string }> = [
  { code: 'auto', label: 'Auto' },
  { code: 'en', label: 'English' },
  { code: 'zh', label: '简体中文' },
  { code: 'zh-tw', label: '繁體中文' },
  { code: 'ja', label: '日本語' },
  { code: 'ko', label: '한국어' },
  { code: 'es', label: 'Español' },
  { code: 'fr', label: 'Français' },
  { code: 'de', label: 'Deutsch' },
  { code: 'uk', label: 'Українська' },
  { code: 'ru', label: 'Русский' },
  { code: 'pt', label: 'Português' },
  { code: 'it', label: 'Italiano' },
]

const DEPTH_OPTIONS: Array<{ value: BookDepth; label: string; hint: string }> = [
  {
    value: 'brief',
    label: 'Brief',
    hint: 'Roughly half the prose per chapter — a fast orientation.',
  },
  {
    value: 'standard',
    label: 'Standard',
    hint: 'The default balance of explanation, examples and practice.',
  },
  {
    value: 'deep',
    label: 'Deep',
    hint: 'Longer treatments with more worked detail. Takes noticeably longer.',
  },
]

export interface BookCreatorProps {
  back?: ReactNode
  onCreate: (payload: {
    source_refs: TopicSourceInput[]
    source_mode: 'materials' | 'general'
    user_intent: string
    chat_session_id: string
    chat_selections: Array<{ session_id: string; message_ids: number[] }>
    knowledge_bases: string[]
    notebook_refs: Array<Record<string, unknown>>
    question_categories: number[]
    question_entries: number[]
    language: string
    fallback_language: string
    depth: BookDepth
    llm_selection: LLMSelection | null
  }) => void | Promise<void>
  loading?: boolean
  /** The draft being edited, when one was reopened from the library. */
  book?: Book | null
  /** What that draft was created from: the form starts from it. */
  inputs?: BookDraftInputs | null
  proposal?: BookProposal | null
  onConfirmProposal?: (edited: BookProposal) => void | Promise<void>
  confirmLoading?: boolean
}

export default function BookCreator({
  back,
  onCreate,
  loading = false,
  book = null,
  inputs = null,
  proposal = null,
  onConfirmProposal,
  confirmLoading = false,
}: BookCreatorProps) {
  const { t, i18n } = useTranslation()
  const { language: appLanguage } = useAppShell()
  const [intent, setIntent, forgetIntent] = useFormDraft('new-book', book ? (inputs?.user_intent ?? '') : undefined)
  const [language, setLanguage] = useState<string>(() =>
    BOOK_LANGUAGES.some(option => option.code === inputs?.language) ? inputs!.language : 'auto'
  )
  const [depth, setDepth] = useState<BookDepth>(book?.depth ?? 'standard')
  const [llmSelection, setLLMSelection] = useState<LLMSelection | null>(book?.llm_selection ?? null)
  const [sourceMode, setSourceMode] = useState<'materials' | 'general'>(() => inputs?.source_mode ?? ((book?.content_workspace_id ?? activeWorkspaceId()) ? 'materials' : 'general'))
  const {
    library,
    loading: libraryLoading,
    candidates,
    childLists,
    loadChildren,
  } = useTopicSourceLibrary(t, book?.content_workspace_id)
  // Materials the draft already has. The picker loads folders only when they
  // are opened, so a file chosen before is often not in its list.
  const [saved] = useState(
    () => new Map((inputs?.sources ?? []).map(source => [draftSourceKey(source), source] as const))
  )
  const [selected, setSelected] = useState<Set<string>>(() => new Set(saved.keys()))
  const [sourceError, setSourceError] = useState('')
  const [preparing, setPreparing] = useState(false)
  const kept = [...saved].filter(([key]) => selected.has(key))
  const picked = candidates.filter(
    item => selected.has(item.key) && !kept.some(([, source]) => isDraftSource(source, item))
  )
  // The proposal lists what its own draft was made from, not what the form
  // above it is being changed to.
  const materials: ProposalMaterial[] = inputs
    ? [...saved].map(([key, source]) => ({
        key,
        label: source.label,
        state: source.available === false ? 'unread' : source.partial ? 'partly' : 'read',
      }))
    : sourceMode === 'general' ? [] : picked.map(item => ({ key: item.key, label: item.label, state: 'read' }))
  const selectedKbs = new Set([
    ...kept.filter(([, source]) => source.kind === 'knowledge_base').map(([, source]) => source.source_id ?? ''),
    ...picked.filter(item => item.kind === 'knowledge_base').map(item => item.sourceId),
  ])
  const [editProposal, setEditProposal] = useState<BookProposal | null>(null)
  const [formCollapsed, setFormCollapsed] = useState(false)
  const lastSeenProposalIdRef = useRef<string | null>(null)

  // Auto-collapse the form once the proposal first arrives (never overwrites
  // a manual expand later because we only fire on identity change).
  useEffect(() => {
    const id = proposal ? proposal.title || '_proposal_' : null
    if (id && id !== lastSeenProposalIdRef.current) {
      setFormCollapsed(true)
      // A new proposal replaces the old one outright. Keeping the previous
      // edits would show text belonging to a proposal that no longer exists —
      // and confirming would submit it.
      setEditProposal(null)
    }
    lastSeenProposalIdRef.current = id
  }, [proposal])

  const handleCreate = async () => {
    if (!intent.trim() || preparing) return
    setPreparing(true)
    setSourceError('')
    try {
      if (sourceMode === 'materials' && kept.length + picked.length === 0) {
        throw new LearnerFacingError(t('Choose at least one source below. Workspace files can be selected directly without uploading.'))
      }
      const source_refs = sourceMode === 'general' ? [] : [
        ...kept.map(([, source]) => asSourceInput(source)),
        ...await Promise.all(picked.map(hydrateTopicSource)),
      ]
      await onCreate({
        user_intent: intent,
        source_refs,
        source_mode: sourceMode,
        depth,
        llm_selection: llmSelection,
        chat_session_id: '',
        chat_selections: [],
        knowledge_bases: sourceMode === 'general' ? [] : Array.from(selectedKbs),
        notebook_refs: [],
        question_categories: [],
        question_entries: [],
        language,
        fallback_language: appLanguage,
      })
      forgetIntent()
    } catch (err) {
      setSourceError(learnerActionErrorText(err, 'create', i18n?.language))
    } finally {
      setPreparing(false)
    }
  }
  const currentProposal = editProposal || proposal
  const summaryChips = sourceMode === 'general'
    ? [{ icon: Sparkles, label: t('Create from a topic') }]
    : selected.size
    ? [{ icon: Database, label: t('{{count}} selected', { count: selected.size }) }]
    : []

  return (
    <PageContainer>
      {back && <div className="mb-5">{back}</div>}
      <PageHeader title={t('Create a new book')} description={t('Describe what you want to learn, then pick the knowledge sources to fuse into a structured, interactive book.')} />
      <div className="space-y-5">
      {!book && <SaveDestination disabled={loading || preparing} />}
      <WorkspaceSourceStatus workspaceId={book?.content_workspace_id} />

      <div className="rounded-2xl border border-[var(--border)] bg-[var(--card)] shadow-sm">
        <button
          type="button"
          onClick={() => setFormCollapsed(v => !v)}
          className="flex w-full items-center justify-between gap-3 rounded-t-2xl px-5 py-3 text-left hover:bg-[var(--muted)]/40"
        >
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold text-[var(--foreground)]">
                {formCollapsed ? t('Inputs') : t('Configure inputs')}
              </span>
              {formCollapsed && intent.trim() && (
                <span className="truncate text-xs text-[var(--muted-foreground)]">
                  · {clip(intent, 90)}
                </span>
              )}
            </div>
            {formCollapsed && (
              <div className="mt-1 flex flex-wrap items-center gap-1.5">
                {summaryChips.length === 0 ? (
                  <span className="text-[11px] text-[var(--muted-foreground)]">
                    {t('No knowledge sources selected')}
                  </span>
                ) : (
                  summaryChips.map((chip, i) => (
                    <span
                      key={i}
                      className="inline-flex items-center gap-1 rounded-full bg-[var(--primary)]/10 px-2 py-0.5 text-[11px] font-medium text-[var(--primary)]"
                    >
                      <chip.icon className="h-3 w-3" />
                      {chip.label}
                    </span>
                  ))
                )}
              </div>
            )}
          </div>
          <span className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] text-[var(--muted-foreground)]">
            {formCollapsed ? (
              <>
                <Pencil className="h-3 w-3" />
                {t('Edit')}
              </>
            ) : (
              <ChevronUp className="h-3.5 w-3.5" />
            )}
          </span>
        </button>

        {!formCollapsed && (
          <div className="space-y-4 px-5 pb-5">
            <label className="block">
              <span className="text-xs font-semibold uppercase tracking-[0.16em] text-[var(--muted-foreground)]">
                {t('Learning intent')}
              </span>
              <textarea
                value={intent}
                onChange={e => setIntent(e.target.value)}
                rows={5}
                placeholder={t(
                  'e.g. Build intuition for transformer attention with derivations and exercises.'
                )}
                className="mt-1.5 w-full resize-none rounded-xl border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-sm text-[var(--foreground)] outline-none focus:border-[var(--primary)]/50"
              />
            </label>

            <fieldset className="flex flex-wrap items-center gap-3 rounded-xl border border-border p-3 text-sm">
              <legend className="px-1 text-xs text-muted-foreground">{t('Book sources')}</legend>
              <label className="flex items-center gap-2"><input type="radio" name="book-source-mode" value="materials" checked={sourceMode === 'materials'} onChange={() => setSourceMode('materials')} />{t('Create from materials')}</label>
              <label className="flex items-center gap-2"><input type="radio" name="book-source-mode" value="general" checked={sourceMode === 'general'} onChange={() => setSourceMode('general')} />{t('Create from a topic')}</label>
            </fieldset>
            {sourceMode === 'materials' && kept.length > 0 && (
              <div>
                <p className="text-xs text-muted-foreground">{t('Materials of this draft')}</p>
                <ul className="mt-1.5 flex flex-wrap gap-1.5">
                  {kept.map(([key, source]) => (
                    <li key={key} className="inline-flex max-w-full items-center gap-1 rounded-full border border-border bg-muted/40 py-0.5 pl-2.5 pr-1 text-[11px]">
                      <span className="truncate">{source.label}</span>
                      <button
                        type="button"
                        aria-label={t('Remove {{name}}', { name: source.label })}
                        onClick={() => setSelected(previous => new Set([...previous].filter(item => item !== key)))}
                        className="rounded-full p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {sourceMode === 'general' ? <p className="text-xs leading-5 text-muted-foreground">{t('This mode uses general model knowledge. It does not claim to have read your workspace materials.')}</p> : <SourcesStep
              library={library}
              loading={libraryLoading}
              selected={selected}
              onToggle={key =>
                setSelected(previous => toggleSourceSelection(previous, key, candidates))
              }
              childLists={childLists}
              onExpand={loadChildren}
              automaticDiscovery={false}
            />}
            {sourceError && (
              <p role="alert" className="text-sm text-destructive">
                {sourceError}
              </p>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3">
              <UnifiedModelControl
                value={llmSelection}
                onChange={setLLMSelection}
                surface="book"
                label={t("Book generation model")}
                disabled={loading || preparing}
              />
              <div className="flex flex-wrap items-center gap-4">
                <label className="text-xs text-[var(--muted-foreground)]">
                  {t('Language')}{' '}
                  <select
                    value={language}
                    onChange={e => {
                      setLanguage(e.target.value)
                    }}
                    className="ml-1 rounded-md border border-[var(--border)] bg-[var(--background)] px-1.5 py-0.5 text-xs text-[var(--foreground)]"
                  >
                    {BOOK_LANGUAGES.map(option => (
                      <option key={option.code} value={option.code}>
                        {option.code === 'auto' ? t('Auto') : option.label}
                      </option>
                    ))}
                  </select>
                </label>

                <div className="flex items-center gap-1.5 text-xs text-[var(--muted-foreground)]">
                  {t('Depth')}
                  <div
                    data-slide="fill"
                    className="inline-flex overflow-hidden rounded-md border border-[var(--border)] text-[11px] [--slide-bg:color-mix(in_srgb,var(--primary)_12%,transparent)] [--slide-radius:0px]"
                  >
                    {DEPTH_OPTIONS.map(option => (
                      <Tooltip key={option.value} label={t(option.hint)}>
                        <button
                          type="button"
                          onClick={() => setDepth(option.value)}
                          aria-pressed={depth === option.value}
                          className={`px-2 py-0.5 font-medium transition-colors ${
                            depth === option.value
                              ? 'bg-[var(--primary)]/12 text-[var(--foreground)]'
                              : 'text-[var(--muted-foreground)] hover:bg-[var(--muted)]/40 hover:text-[var(--foreground)]'
                          }`}
                        >
                          {t(option.label)}
                        </button>
                      </Tooltip>
                    ))}
                  </div>
                </div>
              </div>
              <button
                onClick={handleCreate}
                disabled={loading || preparing || !intent.trim()}
                className="inline-flex items-center gap-2 rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] hover:opacity-90 disabled:opacity-50"
              >
                {loading ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Sparkles className="h-4 w-4" />
                )}
                {t('Generate proposal')}
              </button>
            </div>
          </div>
        )}
      </div>

      {currentProposal && onConfirmProposal && (
        <div className="space-y-4 rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5 shadow-sm">
          <div>
            <h2 className="text-base font-semibold text-[var(--foreground)]">{t('Proposal')}</h2>
            <p className="text-xs text-[var(--muted-foreground)]">
              {t('Edit anything below, then confirm to generate the chapter spine.')}
            </p>
          </div>
          <ProposalForm
            proposal={currentProposal}
            proposedLevel={proposal?.target_level}
            onChange={setEditProposal}
            materials={materials}
            savedKbs={book?.knowledge_bases}
          />
          <div className="flex justify-end">
            <button
              onClick={() =>
                editProposal ? onConfirmProposal(editProposal) : onConfirmProposal(currentProposal)
              }
              // While a new proposal is being written this one is out of date.
              disabled={confirmLoading || loading || preparing}
              className="inline-flex items-center gap-2 rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] hover:opacity-90 disabled:opacity-50"
            >
              {confirmLoading && <Loader2 className="h-4 w-4 animate-spin" />}
              {t('Confirm proposal & build spine')}
            </button>
          </div>
        </div>
      )}
      </div>
    </PageContainer>
  )
}

// ─── helpers ───────────────────────────────────────────────────────────

function clip(text: string, n: number): string {
  if (!text) return ''
  const t = text.replace(/\s+/g, ' ').trim()
  return t.length <= n ? t : t.slice(0, n) + '…'
}

interface ProposalMaterial {
  key: string
  label: string
  state: 'read' | 'partly' | 'unread'
}

function ProposalForm({
  proposal,
  proposedLevel,
  onChange,
  materials,
  savedKbs,
}: {
  proposal: BookProposal
  /** The level as the model wrote it. What the learner types stays as typed. */
  proposedLevel?: string
  onChange: (p: BookProposal) => void
  materials: ProposalMaterial[]
  /** KBs already recorded on the book. Reopening a draft restores no local
   *  picker state, so without this the form claims the book has no sources. */
  savedKbs?: string[]
}) {
  const { t } = useTranslation()
  const shown: ProposalMaterial[] = materials.length > 0
    ? materials
    : (savedKbs ?? []).map(kb => ({ key: kb, label: kb, state: 'read' }))
  const update = (patch: Partial<BookProposal>) => onChange({ ...proposal, ...patch })
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="block sm:col-span-2">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Title')}
        </span>
        <input
          value={proposal.title}
          onChange={e => update({ title: e.target.value })}
          className="mt-1 w-full rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-sm text-[var(--foreground)]"
        />
      </label>
      <label className="block sm:col-span-2">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Description')}
        </span>
        <textarea
          value={proposal.description}
          onChange={e => update({ description: e.target.value })}
          rows={3}
          className="mt-1 w-full resize-none rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-sm text-[var(--foreground)]"
        />
      </label>
      <label className="block">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Scope')}
        </span>
        <input
          value={proposal.scope}
          onChange={e => update({ scope: e.target.value })}
          className="mt-1 w-full rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-sm text-[var(--foreground)]"
        />
      </label>
      <label className="block">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Target level')}
        </span>
        <input
          value={proposal.target_level === proposedLevel ? levelLabel(proposal.target_level, t) : proposal.target_level}
          onChange={e => update({ target_level: e.target.value })}
          className="mt-1 w-full rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-sm text-[var(--foreground)]"
        />
      </label>
      <label className="block">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Estimated chapters')}
        </span>
        <input
          type="number"
          min={2}
          max={12}
          value={proposal.estimated_chapters}
          onChange={e => update({ estimated_chapters: Number(e.target.value) || 0 })}
          className="mt-1 w-full rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-sm text-[var(--foreground)]"
        />
      </label>
      <div className="block sm:col-span-2">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Materials used')}
        </span>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {shown.length === 0 ? (
            <span className="text-xs italic text-[var(--muted-foreground)]">
              {t('No materials selected. The book will rely on general knowledge.')}
            </span>
          ) : (
            shown.map(item => (
              <span
                key={item.key}
                className="inline-flex max-w-full items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--muted)]/40 px-2.5 py-0.5 text-[11px] text-[var(--foreground)]"
              >
                <span className="truncate">{item.label}</span>
                {item.state !== 'read' && (
                  <span className="shrink-0 text-[var(--muted-foreground)]">
                    {item.state === 'unread' ? t('Could not be read') : t('Only partly read')}
                  </span>
                )}
              </span>
            ))
          )}
        </div>
      </div>
    </div>
  )
}
