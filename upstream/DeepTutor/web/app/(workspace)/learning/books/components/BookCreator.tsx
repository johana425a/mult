'use client'

import { PageContainer, PageHeader } from '@/components/layout/FeaturePage'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ChevronUp, Database, Loader2, Pencil, Sparkles } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { bookErrorMessage } from '@/lib/book-errors'
import { LearnerFacingError } from '@/lib/learner-failure'
import { useAppShell } from '@/context/AppShellContext'
import { useCarriedState } from '@/hooks/useCarriedState'
import { useFormDraft } from '@/hooks/useFormDraft'
import { useMaterialPicker } from '@/hooks/useMaterialPicker'
import { SaveDestination, useCreationStart } from '@/components/learning/LibraryWorkspace'
import type { CreateBookPayload } from '@/lib/book-api'
import type { BookOrder } from '@/lib/book-orders'
import type { Book, BookDepth, BookProposal } from '@/lib/book-types'
import { chapterLengthText, readChapterLength } from '@/lib/chapter-length'
import { hydrateTopicSource } from '@/hooks/useTopicSourceLibrary'
import { ChosenMaterials } from '@/components/space/learning/ChosenMaterials'
import { SourcesStep } from '@/components/space/learning/TopicWizardSteps'
import Tooltip from '@/shared/ui/Tooltip'
import { UnifiedModelControl } from '@/components/common/UnifiedModelControl'
import type { LLMSelection } from '@/features/chat/model/protocol'
import { WorkspaceSourceStatus } from '@/components/workspaces/WorkspaceSourceStatus'
import { knowledgeBaseName } from '@/lib/knowledge-helpers'
import { activeWorkspaceId } from '@/lib/workspace-scope'
import { asSourceInput, draftSourceKey, levelLabel, type BookDraftInputs } from '@/lib/book-draft-inputs'
import { OrderedFiles } from './BookOrders'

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
  /** Ends with `left` when the learner has gone on to something else before the book was there. */
  onCreate: (payload: CreateBookPayload) => Promise<'made' | 'stopped' | 'left'> | Promise<void> | void
  /** What was asked for with this form and is not there yet. */
  order?: BookOrder | null
  onStopWaiting?: (orderId: string) => void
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
  order = null,
  onStopWaiting,
  book = null,
  inputs = null,
  proposal = null,
  onConfirmProposal,
  confirmLoading = false,
}: BookCreatorProps) {
  const { t, i18n } = useTranslation()
  const { language: appLanguage } = useAppShell()
  const start = useCreationStart('new-book')
  const [intent, setIntent, forgetIntent] = useFormDraft(
    'new-book',
    book ? (inputs?.user_intent ?? '') : undefined,
    start.about && t('A book that teaches what is in “{{title}}”', { title: start.about })
  )
  const [language, setLanguage] = useCarriedState<string>('new-book.language', () =>
    BOOK_LANGUAGES.some(option => option.code === inputs?.language) ? inputs!.language : 'auto'
  )
  const [depth, setDepth] = useCarriedState<BookDepth>('new-book.depth', () => book?.depth ?? 'standard')
  const [llmSelection, setLLMSelection] = useCarriedState<LLMSelection | null>('new-book.model', () => book?.llm_selection ?? null)
  const workspaceId = book?.content_workspace_id ?? activeWorkspaceId()
  // What the learner picked, if anything: until then the place decides.
  const [pickedMode, setSourceMode] = useCarriedState<'materials' | 'general' | null>('new-book.mode', () =>
    inputs?.source_mode ?? (start.materials.length ? 'materials' : null)
  )
  const sourceMode = pickedMode ?? (workspaceId ? 'materials' : 'general')
  // Materials the draft already has. The picker loads folders only when they
  // are opened, so a file chosen before is often not in its list.
  const [saved] = useState(
    () => new Map((inputs?.sources ?? []).map(source => [draftSourceKey(source), source] as const))
  )
  const { picker, selected, kept, picked, pending } = useMaterialPicker('new-book', {
    workspaceId, saved, brought: start.materials, limit: 32,
    // Materials were chosen: another place to save does not change that.
    onChosen: () => setSourceMode('materials'),
  })
  const [sourceError, setSourceError] = useState('')
  const [preparing, setPreparing] = useState(false)
  const reading = order?.state === 'reading' && order.progress.some(row => row.state !== 'ready')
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
      // The order has it now. Another form that is opened meanwhile starts empty.
      forgetIntent()
      const outcome = await onCreate({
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
      if (outcome === 'stopped') setIntent(intent)
    } catch (err) {
      setIntent(intent)
      setSourceError(bookErrorMessage(err, t, i18n?.language, 'create'))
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
      {!book && <SaveDestination disabled={preparing || pending} />}
      <WorkspaceSourceStatus workspaceId={book?.content_workspace_id} />

      <div className="rounded-2xl border border-[var(--border)] bg-[var(--card)] shadow-sm">
        <button
          type="button"
          onClick={() => setFormCollapsed(v => !v)}
          className="flex w-full items-center justify-between gap-3 rounded-t-2xl px-5 py-3 text-left hover:bg-[var(--muted)]/40"
        >
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="shrink-0 text-sm font-semibold text-[var(--foreground)]">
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
          <div className="px-5 pb-5">
          <fieldset disabled={preparing} className="min-w-0 space-y-4">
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
            {sourceMode === 'materials' && (
              <ChosenMaterials
                title={t('Materials of this draft')}
                items={kept.map(([key, source]) => ({ key, label: source.label, source }))}
                onRemove={picker.onToggle}
              />
            )}
            {sourceMode === 'general' ? <p className="text-xs leading-5 text-muted-foreground">{t('This mode uses general model knowledge. It does not claim to have read your workspace materials.')}</p> : <SourcesStep {...picker} automaticDiscovery={false} placeIsOpen={!book} />}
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
                disabled={preparing}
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
                disabled={!intent.trim() || (pending && sourceMode === 'materials')}
                className="inline-flex items-center gap-2 rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] hover:opacity-90 disabled:opacity-50"
              >
                {preparing ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Sparkles className="h-4 w-4" />
                )}
                {t('Generate proposal')}
              </button>
            </div>
          </fieldset>
          {reading && order && (
            <div role="status" data-anim="fold" className="mt-4 space-y-2 rounded-xl border border-border bg-muted/40 p-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-sm font-medium">{t('Reading the materials to their end…')}</p>
                <button
                  type="button"
                  onClick={() => onStopWaiting?.(order.id)}
                  className="rounded-lg border border-border bg-background px-2.5 py-1 text-xs font-medium hover:bg-muted"
                >
                  {t('Stop waiting')}
                </button>
              </div>
              <p className="text-xs leading-5 text-muted-foreground">
                {t('A book is planned from everything in its materials, so they are read first. You can do something else meanwhile and will be told when the proposal is ready.')}
              </p>
              <OrderedFiles order={order} />
            </div>
          )}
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
              disabled={confirmLoading || preparing}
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
  /** What is being typed, while "600–8" is not yet a length. */
  const [length, setLength] = useState<string | null>(null)
  const shown: ProposalMaterial[] = materials.length > 0
    ? materials
    : (savedKbs ?? []).map(kb => ({ key: kb, label: knowledgeBaseName(kb), state: 'read' }))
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
      <label className="block sm:col-span-2">
        <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
          {t('Scope')}
        </span>
        <textarea
          value={proposal.scope}
          onChange={e => update({ scope: e.target.value })}
          rows={2}
          className="mt-1 w-full resize-none rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-sm text-[var(--foreground)]"
        />
      </label>
      <div className="grid grid-cols-1 gap-3 sm:col-span-2 sm:grid-cols-3">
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
            min={1}
            max={60}
            value={proposal.estimated_chapters}
            onChange={e => update({ estimated_chapters: Number(e.target.value) || 0 })}
            className="mt-1 w-full rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-sm text-[var(--foreground)]"
          />
        </label>
        <label className="block">
          <span className="text-xs uppercase tracking-wider text-[var(--muted-foreground)]">
            {t('Words per chapter')}
          </span>
          <input
            value={length ?? chapterLengthText(proposal.chapter_length)}
            onChange={e => {
              setLength(e.target.value)
              update({ chapter_length: readChapterLength(e.target.value) })
            }}
            onBlur={() => setLength(null)}
            placeholder={t('Set by the depth')}
            className="mt-1 w-full rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-sm text-[var(--foreground)]"
          />
        </label>
      </div>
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
