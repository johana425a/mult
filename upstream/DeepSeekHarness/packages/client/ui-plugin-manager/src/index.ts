/** Optional official npm connectivity check for Remote clients. */

import type { Context } from '@deepseek-ai/cordis'
import z from '@deepseek-ai/schemastery'
import { MAX_TIMER_DELAY_MS } from '@deepseek-ai/dsh-timeout'
import { Remote, TypertRemoteService } from '@deepseek-ai/dsh-typert-protocol'

declare module '@deepseek-ai/cordis' {
  interface Context {
    pluginRegistryProbe: PluginRegistryProbe
  }
}

/** Registry-probe deadline and process-local cache policy. */
export interface Config {
  /** Enable the npm registry connectivity check. */
  registryProbeEnabled: boolean
  /** Deadline for the HTTPS check, including response cleanup. */
  registryProbeTimeoutMs: number
  /** Lifetime of the cached response or unavailable result. */
  registryProbeCacheTtlMs: number
}

/** Check the official npm registry without changing a client's selection. */
export default class PluginRegistryProbe extends TypertRemoteService {
  static Config: z<Partial<Config>, Config> = z.object({
    registryProbeEnabled: z.boolean().default(false),
    registryProbeTimeoutMs: z.natural().min(1).max(MAX_TIMER_DELAY_MS).default(1500),
    registryProbeCacheTtlMs: z.natural().default(300000),
  })

  private readonly lifetime = new AbortController()
  private pending: Promise<string | null> | undefined
  private cached: { registry: string | null; expiresAt: number } | undefined

  constructor(ctx: Context, private readonly config: Config) {
    super(ctx, 'pluginRegistryProbe')
    ctx.effect(() => async () => {
      this.lifetime.abort()
      await this.pending
    })
  }

  /**
   * Check npm through the Host's fetch proxy. Concurrent readers share the request.
   * @returns the official npm URL on success, or null when disabled or unavailable.
   * @throws rejects when the service has been unloaded.
   */
  @Remote
  async fastest(): Promise<string | null> {
    this.lifetime.signal.throwIfAborted()
    if (!this.config.registryProbeEnabled) return null
    if (this.cached !== undefined && this.cached.expiresAt > Date.now()) return this.cached.registry
    this.pending ??= this.probe().finally(() => { this.pending = undefined })
    return this.pending
  }

  private async probe(): Promise<string | null> {
    const registryUrl = 'https://registry.npmjs.org/'
    const signal = AbortSignal.any([this.lifetime.signal, AbortSignal.timeout(this.config.registryProbeTimeoutMs)])
    let registry: string | null
    try {
      const response = await fetch(registryUrl + '-/ping', { signal, redirect: 'error' })
      await response.body?.cancel()
      registry = response.ok ? registryUrl : null
    } catch (_unavailableRegistry) {
      registry = null
    }
    if (!this.lifetime.signal.aborted) this.cached = { registry, expiresAt: Date.now() + this.config.registryProbeCacheTtlMs }
    return registry
  }
}
