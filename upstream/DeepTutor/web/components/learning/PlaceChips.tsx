'use client'

import { FileText, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { pageOf, placeLabel, type PlaceInMaterial } from '@/lib/reading-place'

//: More of them push down what they are about.
const SHOWN = 6
const CHIP =
  'inline-flex max-w-full items-center gap-1.5 rounded-full bg-[var(--muted)] px-2.5 py-1 text-[11px] text-[var(--muted-foreground)]'
const BUTTON =
  'transition hover:text-[var(--foreground)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]/40'

/** Places in the materials, each of which opens there. A material is named on its first one. */
export function PlaceChips<Place extends PlaceInMaterial>({
  places,
  onOpen,
  opening,
}: {
  /** The places of one material stand together. */
  places: readonly Place[]
  /** Nothing for a place that cannot be shown. */
  onOpen: (place: Place) => (() => void) | undefined
  /** The one that is about to open. */
  opening: Place | null
}) {
  const { t } = useTranslation()
  const [all, setAll] = useState(false)
  const shown = all ? places : places.slice(0, SHOWN)

  return (
    <ul className="flex flex-wrap gap-1.5">
      {shown.map((place, at) => {
        const where = placeLabel(t, place)
        const named = place.name && (!where || place.name !== shown[at - 1]?.name)
        const open = onOpen(place)
        const said = (
          <>
            {opening === place ? (
              <Loader2 aria-hidden="true" className="h-3 w-3 shrink-0 animate-spin" />
            ) : (
              named && <FileText aria-hidden="true" className="h-3 w-3 shrink-0" />
            )}
            {named && <span className="min-w-0 truncate">{place.name}</span>}
            {where && (
              <span
                className={`tabular-nums text-[var(--foreground)] ${pageOf(place) ? 'shrink-0' : 'min-w-0 truncate'}`}
              >
                {where}
              </span>
            )}
          </>
        )
        return (
          <li key={at} className="max-w-full">
            {open ? (
              <button
                type="button"
                onClick={open}
                disabled={Boolean(opening)}
                aria-label={t('Open {{name}}', {
                  name: [place.name, where].filter(Boolean).join(' · '),
                })}
                className={`${CHIP} ${BUTTON}`}
              >
                {said}
              </button>
            ) : (
              <span className={CHIP}>{said}</span>
            )}
          </li>
        )
      })}
      {places.length > shown.length && (
        <li>
          <button
            type="button"
            onClick={() => setAll(true)}
            aria-label={t('Show all')}
            className={`${CHIP} ${BUTTON} tabular-nums`}
          >
            +{places.length - shown.length}
          </button>
        </li>
      )}
    </ul>
  )
}
