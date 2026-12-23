'use client'

import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { saveSpendingLimit, usd } from '@/lib/usage-statistics'

/** The learner's own limit for the model cost of a month (ADR 0101). */
export default function SpendingLimit({ spent, limit, onSaved }: {
  spent: number
  limit: number | null
  onSaved: () => void
}) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState<string | null>(null)
  const [state, setState] = useState<'idle' | 'saving' | 'failed'>('idle')
  const text = draft ?? (limit === null ? '' : String(limit))
  const amount = text.trim() === '' ? null : Number(text)
  const valid = amount === null || (Number.isFinite(amount) && amount > 0 && amount <= 100_000)
  const reached = limit !== null && spent >= limit
  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (!valid || amount === limit) return
    setState('saving')
    try {
      await saveSpendingLimit(amount)
      setState('idle')
      setDraft(null)
      onSaved()
    } catch {
      setState('failed')
    }
  }
  return (
    <form onSubmit={save} aria-label={t('Monthly cost limit')} className="rounded-xl border border-[var(--border)] px-4 py-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-sm font-medium">{t('Monthly cost limit')}</p>
          <p className={`mt-1 ${reached ? 'text-[var(--destructive)]' : 'text-[var(--muted-foreground)]'}`}>
            {limit === null
              ? t('{{spent}} this month. No limit is set.', { spent: usd(spent) })
              : reached
                ? t('{{spent}} of {{limit}} this month. New work waits until you raise the limit.', { spent: usd(spent), limit: usd(limit) })
                : t('{{spent}} of {{limit}} this month.', { spent: usd(spent), limit: usd(limit) })}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label className="flex items-center gap-1.5">
            <span aria-hidden="true">$</span>
            <input
              inputMode="decimal"
              aria-label={t('Limit in US dollars')}
              aria-invalid={!valid}
              placeholder={t('No limit')}
              value={text}
              onChange={event => setDraft(event.target.value)}
              className="w-24 rounded-lg border border-[var(--border)] bg-transparent px-2 py-1.5 tabular-nums aria-[invalid=true]:border-[var(--destructive)]"
            />
          </label>
          <button
            type="submit"
            disabled={!valid || amount === limit || state === 'saving'}
            className="rounded-lg border border-[var(--border)] px-3 py-1.5 font-medium hover:bg-[var(--muted)] disabled:opacity-40"
          >
            {t('Save')}
          </button>
        </div>
      </div>
      {state === 'failed' && <p role="alert" className="mt-2 text-[var(--destructive)]">{t('The limit could not be saved. Try again.')}</p>}
    </form>
  )
}
