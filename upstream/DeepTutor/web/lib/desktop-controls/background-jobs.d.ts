import type * as React from 'react'

/** The portal transport the desktop controls call (see lib/deepsteam-api). */
export interface DesktopPortalApi {
  /** deepsteamRequest: JSON request to the portal `/api` prefix. */
  O1<T = unknown>(path: string, init?: RequestInit): Promise<T>
  /** deepsteamJSON: a JSON request body. */
  RL(body: unknown, method?: string): RequestInit
  /** deepsteamService: the origin of a local DeepSteam service. */
  OM(port: 3791 | 3793): string
}

export type DesktopTranslate = (text: string) => string

export type BackgroundJobStatus = 'running' | 'stopping' | 'completed' | 'failed' | 'killed'

export interface BackgroundJob {
  id: string
  session_id: string
  status: BackgroundJobStatus
  label?: string
  kind?: string
  job_id?: string
  task_id?: string
  run_id?: string
  is_child?: boolean
  can_cancel?: boolean
  interrupted?: boolean
  exit_code?: number | null
  preview?: string
  output_bytes?: number
  started_at?: number
  finished_at?: number
}

export interface BackgroundJobsProps {
  compact?: boolean
  sessionId?: string | null
}

/** Jobs of the open conversation that finished since the previous poll. */
export function jobsFinishedInSession(
  before: Map<string, boolean> | null | undefined,
  list: readonly BackgroundJob[] | null | undefined,
  sessionId: string | null | undefined,
): BackgroundJob[]

export function createBackgroundJobs(
  react: typeof React,
  jsx: unknown,
  api: DesktopPortalApi,
  tr: DesktopTranslate,
  Modal: React.ComponentType<any>,
): (props?: BackgroundJobsProps) => React.ReactElement | null
