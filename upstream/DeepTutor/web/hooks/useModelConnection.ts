'use client'

import * as React from 'react'
import { useEffect } from 'react'
import { ACCOUNT_SCOPE, useRetained } from '@/lib/sidebar-view-state.cjs'
import { deepsteamRequest } from '@/lib/deepsteam-api'
import type { ModelConnection } from '@/lib/model-connection'
import { LLM_OPTIONS_UPDATED_EVENT } from '@/lib/llm-options'

/**
 * The model the app answers with, or null while that is not known. Every reader
 * shares one retained value. Reading it never probes or calls a model.
 */
export function useModelConnection(pollMs?: number): ModelConnection | null {
  const [connection, setConnection] = useRetained<ModelConnection | null>(React, 'modelConnection', null, ACCOUNT_SCOPE)
  useEffect(() => {
    let alive = true
    const refresh = () => {
      void deepsteamRequest<ModelConnection>('/models/connection')
        .then(value => { if (alive) setConnection(value) })
        .catch(() => { if (alive) setConnection(null) })
    }
    refresh()
    const timer = pollMs ? window.setInterval(refresh, pollMs) : undefined
    window.addEventListener('focus', refresh)
    window.addEventListener(LLM_OPTIONS_UPDATED_EVENT, refresh)
    return () => {
      alive = false
      window.clearInterval(timer)
      window.removeEventListener('focus', refresh)
      window.removeEventListener(LLM_OPTIONS_UPDATED_EVENT, refresh)
    }
  }, [pollMs, setConnection])
  return connection
}
