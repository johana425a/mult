'use client'

import { X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useMaterialProgress } from '@/hooks/useMaterialProgress'
import type { TopicSourceInput } from '@/lib/learning-api'
import { MaterialNotes } from './MaterialNotes'

/**
 * What has been chosen, whichever list or folder it came from; each can be
 * taken out again. A file is looked at right away: the learner is told what a
 * scanned book will cost, or that it has a password, before anything is made
 * from it.
 */
export function ChosenMaterials({
  title,
  items,
  onRemove,
}: {
  title: string
  /** With the source of a file, its state is shown too. */
  items: { key: string; label: string; source?: TopicSourceInput | null }[]
  onRemove: (key: string) => void
}) {
  const { t } = useTranslation()
  const progress = useMaterialProgress(
    items.flatMap(({ key, source }) => (source ? [{ key, source }] : [])),
    false
  )
  if (!items.length) return null
  return (
    <div className="space-y-1.5">
      <p className="text-xs text-muted-foreground">{title}</p>
      <ul aria-label={title} className="flex max-h-24 flex-wrap gap-1.5 overflow-y-auto">
        {items.map(item => (
          <li
            key={item.key}
            className="inline-flex max-w-full items-center gap-1 rounded-full border border-border bg-muted/40 py-0.5 pl-2.5 pr-1 text-[11px]"
          >
            <span className="truncate">{item.label}</span>
            <button
              type="button"
              aria-label={t('Remove {{name}}', { name: item.label })}
              onClick={() => onRemove(item.key)}
              className="rounded-full p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <X className="h-3 w-3" />
            </button>
          </li>
        ))}
      </ul>
      <MaterialNotes items={items} progress={progress} />
    </div>
  )
}
