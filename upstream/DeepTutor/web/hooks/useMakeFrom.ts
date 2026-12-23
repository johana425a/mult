'use client'

import { useCallback } from 'react'
import { useRouter } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import { BookPlus, GraduationCap } from 'lucide-react'
import type { WorkspaceMenuItem } from '@/components/reading/workspace-menu-context'
import { BOOKS_HOME, creationRoute, MASTERY_HOME } from '@/lib/learning-routes'
import type { ReadingLibraryMaterial } from '@/lib/reading-workspace-api'
import { activeWorkspaceId } from '@/lib/workspace-scope'

/** The most that a form takes. A longer list would not fit into an address either. */
const MAX_DOCUMENTS = 32

/**
 * Menu entries that make something new from documents of the reading library.
 * Each opens the form of that thing with the documents chosen: the learner says
 * what it is for, and sees what it will be made from.
 */
export function useMakeFrom() {
  const { t } = useTranslation()
  const router = useRouter()
  return useCallback(
    (
      documents: readonly Pick<ReadingLibraryMaterial, 'material_id' | 'status'>[],
      about: string,
      { workspaceId = activeWorkspaceId(), course = '' } = {}
    ): WorkspaceMenuItem[] => {
      const materials = documents
        .filter(row => row.status === 'ready')
        .map(row => row.material_id)
        .slice(0, MAX_DOCUMENTS)
      if (!materials.length) return []
      const open = (home: string) => () =>
        router.push(creationRoute(home, { materials, about, course }, workspaceId))
      return [
        { key: 'goal', icon: GraduationCap, label: t('New learning goal from this'), onSelect: open(MASTERY_HOME) },
        { key: 'book', icon: BookPlus, label: t('Write a book from this'), onSelect: open(BOOKS_HOME) },
      ]
    },
    [router, t]
  )
}
