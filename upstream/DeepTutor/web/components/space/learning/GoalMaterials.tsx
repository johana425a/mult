'use client'

import dynamic from 'next/dynamic'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  BookOpen,
  Database,
  FilePlus2,
  FileText,
  ListChecks,
  Loader2,
  MessagesSquare,
  Notebook,
  PenLine,
  Users,
  X,
  type LucideIcon,
} from 'lucide-react'

import { placeOfMaterial, type MaterialPlace } from '@/lib/goal-materials'
import { calmActionError } from '@/lib/learner-copy'
import type { MasteryTopic, TopicSource, TopicSourceKind } from '@/lib/learning-api'
import { MASTERY_OPENING_SCOPE, masterySessionRoute } from '@/lib/mastery-mode'
import type { MaterialProgress } from '@/lib/materials'
import { notify } from '@/lib/notifications'
import { setPendingPrompt } from '@/lib/pending-prompt'
import { navigateTask } from '@/lib/workspace-scope'
import { GoalMaterialsDialog } from './GoalMaterialsDialog'
import { MaterialNotes } from './MaterialNotes'

// Only who opens a file needs its viewer.
const FilePreviewDrawer = dynamic(() => import('@/components/chat/preview/FilePreviewDrawer'), {
  ssr: false,
})

const ICONS: Partial<Record<TopicSourceKind, LucideIcon>> = {
  knowledge_base: Database,
  notebook: Notebook,
  book: BookOpen,
  question_bank: ListChecks,
  chat: MessagesSquare,
  cowriter: PenLine,
  partner_group: Users,
}

//: More than this many push the goal itself down the page.
const SHOWN = 6
const CHIP =
  'inline-flex max-w-full items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] text-[var(--muted-foreground)] transition hover:text-[var(--foreground)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]/40'

/** What a goal is learned from: each can be opened, and the list can change after the goal was made. */
export function GoalMaterials({
  topic,
  progress,
  onChanged,
}: {
  topic: MasteryTopic
  /** How far the files among them have been read, by the id of the material. */
  progress: ReadonlyMap<string, MaterialProgress>
  onChanged: (topic: MasteryTopic) => void
}) {
  const { t } = useTranslation()
  const router = useRouter()
  const [all, setAll] = useState(false)
  const [choosing, setChoosing] = useState(false)
  const [opening, setOpening] = useState('')
  const [file, setFile] = useState<Extract<MaterialPlace, { file: unknown }>['file'] | null>(null)
  const [added, setAdded] = useState<string[]>([])
  const triggerRef = useRef<HTMLButtonElement>(null)

  const materials = topic.sources.filter(source => source.kind !== 'goal')
  const hidden = all ? 0 : Math.max(0, materials.length - SHOWN)
  const names =
    added.slice(0, 3).join(t('source list separator')) + (added.length > 3 ? '…' : '')

  const open = async (source: TopicSource) => {
    setOpening(source.id)
    try {
      const place = await placeOfMaterial(topic.path_id, source)
      if ('route' in place) navigateTask(place.route, router.push)
      else setFile(place.file)
    } catch (error) {
      notify(calmActionError(error, 'open'), { tone: 'error' })
    } finally {
      setOpening('')
    }
  }

  return (
    <div className="mt-4 space-y-2">
      <ul
        aria-label={t('Materials of this goal')}
        className="flex max-h-32 flex-wrap items-center gap-2 overflow-y-auto"
      >
        {materials.slice(0, materials.length - hidden).map(source => {
          const Icon = opening === source.id ? Loader2 : (ICONS[source.kind] ?? FileText)
          return (
            <li key={source.id} className="max-w-72">
              <button
                type="button"
                onClick={() => void open(source)}
                disabled={Boolean(opening)}
                aria-label={t('Open {{name}}', { name: source.label })}
                className={`${CHIP} bg-[var(--muted)]`}
              >
                <Icon
                  aria-hidden="true"
                  className={`h-3 w-3 shrink-0 ${opening === source.id ? 'animate-spin' : ''}`}
                />
                <span className="truncate">{source.label}</span>
              </button>
            </li>
          )
        })}
        {hidden > 0 && (
          <li>
            <button
              type="button"
              onClick={() => setAll(true)}
              aria-label={t('Show all')}
              className={`${CHIP} bg-[var(--muted)] tabular-nums`}
            >
              +{hidden}
            </button>
          </li>
        )}
        <li>
          <button
            ref={triggerRef}
            type="button"
            onClick={() => setChoosing(true)}
            className={`${CHIP} border border-dashed border-[var(--border)]`}
          >
            <FilePlus2 aria-hidden="true" className="h-3 w-3 shrink-0" />
            {materials.length ? t('Change materials') : t('Add material')}
          </button>
        </li>
      </ul>
      <div className="max-h-24 overflow-y-auto">
        <MaterialNotes
          items={materials.map(({ id, label }) => ({ key: id, label }))}
          progress={progress}
        />
      </div>
      {names && topic.map.counts.total > 0 && (
        <div
          data-anim="fold"
          className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-[var(--border)] bg-[var(--card)] px-3.5 py-2.5 text-xs leading-5"
        >
          <p role="status" className="min-w-0 flex-1 break-words text-[var(--muted-foreground)]">
            {t('The tutor can use {{names}} from now on. The outline is still the old one.', { names })}
          </p>
          <Link
            href={masterySessionRoute(topic.path_id, 'outline')}
            onClick={() =>
              setPendingPrompt(
                t('I added {{names}} to the materials of this goal. Look at them and suggest what to add to the outline.', { names }),
                MASTERY_OPENING_SCOPE
              )
            }
            className="font-medium text-[var(--primary)] hover:underline"
          >
            {t('Add to the outline with the tutor')}
          </Link>
          <button
            type="button"
            aria-label={t('Dismiss')}
            onClick={() => setAdded([])}
            className="rounded p-1 text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}
      {choosing && (
        <GoalMaterialsDialog
          topic={topic}
          returnFocusRef={triggerRef}
          onClose={() => setChoosing(false)}
          onSaved={(next, labels) => {
            setChoosing(false)
            setAdded(labels)
            onChanged(next)
          }}
        />
      )}
      {file && <FilePreviewDrawer open source={file} onClose={() => setFile(null)} />}
    </div>
  )
}
