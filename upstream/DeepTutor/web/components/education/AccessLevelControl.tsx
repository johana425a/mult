'use client'

import { standaloneCopy, useStandaloneCopy } from '@/i18n/standalone'
import { calmActionError } from '@/lib/learner-copy'
import * as React from 'react'
import { useEffect, useState } from 'react'
import { FolderLock, HardDrive } from 'lucide-react'
import { Dialog } from '@/shared/ui/Dialog'
import Tooltip from '@/shared/ui/Tooltip'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { harnessWorkspaceAPI as api, type HarnessAccessLevel } from '@/lib/harness-workspace'
import { createManagementControls, type AccessSelectorProps, type ManagementControlsProps } from '@/lib/desktop-controls/management-controls'
import { BackgroundJobs, DESKTOP_CONTROLS_SOURCE } from './DesktopControls'

const options: { id: HarnessAccessLevel; label: string; Icon: typeof FolderLock }[] = [
  { id: 'workspace', label: 'Workspace only', Icon: FolderLock },
  { id: 'full', label: 'Full computer', Icon: HardDrive },
]

/**
 * DeepSteam access level for agent tasks. Full computer lets tasks use other
 * folders and drives; Workspace only keeps file and document tools inside the
 * opened folder and asks before each command. Credential stores stay
 * protected either way. Applies from the next task.
 *
 * Nothing is shown until the saved level has loaded, so the selector never
 * displays (or reports) a level the Host has not confirmed. A failed read
 * reports null and the management controls offer a retry.
 */
function AccessLevelSelector({ disabled, onChange, onSaving, compact }: AccessSelectorProps) {
  useStandaloneCopy()
  const [level, setLevel] = useState<HarnessAccessLevel>('workspace')
  const [available, setAvailable] = useState(false)
  const [locked, setLocked] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    api.access().then(value => {
      if (!active) return
      setLevel(value.default_access); setLocked(Boolean(value.locked)); setAvailable(true); onChange?.(value.default_access)
    }).catch(() => { if (active) onChange?.(null) })
    return () => { active = false }
  }, [onChange])

  const save = async (next: HarnessAccessLevel) => {
    setSaving(true); setError(''); onSaving?.(true)
    try {
      const value = await api.setAccess(next)
      setLevel(value.default_access); onChange?.(value.default_access); setConfirming(false)
    } catch (failure) {
      setError(calmActionError(failure, "save"))
    } finally { onSaving?.(false); setSaving(false) }
  }
  const choose = (next: HarnessAccessLevel) => {
    if (next === level || disabled || locked || saving) return
    if (next === 'full') setConfirming(true)
    else void save(next)
  }

  const index = options.findIndex(option => option.id === level)
  const dialog = <Dialog open={confirming} title={standaloneCopy("Allow access to the whole computer?")} onClose={() => setConfirming(false)} size="sm" busy={saving} closeLabel={standaloneCopy("Close")}
    footer={<><button data-autofocus type="button" className={pageActionClass('secondary')} disabled={saving} onClick={() => setConfirming(false)}>{standaloneCopy("Keep workspace only")}</button>
      <button type="button" className={pageActionClass('primary')} disabled={saving} onClick={() => void save('full')}>{saving ? standaloneCopy("Saving...") : standaloneCopy("Allow full access")}</button></>}>
    <div className="space-y-2 text-sm leading-relaxed">
      <p>{standaloneCopy("Agents will be able to open, search and edit files in other folders and drives when a task needs them, and may look for relevant material on their own, as a coding agent with full access would.")}</p>
      <p className="text-[var(--muted-foreground)]">{standaloneCopy("Commands can run with your user permissions without asking. Installing extensions, starting MCP services and desktop interaction each still need your confirmation. Changes apply to new tasks.")}</p>
    </div>
  </Dialog>
  // Show nothing until the Host has confirmed the saved level.
  if (!available) return null
  if (compact) {
    // Toolbar chip for the chat composer: one tap toggles, full access asks first.
    const current = options[index] ?? options[1]
    const Icon = current.Icon
    const next = level === 'full' ? 'workspace' : 'full'
    const hint = error || (locked ? standaloneCopy("This installation keeps agents inside the opened folder.")
      : level === 'full' ? standaloneCopy("Agents may use other folders and drives. Click to keep them inside the workspace.")
        : standaloneCopy("File tools stay in this folder. Each command needs your approval. Click to allow other drives."))
    return <>
      <Tooltip label={hint} side="top">
      <button type="button" disabled={disabled || locked || saving} onClick={() => choose(next)}
        aria-label={locked
          ? standaloneCopy('Agent access: {{level}}. Fixed by this installation.', { level: standaloneCopy(current.label) })
          : standaloneCopy('Agent access: {{level}}. Switch to {{next}}.', { level: standaloneCopy(current.label), next: standaloneCopy(next === 'full' ? 'Full computer' : 'Workspace only') })}
        className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2 text-[13px] font-medium text-[var(--muted-foreground)] transition-[background-color,color,transform] duration-150 hover:bg-[var(--muted)]/55 hover:text-[var(--foreground)] active:scale-[0.97] disabled:opacity-50">
        <Icon key={level} size={15} strokeWidth={1.7} aria-hidden className="ds-pop-icon" />
        {/* The usual level is its icon; the wide one is always named. */}
        {level === 'full' && <span className="hidden sm:inline">{standaloneCopy(current.label)}</span>}
      </button>
      </Tooltip>
      {dialog}
    </>
  }
  return <div className="flex flex-col gap-1.5">
    <div role="radiogroup" aria-label={standaloneCopy("Agent access level")} className="ds-segmented" data-disabled={disabled || locked || undefined}>
      <span aria-hidden className="ds-segmented-thumb" style={{ transform: `translateX(${index * 100}%)` }} />
      {options.map(({ id, label, Icon }) => <button key={id} type="button" role="radio" aria-checked={level === id}
        disabled={disabled || locked || saving} onClick={() => choose(id)} className="ds-segmented-option">
        <Icon size={13} aria-hidden />{standaloneCopy(label)}
      </button>)}
    </div>
    <p className="text-[11px] leading-snug text-[var(--muted-foreground)]">
      {locked ? standaloneCopy("This installation keeps agents inside the opened folder.")
        : level === 'full' ? standaloneCopy("Agents may use other folders and drives and look for material on their own. Applies from the next task.")
          : standaloneCopy("File tools stay in this folder. You approve each command and repair check before it runs; approved commands use your account and can reach other folders. Extensions and MCP services need Full computer.")}
    </p>
    {error && <p role="alert" className="text-[11px] text-[var(--destructive)]">{error}</p>}
    {dialog}
  </div>
}

const ManagementControls = createManagementControls(React, AccessLevelSelector, BackgroundJobs, standaloneCopy)

/**
 * Agent access selector together with the background job monitor. Used by
 * the chat composer (compact) and the workspace agent page. A compact
 * selector registers its confirmed level for the chat's per-turn access.
 */
export function AccessLevelControl(props: ManagementControlsProps) {
  return <span data-deepsteam-source={DESKTOP_CONTROLS_SOURCE} className="contents"><ManagementControls {...props} /></span>
}
