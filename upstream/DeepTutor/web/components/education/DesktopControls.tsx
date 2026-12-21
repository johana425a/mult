'use client'

/**
 * Desktop controls built into the source tree: the background job monitor and
 * the workspace session interactions (question and permission cards, plan
 * mode, presented files, file changes).
 *
 * The component code lives in lib/desktop-controls and is generated from
 * integration/frontend, the same files scripts/patch_management_ui.py embeds
 * into older installed bundles, so a clean build and a patched installation
 * behave the same.
 */
import * as React from 'react'
import * as jsxRuntime from 'react/jsx-runtime'
import { standaloneCopy } from '@/i18n/standalone'
import { deepsteamJSON, deepsteamRequest, deepsteamService } from '@/lib/deepsteam-api'
import { loadPdfjs } from '@/lib/pdfjs-loader'
import { Dialog } from '@/shared/ui/Dialog'
import { createBackgroundJobs, type DesktopPortalApi } from '@/lib/desktop-controls/background-jobs'
import { createWorkspaceInteractions } from '@/lib/desktop-controls/workspace-interactions'

/** Build markers. scripts/patch_management_ui.py treats a build that carries
 * both as already containing the management controls. */
export const DESKTOP_CONTROLS_SOURCE = 'deepsteam-desktop-controls-v1'
export const WORKSPACE_AGENT_SOURCE = 'deepsteam-workspace-agent-v1'

const portal: DesktopPortalApi = { O1: deepsteamRequest, RL: deepsteamJSON, OM: deepsteamService }

export const BackgroundJobs = createBackgroundJobs(React, jsxRuntime, portal, standaloneCopy, Dialog)

export const WorkspaceInteractions = createWorkspaceInteractions(React, jsxRuntime, portal, standaloneCopy, loadPdfjs)
