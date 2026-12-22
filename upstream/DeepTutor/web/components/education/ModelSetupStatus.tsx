'use client'

import { standaloneCopy, useStandaloneCopy } from '@/i18n/standalone'
import { useModelConnection } from '@/hooks/useModelConnection'
import { ConnectionSummary } from './ConnectionSummary'

export function ModelSetupStatus({ service }: { service: 'llm' | 'embedding' }) {
  useStandaloneCopy()
  const connection = useModelConnection()
  if (service === 'llm') return <ConnectionSummary connection={connection} />
  if (!connection?.embedding) return null
  const embedding = connection.embedding
  return <div className="rounded-xl border border-[var(--border)] p-4 text-xs leading-relaxed" role="status"><strong className="block text-sm">{standaloneCopy("Embedding search:")} {embedding.verified ? standaloneCopy("Verified") : embedding.configured ? standaloneCopy("Configured; verification pending") : standaloneCopy("Not configured")}</strong>{embedding.model && <p className="mt-1">{embedding.provider} · {embedding.model}</p>}<p className="mt-2 text-[var(--muted-foreground)]">{embedding.message}</p></div>
}
