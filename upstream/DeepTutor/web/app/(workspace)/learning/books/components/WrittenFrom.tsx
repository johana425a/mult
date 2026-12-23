'use client'

import { useTranslation } from 'react-i18next'

import { PlaceChips } from '@/components/learning/PlaceChips'
import { useOpenMaterial } from '@/components/learning/useOpenMaterial'
import type { Block, Page, SourceAnchor, SourcePlace } from '@/lib/book-types'
import { knowledgeBaseName } from '@/lib/knowledge-helpers'
import { placeOfBookSource } from '@/lib/material-places'
import { pageOf } from '@/lib/reading-place'

interface PlacesProps {
  bookId: string
  places: readonly SourcePlace[]
  /** The materials of a shared book are with whoever made it. */
  shared?: boolean
}

/** Pages of the materials behind a book. A file opens there, beside the book. */
export function PlacesOfBook({ bookId, places, shared = false }: PlacesProps) {
  const { open, opening, preview } = useOpenMaterial<SourcePlace>()
  return (
    <>
      <PlaceChips
        places={places}
        opening={opening}
        onOpen={place =>
          shared || !place.source_id
            ? undefined
            : () => void open(place, () => placeOfBookSource(bookId, place.source_id, pageOf(place)))
        }
      />
      {preview}
    </>
  )
}

/** The pages that a chapter or a block comes from. */
export function WrittenFrom(props: PlacesProps) {
  const { t } = useTranslation()
  return (
    <div className="flex items-baseline gap-2 text-xs">
      <span className="shrink-0 text-[var(--muted-foreground)]">{t('Written from')}</span>
      <PlacesOfBook {...props} />
    </div>
  )
}

/** Whether *block* was written although the materials of the book say nothing about it. */
function isGeneralKnowledge({ type, metadata }: Block): boolean {
  const { had_sources, used_rag, edited_by_user } = metadata
  // The questions of a quiz are about the page.
  return !!had_sources && used_rag === false && !edited_by_user && type !== 'quiz'
}

/** Whether the materials say nothing about a whole finished page. Its head says so, once. */
export function isGeneralPage({ status, blocks }: Page): boolean {
  return (
    (status === 'ready' || status === 'partial') &&
    blocks.some(isGeneralKnowledge) &&
    blocks.every(block => !block.source_anchors.length)
  )
}

/** Where a chapter comes from, as far as it can be said for all of it at once. */
export function ChapterOrigin({ page, ...from }: { page: Page } & PlacesProps) {
  const { t } = useTranslation()
  if (from.places.length) return <WrittenFrom {...from} />
  if (!isGeneralPage(page)) return null
  return <Remark>{t('Your materials say nothing about this chapter. It is general knowledge of the model.')}</Remark>
}

/** Where the text of a block comes from, or that the materials of the book say nothing about it. */
export function BlockOrigin({ block, ...book }: { block: Block } & Omit<PlacesProps, 'places'>) {
  const { t } = useTranslation()
  const places = placesOf(block.source_anchors, name => t('{{name}} (knowledge base)', { name }))
  if (places.length) return <WrittenFrom {...book} places={places} />
  if (!isGeneralKnowledge(block)) return null
  return <Remark>{t('Your materials say nothing about this. It is general knowledge of the model.')}</Remark>
}

function Remark({ children }: { children: string }) {
  return <p className="text-xs text-[var(--muted-foreground)]">{children}</p>
}

/** The pages of *anchors*, and each knowledge base once: it has no pages to open. */
function placesOf(anchors: readonly SourceAnchor[], library: (name: string) => string): SourcePlace[] {
  const places = anchors.flatMap(({ place }) => place ?? [])
  const names = new Set(anchors.flatMap(({ place, kb_name }) => (!place && kb_name) || []))
  const bases = [...names].map(name => ({
    source_id: '', material: name, name: library(knowledgeBaseName(name)), label: '', first: [], last: [],
  }))
  return [...places, ...bases]
}
