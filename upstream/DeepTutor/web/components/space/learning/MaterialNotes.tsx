'use client'

import { AlertCircle, Clock, Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { materialNote, type MaterialProgress } from '@/lib/materials'

const ICONS = { busy: Loader2, quiet: Clock, problem: AlertCircle }

export interface MaterialNote {
  key: string
  /** The name of the file. */
  label: string
  text: string
  tone: keyof typeof ICONS
}

/** One line for each file that there is something to say about. */
export function NoteLines({ notes }: { notes: readonly MaterialNote[] }) {
  if (!notes.length) return null
  return (
    <ul className="space-y-1 text-xs leading-5 text-muted-foreground">
      {notes.map(note => {
        const Icon = ICONS[note.tone]
        return (
          <li key={note.key} className="flex items-start gap-1.5">
            <Icon
              aria-hidden="true"
              className={`mt-1 h-3 w-3 shrink-0 ${note.tone === 'busy' ? 'animate-spin' : ''} ${note.tone === 'problem' ? 'text-destructive' : ''}`}
            />
            <span className="min-w-0 break-words tabular-nums">{`${note.label} · ${note.text}`}</span>
          </li>
        )
      })}
    </ul>
  )
}

/** How long a file takes, how far it is, or why it cannot be read. */
export function MaterialNotes({
  items,
  progress,
}: {
  items: readonly { key: string; label: string }[]
  progress: ReadonlyMap<string, MaterialProgress>
}) {
  const { t } = useTranslation()
  return (
    <NoteLines
      notes={items.flatMap(({ key, label }) => {
        const row = progress.get(key)
        const note = row && materialNote(row, t)
        return note ? [{ key, label, ...note }] : []
      })}
    />
  )
}
