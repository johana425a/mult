'use client'

import dynamic from 'next/dynamic'
import { useRouter } from 'next/navigation'
import { useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

import { placeOfMaterial, type MaterialPlace } from '@/lib/goal-materials'
import { calmActionError } from '@/lib/learner-copy'
import type { TopicSource } from '@/lib/learning-api'
import { notify } from '@/lib/notifications'
import { navigateTask } from '@/lib/workspace-scope'

// Only who opens a file needs its viewer.
const FilePreviewDrawer = dynamic(() => import('@/components/chat/preview/FilePreviewDrawer'), {
  ssr: false,
})

type OpenedFile = Extract<MaterialPlace, { file: unknown }>['file']

/** Opens a material of a goal: its page in the app, or its file beside the page the learner is on. */
export function useOpenMaterial(pathId: string): {
  open: (source: Omit<TopicSource, 'excerpt'>, page?: number) => Promise<void>
  /** The id of the material that is about to open. */
  opening: string
  /** The opened file; render it anywhere in the component. */
  preview: ReactNode
} {
  const router = useRouter()
  const [opening, setOpening] = useState('')
  const [file, setFile] = useState<OpenedFile | null>(null)

  const open = async (source: Omit<TopicSource, 'excerpt'>, page?: number) => {
    setOpening(source.id)
    try {
      const place = await placeOfMaterial(pathId, source, page)
      if ('route' in place) navigateTask(place.route, router.push)
      else setFile(place.file)
    } catch (error) {
      notify(calmActionError(error, 'open'), { tone: 'error' })
    } finally {
      setOpening('')
    }
  }

  // Beside the page, also when a card that moves or folds holds the component.
  const preview =
    file &&
    createPortal(<FilePreviewDrawer open source={file} onClose={() => setFile(null)} />, document.body)
  return { open, opening, preview }
}
