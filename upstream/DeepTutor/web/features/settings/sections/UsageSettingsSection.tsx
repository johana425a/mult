'use client'

import { useEffect, useState } from 'react'
import { ChevronLeft, ChevronRight, RefreshCw } from 'lucide-react'
import { useRouter, useSearchParams } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import { SettingsPageHeader } from '@/components/settings/shared'
import { fetchUsageStatistics, usageCost, usageYear, UsageStatisticsError, type UsageFailureCode, type UsageStatistics } from '@/lib/usage-statistics'
import { usageProviderName } from '@/lib/provider-branding'
import SpendingLimit from '../components/SpendingLimit'
import UsageActivity from '../components/UsageActivity'
import { interfaceLocale } from '@/lib/datetime'

export default function UsageSettingsSection() {
  const { t, i18n } = useTranslation()
  const router = useRouter()
  const search = useSearchParams()
  const currentYear = new Date().getFullYear()
  const year = usageYear(search.get('year'), currentYear)
  const [snapshot, setSnapshot] = useState<{
    key: string
    data: UsageStatistics | null
    error: UsageFailureCode | null
  } | null>(null)
  const [revision, setRevision] = useState(0)
  const requestKey = `${year}:${revision}`
  const data = snapshot?.data
  const loading = snapshot?.key !== requestKey
  const error = !loading && Boolean(snapshot?.error)
  useEffect(() => {
    const controller = new AbortController()
    fetchUsageStatistics(year, controller.signal)
      .then(value => {
        if (!controller.signal.aborted) setSnapshot({ key: requestKey, data: value, error: null })
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted)
          setSnapshot(previous => ({ key: requestKey, data: previous?.data ?? null,
            error: failure instanceof UsageStatisticsError ? failure.code : 'unavailable' }))
      })
    return () => controller.abort()
  }, [year, requestKey])
  const changeYear = (next: number) => {
    const query = new URLSearchParams(search.toString())
    query.set('year', String(next))
    router.push(`/settings/usage?${query}`, { scroll: false })
  }
  const n = (value?: number | null) => (value == null ? '—' : value.toLocaleString(interfaceLocale()))
  const percent = (value?: number | null) => (value == null ? '—' : `${(value * 100).toFixed(1)}%`)
  const visible = data?.year === year ? data : null
  const stats = visible?.totals
  const models = visible?.models.filter(model => model.model) ?? []
  const historical = visible?.models.filter(model => !model.model) ?? []
  const errorMessage = snapshot?.error === 'timezone_data_unavailable'
    ? t('The app is missing time-zone data. Repair the app runtime and retry.')
    : snapshot?.error === 'invalid_timezone'
      ? t('The current time zone is not recognized. Check the system time zone and retry.')
      : snapshot?.error === 'authentication_required'
        ? t('Sign in again to view usage statistics.')
        : t('Unable to load usage statistics.')
  const knownTotals = visible && (visible.tracked_turns > 0 || visible.turns === 0)
  return (
    <div>
      <SettingsPageHeader
        title={t('Usage statistics')}
        description={t('Model usage across conversations, personalized learning, and background tasks.')}
      />
      <div className="mb-6 flex items-center justify-between gap-3">
        <div className="inline-flex items-center gap-3 rounded-lg border border-[var(--border)] px-1 py-1">
          <button
            type="button"
            aria-label={t('Previous year')}
            disabled={year <= 1970}
            onClick={() => changeYear(year - 1)}
            className="rounded-md p-1.5 hover:bg-[var(--muted)] disabled:opacity-30"
          >
            <ChevronLeft size={15} />
          </button>
          <span className="min-w-12 text-center text-sm font-medium tabular-nums">{year}</span>
          <button
            type="button"
            aria-label={t('Next year')}
            disabled={year >= currentYear}
            onClick={() => changeYear(year + 1)}
            className="rounded-md p-1.5 hover:bg-[var(--muted)] disabled:opacity-30"
          >
            <ChevronRight size={15} />
          </button>
          <button
            type="button"
            disabled={year === currentYear}
            onClick={() => changeYear(currentYear)}
            className="rounded-md border-l border-[var(--border)] px-2 py-1.5 text-xs hover:bg-[var(--muted)] disabled:opacity-40"
          >
            {t('Back to this year')}
          </button>
        </div>
        <button
          type="button"
          aria-label={t('Refresh usage')}
          disabled={loading}
          onClick={() => setRevision(value => value + 1)}
          className="rounded-lg p-2 text-[var(--muted-foreground)] hover:bg-[var(--muted)] disabled:opacity-40"
        >
          <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
        </button>
      </div>
      <p className="mb-5 text-xs text-[var(--muted-foreground)]">
        {t('— means the provider did not supply the metric. This page shows recorded usage, not remaining quota.')}
      </p>
      {error && (
        <div
          role="alert"
          className="mb-5 flex items-center justify-between rounded-lg bg-[var(--destructive)]/5 px-3 py-2 text-xs text-[var(--destructive)]"
        >
          <span>{errorMessage}</span>
          <button
            type="button"
            onClick={() => setRevision(value => value + 1)}
            className="px-2 py-1 font-medium"
          >
            {t('Retry')}
          </button>
        </div>
      )}
      {loading && !visible && (
        <div role="status" className="py-16 text-center text-sm text-[var(--muted-foreground)]">
          {t('Loading usage…')}
        </div>
      )}
      {visible && (
        <div className="space-y-6" aria-busy={loading}>
          {error && <p className="text-xs text-[var(--muted-foreground)]">
            {t('Showing the last successfully loaded data.')}
          </p>}
          <dl className="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-5">
            {[
              [t('Total tokens'), knownTotals ? n(stats?.total_tokens) : '—'],
              [t('Input tokens'), knownTotals ? n(stats?.prompt_tokens) : '—'],
              [t('Output tokens'), knownTotals ? n(stats?.completion_tokens) : '—'],
              [t('Cache hit rate'), percent(stats?.cache_hit_rate)],
              [t('Cost'), usageCost(stats)],
            ].map(([label, value]) => (
              <div key={label}>
                <dt className="mb-1.5 text-xs text-[var(--muted-foreground)]">{label}</dt>
                <dd className="text-xl font-semibold tracking-tight tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
          {(stats?.estimated_calls ?? 0) > 0 && <p className="text-xs text-[var(--muted-foreground)]">
            {t('Totals include estimates for {{calls}} calls. Estimated amounts are approximate.', { calls: n(stats?.estimated_calls) })}
          </p>}
          {stats && stats.total_calls > 0 && <p className="text-xs text-[var(--muted-foreground)]">
            {stats.priced_calls < stats.total_calls
              ? t("Cost follows the providers' list prices. {{calls}} calls have no known price and are not included.", { calls: n(stats.total_calls - stats.priced_calls) })
              : t("Cost follows the providers' list prices; the provider's bill decides.")}
          </p>}
          {year === currentYear && <SpendingLimit
            spent={visible.month_cost_usd}
            limit={visible.monthly_limit_usd ?? null}
            onSaved={() => setRevision(value => value + 1)}
          />}
          <UsageActivity
            key={year}
            days={visible.days}
            year={year}
            activeDays={visible.active_days}
            turns={visible.turns}
          />
          <section aria-label={t('Usage by model')}>
            <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="text-sm font-medium">{t('Usage by model')}</h2>
              <span className="text-xs text-[var(--muted-foreground)]">
                {t('{{calls}} LLM calls · {{sessions}} sessions', {
                  calls: n(stats?.total_calls),
                  sessions: n(visible.sessions),
                })}
              </span>
            </div>
            {models.length ? (
              <div className="overflow-x-auto rounded-xl border border-[var(--border)]">
                <table className="w-full min-w-[780px] text-xs tabular-nums">
                  <thead>
                    <tr className="border-b border-[var(--border)] bg-[var(--muted)]/40 text-[11px] text-[var(--muted-foreground)]">
                      {[
                        t('Model'),
                        t('Total tokens'),
                        t('Input tokens'),
                        t('Output tokens'),
                        t('Cost'),
                        t('Cache hit rate'),
                        t('LLM calls'),
                        t('TTFT'),
                        t('TPS'),
                      ].map((label, index) => (
                        <th
                          key={label}
                          scope="col"
                          className={`px-3 py-3 font-medium ${index ? 'text-right' : 'text-left'}`}
                        >
                          {label}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {models.map(model => (
                      <tr
                        key={JSON.stringify([model.provider, model.model])}
                        className="border-b border-[var(--border)]/60 last:border-0 hover:bg-[var(--muted)]/30"
                      >
                        <th
                          scope="row"
                          className="max-w-[220px] break-words px-3 py-3 text-left font-medium"
                        >
                          <span className="block">{model.model}</span>
                          {model.estimated_calls > 0 && (
                            <span className="mt-1 block text-[10px] font-normal text-[var(--muted-foreground)]">
                              {t('{{calls}} estimated calls', { calls: n(model.estimated_calls) })}
                            </span>
                          )}
                          {usageProviderName(model.provider, i18n?.language ?? 'en') && (
                            <span className="mt-1 block text-[10px] font-normal text-[var(--muted-foreground)]">
                              {usageProviderName(model.provider, i18n?.language ?? 'en')}
                            </span>
                          )}
                        </th>
                        <td className="px-3 py-3 text-right font-medium">
                          {n(model.total_tokens)}
                        </td>
                        <td className="px-3 py-3 text-right">{n(model.prompt_tokens)}</td>
                        <td className="px-3 py-3 text-right">{n(model.completion_tokens)}</td>
                        <td className="px-3 py-3 text-right">{usageCost(model)}</td>
                        <td className="px-3 py-3 text-right">{percent(model.cache_hit_rate)}</td>
                        <td className="px-3 py-3 text-right">{n(model.total_calls)}</td>
                        <td className="whitespace-nowrap px-3 py-3 text-right">
                          {model.ttft_seconds == null
                            ? '—'
                            : t('{{value}} s', { value: model.ttft_seconds.toFixed(2) })}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 text-right">
                          {model.tokens_per_second == null
                            ? '—'
                            : t('{{value}} tok/s', { value: model.tokens_per_second.toFixed(1) })}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="rounded-xl border border-dashed border-[var(--border)] px-5 py-10 text-center text-sm text-[var(--muted-foreground)]">
                {t('No recorded model usage for this year.')}
              </div>
            )}
            {historical.length > 0 && (
              <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--muted-foreground)]">
                <span>{t('Historical usage without recoverable model details')}</span>
                <span className="tabular-nums">{t('{{value}} tokens', {value: n(historical.reduce((sum, model) => sum + model.total_tokens, 0))})}</span>
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  )
}
