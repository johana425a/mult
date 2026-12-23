'use client'

import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import ModelSelector from '@/components/chat/home/ModelSelector'
import { useLLMOptions } from '@/hooks/useLLMOptions'
import type { LLMSelection } from '@/features/chat/model/protocol'
import { resolveModel, type ResolvedModel } from '@/lib/resolved-model'
import { interfaceLocale } from '@/lib/datetime'
import { reasoningEffortLabel } from '@/lib/reasoning-effort'

export function UnifiedModelControl({ value, onChange, surface, disabled = false, label, placement = 'top', emptyHint }: {
  value: LLMSelection | null
  onChange: (selection: LLMSelection | null) => void
  surface: string
  disabled?: boolean
  label?: string
  placement?: 'top' | 'bottom'
  /** What to do when no model is connected, where the general sentence would point to the page itself. */
  emptyHint?: ReactNode
}) {
  const { t } = useTranslation()
  const models = useLLMOptions()
  const profileId = value?.profile_id
  const modelId = value?.model_id
  const selection = useMemo(() => profileId && modelId ? { profile_id: profileId, model_id: modelId } : null, [profileId, modelId])
  const requestKey = JSON.stringify([selection, surface, models.activeDefault])
  const [result, setResult] = useState<{ key: string; resolved: ResolvedModel | null; error: string } | null>(null)
  const resolved = result?.key === requestKey ? result.resolved : null
  const error = result?.key === requestKey ? result.error : ''
  const noModelConnected = !models.loading && models.options.length === 0
  useEffect(() => {
    let alive = true
    void resolveModel(selection, surface).then(response => { if (alive) setResult({ key: requestKey, resolved: response.resolved_model, error: '' }) }).catch(() => { if (alive) setResult({ key: requestKey, resolved: null, error: 'The model is unavailable. Check the connection or select another model.' }) })
    return () => { alive = false }
  }, [selection, surface, models.options, requestKey])
  // Only what is known: a missing number helps nobody choose a model.
  const facts = resolved ? [
    resolved.context_window ? `${t('Context')} ${(resolved.context_window / 1000).toLocaleString(interfaceLocale(), { maximumFractionDigits: 1 })}k` : '',
    resolved.reasoning_effort ? `${t('Reasoning')} ${t(reasoningEffortLabel(resolved.reasoning_effort))}` : '',
  ].filter(Boolean) : []
  return <div className="min-w-0 space-y-1.5" data-model-surface={surface}>
    {label && <p className="text-xs font-medium text-[var(--muted-foreground)]">{label}</p>}
    <ModelSelector options={models.options} activeDefault={models.activeDefault} value={value} loading={models.loading} error={models.error} disabled={disabled} allowSystemDefault pinned placement={placement} onChange={onChange} onRefresh={() => void models.refresh({ force: true })} />
    {error && (noModelConnected
      // First run: nothing is connected yet, which is a next step, not a fault.
      ? <p role="status" className="text-xs text-[var(--muted-foreground)]">{emptyHint ?? t("No model is connected yet. Open Connect model, pick a provider and add its key to get started.")}</p>
      : <p role="status" className="text-xs text-[var(--destructive)]">{t(error)}</p>)}
    {facts.length > 0 && <p className="text-[11px] text-[var(--muted-foreground)]">{facts.join(' · ')}</p>}
  </div>
}
