'use client'

import dynamic from 'next/dynamic'
import { useRouter } from 'next/navigation'
import { useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

import { tellFailure } from '@/lib/done-or-told'
import type { MaterialPlace } from '@/lib/material-places'
import { navigateTask } from '@/lib/workspace-scope'

// Only who opens a file needs its viewer.
const FilePreviewDrawer = dynamic(() => import('@/components/chat/preview/FilePreviewDrawer'), {
  ssr: false,
})

type OpenedFile = Extract<MaterialPlace, { file: unknown }>['file']

/** Opens a material: its page in the app, or its file beside the page the learner is on. */
export function useOpenMaterial<What>(): {
  /** *find* asks where *what* can be seen. */
  open: (what: What, find: () => Promise<MaterialPlace>) => Promise<void>
  /** What is about to open. */
  opening: What | null
  /** The opened file; render it anywhere in the component. */
  preview: ReactNode
} {
  const router = useRouter()
  const [opening, setOpening] = useState<What | null>(null)
  const [file, setFile] = useState<OpenedFile | null>(null)

  const open = async (what: What, find: () => Promise<MaterialPlace>) => {
    setOpening(() => what)
    try {
      const place = await find()
      if ('route' in place) navigateTask(place.route, router.push)
      else setFile(place.file)
    } catch (error) {
      tellFailure(error, 'open')
    } finally {
      setOpening(null)
    }
  }

  // Beside the page, also when a card that moves or folds holds the component.
  const preview =
    file &&
    createPortal(<FilePreviewDrawer open source={file} onClose={() => setFile(null)} />, document.body)
  return { open, opening, preview }
}
