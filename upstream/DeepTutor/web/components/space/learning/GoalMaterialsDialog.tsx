'use client'

import { useState, type RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { Check, Loader2, X } from 'lucide-react'

import { WorkspaceSourceStatus } from '@/components/workspaces/WorkspaceSourceStatus'
import { useModalDialog } from '@/hooks/useModalDialog'
import { useMaterialPicker } from '@/hooks/useMaterialPicker'
import { hydrateTopicSource } from '@/hooks/useTopicSourceLibrary'
import { draftSourceKey } from '@/lib/book-draft-inputs'
import { calmActionError } from '@/lib/learner-copy'
import { changeTopicSources, MAX_GOAL_MATERIALS, type MasteryTopic } from '@/lib/learning-api'
import { ChosenMaterials } from './ChosenMaterials'
import { SourcesStep } from './TopicWizardSteps'

/** The materials of a goal that exists already: take some out, choose others. */
export function GoalMaterialsDialog({
  topic,
  onClose,
  onSaved,
  returnFocusRef,
}: {
  topic: MasteryTopic
  onClose: () => void
  /** With the names of what is new. */
  onSaved: (topic: MasteryTopic, added: string[]) => void
  returnFocusRef: RefObject<HTMLElement | null>
}) {
  const { t } = useTranslation()
  // As they were when the window opened; the tutor's turns reload the goal behind it.
  const [saved] = useState(
    () =>
      new Map(
        topic.sources
          .filter(source => source.kind !== 'goal')
          .map(source => [draftSourceKey(source), source])
      )
  )
  const { picker, selected, toggle, kept, picked, pending } = useMaterialPicker(
    `goal-materials.${topic.path_id}`,
    { limit: MAX_GOAL_MATERIALS, saved }
  )
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const dialogRef = useModalDialog(onClose, busy, returnFocusRef)
  const remove = [...saved].filter(([key]) => !selected.has(key)).map(([, source]) => source.id)
  const changed = picked.length > 0 || remove.length > 0

  const save = async () => {
    setBusy(true)
    setError('')
    try {
      const add = await Promise.all(picked.map(hydrateTopicSource))
      const next = await changeTopicSources(topic.path_id, { add, remove })
      onSaved(next, add.map(source => source.label))
    } catch (reason) {
      setError(calmActionError(reason, 'save'))
      setBusy(false)
    }
  }

  return (
    <div
      data-anim="overlay"
      className="fixed inset-0 z-50 flex items-end justify-center bg-[var(--overlay)] p-0 backdrop-blur-[2px] sm:items-center sm:p-6"
      onMouseDown={event => {
        if (event.target === event.currentTarget && !busy) onClose()
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="goal-materials-title"
        tabIndex={-1}
        className="flex max-h-[94dvh] w-full max-w-3xl flex-col overflow-hidden rounded-t-[26px] border border-[var(--border)] bg-[var(--card)] shadow-2xl outline-none sm:max-h-[88dvh] sm:rounded-xl"
      >
        <header className="flex items-start justify-between border-b border-[var(--border)] px-5 py-4 sm:px-7">
          <div className="min-w-0">
            <h2 id="goal-materials-title" className="text-xl font-semibold tracking-tight">
              {t('Materials of this goal')}
            </h2>
            <p className="mt-1 text-xs leading-5 text-[var(--muted-foreground)]">
              {t('The outline and everything you have learned stay as they are.')}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label={t('Close')}
            className="rounded-lg p-2 text-[var(--muted-foreground)] hover:bg-[var(--accent)] disabled:opacity-40"
          >
            <X className="h-4 w-4" />
          </button>
        </header>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-5 sm:px-7">
          <WorkspaceSourceStatus />
          <ChosenMaterials
            title={t('In use now')}
            items={kept.map(([key, source]) => ({ key, label: source.label, source }))}
            onRemove={toggle}
          />
          <SourcesStep {...picker} placeIsOpen={false} />
          {error && (
            <p role="alert" className="text-xs leading-5 text-red-600">
              {error}
            </p>
          )}
        </div>
        <footer className="flex justify-end gap-2 border-t border-[var(--border)] px-5 py-4 sm:px-7">
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            className="h-10 rounded-xl px-4 text-sm text-[var(--muted-foreground)] hover:bg-[var(--accent)]"
          >
            {t('Cancel')}
          </button>
          <button
            type="button"
            onClick={() => void save()}
            disabled={busy || pending || !changed}
            className="inline-flex h-10 items-center gap-2 rounded-xl bg-[var(--primary)] px-4 text-sm font-medium text-[var(--primary-foreground)] disabled:opacity-50"
          >
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
            {t('Save')}
          </button>
        </footer>
      </div>
    </div>
  )
}
