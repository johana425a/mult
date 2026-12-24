'use client'

import { useEffect, useState, type ReactNode } from 'react'
import Link from 'next/link'
import { useTranslation } from 'react-i18next'
import { BookOpenCheck, Loader2, PlugZap, Repeat2, Route, TriangleAlert } from 'lucide-react'
import InlineMarkdown from '@/components/common/InlineMarkdown'
import { LEARNING_HUB } from '@/lib/learning-routes'
import { startMasteryReview, startMasteryStudy } from '@/lib/mastery-review-start'
import { formatRelativeTime } from '@/lib/relative-time'
import { interfaceLocale } from '@/lib/datetime'
import { needsModel } from '@/lib/model-connection'
import { useModelConnection } from '@/hooks/useModelConnection'
import type { PracticeRef } from '@/lib/practice-api'
import {
  getToday,
  type TodayLearnNext,
  type TodayMistake,
  type TodayPlan,
  type TodayReview,
} from '@/lib/today-api'
import {
  LearningEmptyState,
  LearningErrorState,
  LearningShell,
  LearningSkeleton,
} from './LearningShell'
import { PracticeSession } from './practice/PracticeSession'

/** Until a model is connected no lesson, question or answer can start, so this comes before everything else. */
function ConnectModelFirst({ newcomer }: { newcomer: boolean }) {
  const { t } = useTranslation()
  return (
    <section aria-labelledby="today-connect" className="mb-6 flex flex-wrap items-center gap-4 rounded-2xl border border-border bg-card p-5">
      <PlugZap size={22} className="shrink-0 text-primary" aria-hidden="true" />
      <div className="min-w-[14rem] flex-1">
        <h2 id="today-connect" className="text-[15px] font-semibold">{t('Connect a model first')}</h2>
        <p className="mt-1 text-[13px] leading-relaxed text-[var(--muted-foreground)]">
          {t('DeepSteam teaches, asks and answers with a model you choose. Connect it once, and chats, lessons and classrooms can all use it.')}
        </p>
      </div>
      <Link href="/connect" className="inline-flex h-9 items-center rounded-lg bg-primary px-4 text-sm text-primary-foreground">
        {t('Connect model')}
      </Link>
      {newcomer && (
        <Link href={LEARNING_HUB} className="text-[13px] text-[var(--muted-foreground)] underline underline-offset-4 hover:text-[var(--foreground)]">
          {t('Look around first')}
        </Link>
      )}
    </section>
  )
}

/**
 * The home screen: what to do today (ADR 0020).
 *
 * Every list comes from one read of `/api/dashboard/today`; this component
 * only lays it out and starts the activity a row names. Reviews come first
 * because forgetting is the one thing that gets worse by waiting.
 */
