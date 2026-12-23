'use client'

import { FileText, Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { ObjectivePlace } from '@/lib/learning-api'
import { unitPlaces } from '@/lib/reading-place'
import { useOpenMaterial } from './useOpenMaterial'

const PAGED = ['page', 'slide']

/** The pages that a knowledge point is taught from. Each opens in its material. */
export function TaughtFrom({ pathId, places }: { pathId: string; places: ObjectivePlace[] }) {
  const { t } = useTranslation()
  const { open, opening, preview } = useOpenMaterial(pathId)

  const said = ({ first, last, label }: ObjectivePlace) => {
    const [from, to] = [Number(first[1]), Number(last[1])]
    if (!PAGED.includes(first[0]) || first[0] !== last[0] || !(from <= to)) return label
    const numbers = Array.from({ length: to - from + 1 }, (_, at) => from + at)
    return unitPlaces(t, first[0], numbers)
  }

  return (
    <div className="text-xs">
      <div className="text-[var(--muted-foreground)]">{t('Taught from')}</div>
      <ul className="mt-1 flex flex-wrap gap-1.5">
        {places.map((place, at) => {
          const where = said(place)
          const name = [place.name, where].filter(Boolean).join(' · ')
          const busy = opening === place.source.id
          return (
            <li key={at} className="max-w-full">
              <button
                type="button"
                disabled={Boolean(opening)}
                onClick={() =>
                  void open(place.source, PAGED.includes(place.first[0]) ? Number(place.first[1]) : undefined)
                }
                aria-label={t('Open {{name}}', { name })}
                className="inline-flex max-w-full items-center gap-1.5 rounded-full bg-[var(--muted)] px-2.5 py-1 text-[11px] text-[var(--muted-foreground)] transition hover:text-[var(--foreground)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]/40"
              >
                {busy ? (
                  <Loader2 aria-hidden="true" className="h-3 w-3 shrink-0 animate-spin" />
                ) : (
                  <FileText aria-hidden="true" className="h-3 w-3 shrink-0" />
                )}
                <span className="min-w-0 truncate">{place.name}</span>
                {where && <span className="shrink-0 tabular-nums text-[var(--foreground)]">{where}</span>}
              </button>
            </li>
          )
        })}
      </ul>
      {preview}
    </div>
  )
}
