'use client'

import { X } from 'lucide-react'
import { useTranslation } from 'react-i18next'

/** What has been chosen, whichever list or folder it came from; each can be taken out again. */
export function ChosenMaterials({
  title,
  items,
  onRemove,
}: {
  title: string
  items: { key: string; label: string }[]
  onRemove: (key: string) => void
}) {
  const { t } = useTranslation()
  if (!items.length) return null
  return (
    <div>
      <p className="text-xs text-muted-foreground">{title}</p>
      <ul aria-label={title} className="mt-1.5 flex max-h-24 flex-wrap gap-1.5 overflow-y-auto">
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
    </div>
  )
}
