'use client'

/**
 * Workspace session interactions (question and permission cards, plan mode,
 * presented files, file changes), generated into lib/desktop-controls from
 * integration/frontend. Only the workspace agent page shows them; see
 * DesktopControls.tsx for the shared portal and the build markers.
 */
import * as React from 'react'
import * as jsxRuntime from 'react/jsx-runtime'
import { standaloneCopy } from '@/i18n/standalone'
import { loadPdfjs } from '@/lib/pdfjs-loader'
import { createWorkspaceInteractions } from '@/lib/desktop-controls/workspace-interactions'
import { desktopPortal } from './DesktopControls'

export const WorkspaceInteractions = createWorkspaceInteractions(React, jsxRuntime, desktopPortal, standaloneCopy, loadPdfjs)