export function TodayHome() {
  const { t, i18n } = useTranslation()
  const [plan, setPlan] = useState<TodayPlan | null>(null)
  const [failed, setFailed] = useState(false)
  const [session, setSession] = useState<PracticeRef[] | null>(null)
  const [starting, setStarting] = useState('')
  const unconnected = needsModel(useModelConnection())

  const [reload, setReload] = useState(0)
  const refresh = () => setReload(value => value + 1)

  useEffect(() => {
    let alive = true
    let request = 0
    const load = async () => {
      if (document.visibilityState === 'hidden') return
      const current = ++request
      try {
        const next = await getToday({ signal: AbortSignal.timeout(20000) })
        if (!alive || current !== request) return
        setPlan(next)
        setFailed(false)
      } catch {
        // Keep the last plan on screen; say only that it could not refresh.
        if (alive && current === request) setFailed(true)
      }
    }
    void load()
    const timer = window.setInterval(() => void load(), 60_000)
    window.addEventListener('focus', load)
    document.addEventListener('visibilitychange', load)
    return () => {
      alive = false
      window.clearInterval(timer)
      window.removeEventListener('focus', load)
      document.removeEventListener('visibilitychange', load)
    }
  }, [reload])

  const practise = (ids: number[], workspaceId: string, workspaceName: string) =>
    setSession(
      ids.map(id => ({ id, content_workspace_id: workspaceId, content_workspace_name: workspaceName }))
    )

  // One start at a time: these navigate away, a second press would race them.
  const begin = (key: string, action: () => Promise<void>) => {
    if (starting) return
    setStarting(key)
    void action().catch(() => setStarting(''))
  }

  const today = new Date().toLocaleDateString(interfaceLocale(), {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
  })

  if (session) {
    return (
      <LearningShell back={false} title={t('Today')} subtitle={today}>
        <PracticeSession
          questions={session}
          backLabel={t('Back to Today')}
          onClose={() => {
            setSession(null)
            refresh()
          }}
        />
      </LearningShell>
    )
  }

  const reviews = plan?.reviews ?? []
  const learnNext = plan?.learn_next ?? []
  const mistakes = plan?.recent_mistakes ?? []
  const nothing = plan !== null && !reviews.length && !learnNext.length && !mistakes.length

  return (
    <LearningShell
      back={false}
      title={t('Today')}
      subtitle={
        plan && !nothing
          ? `${today} · ${t('{{reviews}} to review, {{learn}} to learn next', {
              reviews: reviews.length,
              learn: learnNext.length,
            })}`
          : today
      }
    >
      {failed && (
        <LearningErrorState
          message={t('Today could not be refreshed. What you see may be a few minutes old.')}
          onRetry={refresh}
        />
      )}
      {plan && plan.unavailable_workspaces.length > 0 && (
        <p role="status" className="mb-4 text-xs text-[var(--muted-foreground)]">
          {t('Some workspaces could not be loaded. Available content is shown.')}
        </p>
      )}
      {unconnected && <ConnectModelFirst newcomer={nothing} />}
      {plan === null && !failed && <LearningSkeleton count={3} />}
      {nothing && !unconnected && (
        <LearningEmptyState
          title={t('Nothing is due today')}
          description={t('Start something new, or come back when your next review is due.')}
          action={
            <Link
              href={LEARNING_HUB}
              className="inline-flex h-9 items-center rounded-lg bg-primary px-4 text-sm text-primary-foreground"
            >
              {t('Choose what to learn')}
            </Link>
          }
        />
      )}

      {reviews.length > 0 && (
        <TodaySection id="today-reviews" title={t('Review first')} hint={t('These are due now. Reviewing them on time keeps them from fading.')}>
          {reviews.map(review => (
            <ReviewRow
              key={reviewKey(review)}
              review={review}
              starting={starting}
              onReview={item =>
                begin(reviewKey(item), () =>
                  startMasteryReview({
                    pathId: item.path_id,
                    objectiveId: item.objective_id,
                    objectiveName: item.objective_name,
                    workspaceId: item.content_workspace_id,
                  })
                )
              }
              onPractise={item =>
                practise(item.question_ids, item.content_workspace_id, item.content_workspace_name)
              }
            />
          ))}
        </TodaySection>
      )}

      {learnNext.length > 0 && (
        <TodaySection id="today-learn" title={t('Learn next')}>
          {learnNext.map(item => (
            <LearnRow
              key={`${item.content_workspace_id}:${item.path_id}`}
              item={item}
              starting={starting === `learn:${item.content_workspace_id}:${item.path_id}`}
              disabled={!!starting}
              onStart={() =>
                begin(`learn:${item.content_workspace_id}:${item.path_id}`, () =>
                  startMasteryStudy({
                    pathId: item.path_id,
                    objectiveName: item.objective_name,
                    workspaceId: item.content_workspace_id,
                  })
                )
              }
            />
          ))}
        </TodaySection>
      )}

      {mistakes.length > 0 && (
        <TodaySection
          id="today-mistakes"
          title={t('Mistakes from the last 48 hours')}
          action={
            <button
              type="button"
              onClick={() => setSession(mistakeRefs(mistakes))}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border px-3 text-xs hover:bg-muted"
            >
              <Repeat2 size={14} />
              {t('Try these again')}
            </button>
          }
        >
          {mistakes.map(item => (
            <li
              data-anim="fold"
              key={`${item.content_workspace_id}:${item.entry_id}`}
              className="flex items-start gap-3 rounded-xl border border-border bg-card p-3"
            >
              <TriangleAlert size={16} className="mt-0.5 shrink-0 text-amber-600" aria-hidden="true" />
              <div className="min-w-0 flex-1">
                <p className="line-clamp-2 text-sm"><InlineMarkdown content={item.question} /></p>
                <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                  {[
                    item.result === 'partial' ? t('Partly right') : t('Wrong'),
                    item.material_title,
                    item.content_workspace_name,
                    formatRelativeTime(item.occurred_at, i18n.language),
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </p>
              </div>
            </li>
          ))}
        </TodaySection>
      )}

      {plan && plan.answered_today > 0 && (
        <p className="mt-2 text-xs text-[var(--muted-foreground)]">
          {t('{{count}} answers saved today', { count: plan.answered_today })}
        </p>
      )}
    </LearningShell>
  )
}

/** The classroom studio, with this objective preset so the lesson's quiz counts toward it. */
function classroomHref(item: TodayLearnNext): string {
  const query = new URLSearchParams({
    mastery_path: item.path_id,
    objective: item.objective_id,
    objective_name: item.objective_name,
    objective_workspace: item.content_workspace_id,
  })
  return `/education?${query}`
}

function reviewKey(review: TodayReview): string {
  return review.kind === 'objective'
    ? `review:${review.content_workspace_id}:${review.path_id}:${review.objective_id}`
    : `questions:${review.content_workspace_id}`
}

function mistakeRefs(mistakes: TodayMistake[]): PracticeRef[] {
  const seen = new Set<string>()
  return mistakes.flatMap(item => {
    const key = `${item.content_workspace_id}:${item.entry_id}`
    if (seen.has(key)) return []
    seen.add(key)
    return [
      {
        id: item.entry_id,
        content_workspace_id: item.content_workspace_id,
        content_workspace_name: item.content_workspace_name,
      },
    ]
  })
}

function TodaySection({
  id,
  title,
  hint,
  action,
  children,
}: {
  id: string
  title: string
  hint?: string
  action?: ReactNode
  children: ReactNode
}) {
  return (
    <section aria-labelledby={id} className="mb-8">
      <div className="mb-3 flex items-end justify-between gap-3">
        <div>
          <h2 id={id} className="text-[13.5px] font-semibold">
            {title}
          </h2>
          {hint && <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">{hint}</p>}
        </div>
        {action}
      </div>
      <ul className="grid gap-2">{children}</ul>
    </section>
  )
}

function ReviewRow({
  review,
  starting,
  onReview,
  onPractise,
}: {
  review: TodayReview
  starting: string
  onReview: (review: Extract<TodayReview, { kind: 'objective' }>) => void
  onPractise: (review: TodayReview) => void
}) {
  const { t } = useTranslation()
  const key = reviewKey(review)
  const where = review.content_workspace_name
  if (review.kind === 'questions') {
    return (
      <li className="flex items-center gap-3 rounded-xl border border-border bg-card p-3">
        <BookOpenCheck size={18} className="shrink-0 text-[var(--muted-foreground)]" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium">
            {t('{{count}} practice questions are due', { count: review.question_count })}
          </p>
          <p className="mt-0.5 line-clamp-1 text-xs text-[var(--muted-foreground)]">
            <InlineMarkdown content={review.preview} />
            {review.preview && where ? ' · ' : ''}
            {where}
          </p>
        </div>
        <button
          type="button"
          onClick={() => onPractise(review)}
          className="shrink-0 rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground"
        >
          {t('Practise')}
        </button>
      </li>
    )
  }
  return (
    <li className="flex items-center gap-3 rounded-xl border border-border bg-card p-3">
      <Route size={18} className="shrink-0 text-[var(--muted-foreground)]" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium">{review.objective_name}</p>
        <p className="mt-0.5 truncate text-xs text-[var(--muted-foreground)]">
          {[
            review.path_name,
            review.question_count > 0
              ? t('{{count}} saved wrong questions', { count: review.question_count })
              : '',
            where,
          ]
            .filter(Boolean)
            .join(' · ')}
        </p>
      </div>
      {review.question_count > 0 && (
        <button
          type="button"
          onClick={() => onPractise(review)}
          disabled={!!starting}
          className="shrink-0 rounded-lg border border-border px-3 py-1.5 text-xs hover:bg-muted disabled:opacity-50"
        >
          {t('Redo saved questions')}
        </button>
      )}
      <button
        type="button"
        onClick={() => onReview(review)}
        disabled={!!starting}
        className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground disabled:opacity-50"
      >
        {starting === key && <Loader2 size={13} className="animate-spin" aria-hidden="true" />}
        {t('Start review')}
      </button>
    </li>
  )
}

/** What a press on the row leads to, where that is not simply the next lesson. */
const LEARN_ACTIONS: Record<string, string> = {
  answer_pending: 'Answer the open question',
  chapter_test: 'Take the chapter test',
  review: 'Start review',
}

function LearnRow({
  item,
  starting,
  disabled,
  onStart,
}: {
  item: TodayLearnNext
  starting: boolean
  disabled: boolean
  onStart: () => void
}) {
  const { t } = useTranslation()
  return (
    <li className="flex items-center gap-3 rounded-xl border border-border bg-card p-3">
      <Route size={18} className="shrink-0 text-[var(--muted-foreground)]" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium">{item.objective_name}</p>
        <p className="mt-0.5 truncate text-xs text-[var(--muted-foreground)]">
          {[
            item.path_name,
            t('{{mastered}} of {{total}} mastered', { mastered: item.mastered, total: item.total }),
            item.content_workspace_name,
          ]
            .filter(Boolean)
            .join(' · ')}
        </p>
      </div>
      <Link
        href={classroomHref(item)}
        className="hidden shrink-0 rounded-lg px-2 py-1.5 text-xs text-[var(--muted-foreground)] hover:bg-muted hover:text-foreground sm:inline-flex"
      >
        {t('Make a classroom lesson')}
      </Link>
      <button
        type="button"
        onClick={onStart}
        disabled={disabled}
        className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs hover:bg-muted disabled:opacity-50"
      >
        {starting && <Loader2 size={13} className="animate-spin" aria-hidden="true" />}
        {t(LEARN_ACTIONS[item.action] ?? 'Continue')}
      </button>
    </li>
  )
}
