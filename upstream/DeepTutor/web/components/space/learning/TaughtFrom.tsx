'use client'

import { useTranslation } from 'react-i18next'

import { PlaceChips } from '@/components/learning/PlaceChips'
import { useOpenMaterial } from '@/components/learning/useOpenMaterial'
import type { ObjectivePlace } from '@/lib/learning-api'
import { placeOfMaterial } from '@/lib/material-places'
import { pageOf } from '@/lib/reading-place'

/** The pages that a knowledge point is taught from. */
export function TaughtFrom({ pathId, places }: { pathId: string; places: ObjectivePlace[] }) {
  const { t } = useTranslation()
  const { open, opening, preview } = useOpenMaterial<ObjectivePlace>()

  return (
    <div className="space-y-1 text-xs">
      <div className="text-[var(--muted-foreground)]">{t('Taught from')}</div>
      <PlaceChips
        places={places}
        opening={opening}
        onOpen={place => () =>
          void open(place, () => placeOfMaterial(pathId, place.source, pageOf(place)))
        }
      />
      {preview}
    </div>
  )
}
