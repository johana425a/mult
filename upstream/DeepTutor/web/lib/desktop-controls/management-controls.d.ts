import type * as React from 'react'
import type { BackgroundJobsProps, DesktopTranslate } from './background-jobs'

export type DesktopAccessLevel = 'workspace' | 'full'

/** Props the management controls pass to the access selector they wrap. */
export interface AccessSelectorProps {
  compact?: boolean
  disabled?: boolean
  /** The confirmed level, or null when the setting could not be read. */
  onChange?: (level: DesktopAccessLevel | null) => void
  onSaving?: (saving: boolean) => void
}

export interface ManagementControlsProps extends AccessSelectorProps {
  /** Conversation whose background jobs post a finish notice here. */
  sessionId?: string | null
}

/**
 * Access selector plus the background job monitor. A compact selector
 * registers its confirmed level in globalThis.__deepSteamAccessViews, which
 * the chat reads before sending (any missing or non-full view sends
 * Workspace only).
 */
export function createManagementControls(
  react: typeof React,
  Access: React.ComponentType<AccessSelectorProps>,
  Jobs: React.ComponentType<BackgroundJobsProps>,
  tr: DesktopTranslate,
): (props: ManagementControlsProps) => React.ReactElement
