'use client'

import Link from 'next/link'
import { useModelConnection } from '@/hooks/useModelConnection'
import ProviderIcon from '@/components/common/ProviderIcon'
import { standaloneCopy, useStandaloneCopy } from '@/i18n/standalone'
import Tooltip from '@/shared/ui/Tooltip'

/** Read-only status; never probes or calls a model while rendering navigation. */
export function ModelConnectionChip() {
  useStandaloneCopy()
  const connection = useModelConnection(15000)
  if (!connection?.model) return null
  const provider = standaloneCopy(connection.provider_label)
  const summary = `${provider} · ${connection.model}; ${standaloneCopy('Learning:')} ${standaloneCopy(connection.targets.learning === 'selected' ? 'Connected' : 'Not connected')}; ${standaloneCopy('Classroom:')} ${standaloneCopy(connection.targets.classroom === 'selected' ? 'Connected' : 'Not connected')}`
  return <Tooltip label={summary} as="div" className="mb-2 min-w-0" side="top">
  <Link href="/connect" prefetch={false} className="flex min-w-0 items-center gap-2 rounded-lg border border-[var(--border)] px-2.5 py-2 text-xs">
    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-[var(--primary)]/10 text-[10px] font-semibold text-[var(--primary)]"><ProviderIcon provider={connection.provider} size={16} /></span>
    <span className="min-w-0"><strong className="block truncate text-[11px]">{provider}</strong><span className="block truncate text-[10px] text-[var(--muted-foreground)]">{connection.model}</span></span>
  </Link>
  </Tooltip>
}
