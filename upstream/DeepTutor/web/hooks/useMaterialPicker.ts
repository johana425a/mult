'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TopicSourceInput } from '@/lib/learning-api'
import { calmActionError } from '@/lib/learner-copy'
import { uploadMaterial } from '@/lib/reading-api'
import { activeWorkspaceId } from '@/lib/workspace-scope'
import { useSourceSelection } from './useSourceSelection'
import {
  readingCandidate,
  readingKey,
  useTopicSourceLibrary,
  type SourceCandidate,
} from './useTopicSourceLibrary'

/** Formats with text to learn from. A recording has to be written down first, in Immersive Reading. */
export const MATERIAL_FILES =
  '.pdf,.epub,.pptx,.ppt,.docx,.doc,.xlsx,.xls,.csv,.txt,.md,.html,.htm,.png,.jpg,.jpeg,.webp'

/** A file on its way into the reading library, or the reason why it did not get there. */
export interface MaterialUpload {
  key: string
  name: string
  problem?: string
}

/**
 * Choosing the materials of a goal or a book: what there is, what is chosen, and
 * files of this computer, which go into the reading library of the workspace
 * that the form saves to.
 */
export function useMaterialPicker(
  form: string,
  {
    limit,
    workspaceId = activeWorkspaceId(),
    saved,
    brought = [],
    onChosen,
  }: {
    limit: number
    workspaceId?: string
    saved?: ReadonlyMap<string, TopicSourceInput>
    /** Documents of the reading library that the learner came with. */
    brought?: readonly string[]
    onChosen?: () => void
  }
) {
  const { t } = useTranslation()
  const { library, loading, candidates, childLists, loadChildren, refresh } =
    useTopicSourceLibrary(t, workspaceId)
  const { selected, toggle, choose, kept, picked, leftOut, full } = useSourceSelection(form, {
    candidates,
    workspaceId,
    limit,
    saved,
    brought: brought.map(id => readingKey(workspaceId, id)),
  })
  const { uploads, upload } = useUploads((item: SourceCandidate) => {
    onChosen?.()
    choose(item)
    refresh()
  })
  return {
    selected,
    kept,
    picked,
    toggle,
    /** What is made now would be made without some of the documents. */
    pending: uploads.some(row => !row.problem) || (loading && brought.length > 0),
    /** For `SourcesStep`. */
    picker: {
      library,
      loading,
      selected,
      chosen: picked,
      leftOut,
      full,
      onToggle: (key: string) => {
        onChosen?.()
        toggle(key)
      },
      childLists,
      onExpand: loadChildren,
      uploads,
      onUpload: upload,
    },
  }
}

function useUploads(onAdded: (item: SourceCandidate) => void) {
  const { t } = useTranslation()
  const [uploads, setUploads] = useState<MaterialUpload[]>([])
  const count = useRef(0)
  const added = useRef(onAdded)
  useEffect(() => {
    added.current = onAdded
  })
  const upload = useCallback(
    async (files: File[]) => {
      const rows = files.map(file => ({ file, key: `upload:${++count.current}`, name: file.name }))
      // What was said about earlier files has been read by now.
      setUploads(previous => [...previous.filter(row => !row.problem), ...rows])
      // One after the other: a textbook keeps the local service busy for a while.
      for (const { file, key } of rows) {
        let problem = ''
        if (/^(audio|video)\//.test(file.type))
          problem = t('Add audio and video in Immersive Reading. They can be chosen here once their text is ready.')
        else
          try {
            added.current(readingCandidate(await uploadMaterial(file), activeWorkspaceId(), t))
          } catch (error) {
            problem = calmActionError(error, 'import')
          }
        setUploads(previous =>
          previous.flatMap(row => (row.key !== key ? [row] : problem ? [{ ...row, problem }] : []))
        )
      }
    },
    [t]
  )
  return { uploads, upload }
}
