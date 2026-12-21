import type * as React from 'react'
import type { DesktopPortalApi, DesktopTranslate } from './background-jobs'

export interface WorkspaceInteractionsProps {
  sessionId: string
  running?: boolean
  busy?: boolean
  /** Called after an answer or plan change is confirmed. */
  refresh?: () => unknown
}

/**
 * Question cards (host-issued permission cards answer with their one-time
 * nonce), plan mode, presented files and file changes of one workspace session.
 */
export function createWorkspaceInteractions(
  react: typeof React,
  jsx: { jsx: (...args: any[]) => any },
  api: DesktopPortalApi,
  tr: DesktopTranslate,
  loadPdf?: () => Promise<any>,
): (props: WorkspaceInteractionsProps) => React.ReactElement | null
