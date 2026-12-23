'use client'

import { calmActionError } from "@/lib/learner-copy";
import { standaloneCopy, useStandaloneCopy } from '@/i18n/standalone'
import { serviceMessage } from '@/lib/service-message'
import { sourceRangeLabel } from '@/lib/source-range'
import { pageActionClass } from '@/components/layout/FeaturePage'
import { useEffect, useRef, useState } from 'react'
import { deepsteamService, deepsteamServiceFetch } from '@/lib/deepsteam-api'
import { WorkspaceSourceStatus } from '@/components/workspaces/WorkspaceSourceStatus'
import { useChatWorkspaces } from '@/hooks/useChatWorkspaces'
import Link from 'next/link'
import { FolderOpen } from 'lucide-react'

const action = pageActionClass('secondary')
/** The widest range the service reads for one lesson, and what an upload uses until the learner narrows it. */
const WIDEST = 40

interface Entry { path: string; name: string; is_dir: boolean; size_bytes?: number }
interface WindowResult {
  ok: boolean; status: string; text: string; next_cursor?: string | null; truncated?: boolean
  document: { sha256: string; unit_count?: number }; warnings?: string[]
  units?: { locator: Record<string, unknown>; assets?: { id: string }[] }[]
}

async function call<T>(path: string, payload: unknown): Promise<T> {
  const response = await deepsteamServiceFetch(`${deepsteamService(3791)}/api${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    signal: AbortSignal.timeout(180000),
  })
  const body = await response.json()
  if (!response.ok || body.ok === false) throw new Error(typeof body.detail === 'string' ? body.detail : body.error?.message || standaloneCopy('Material reading did not finish. Try again.'))
  return body as T
}

/** Reads only explicitly selected files in the task's existing workspace. */
export function WorkspaceMaterialPicker({ workspaceId, materialId, onSelected, onCancel, onChooseWorkspace }: {
  workspaceId: string; materialId?: string; onSelected: (id: string) => void; onCancel: () => void
  onChooseWorkspace?: (id: string) => void
}) {
  useStandaloneCopy()
  const panel = useRef<HTMLElement>(null)
  // It opens below its button, which may be the last thing in the window.
  useEffect(() => { panel.current?.scrollIntoView?.({ block: 'nearest' }) }, [])
  const [directory, setDirectory] = useState('')
  const [entries, setEntries] = useState<Entry[]>([])
  const [listTruncated, setListTruncated] = useState(false)
  const [path, setPath] = useState('')
  const [preview, setPreview] = useState<WindowResult | null>(null)
  const [cursor, setCursor] = useState<string | null>(null)
  const [history, setHistory] = useState<(string | null)[]>([])
  const [units, setUnits] = useState(WIDEST)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const generation = useRef(0)
  useEffect(() => () => { generation.current += 1 }, [])

  const read = async (file: string, next: string | null, maxUnits = units, hash?: string) => {
    const version = ++generation.current
    setBusy(true); setError('')
    try {
      const result = await call<WindowResult>(materialId ? `/materials/${encodeURIComponent(materialId)}/read`
        : `/workspaces/${encodeURIComponent(workspaceId)}/documents/read`,
      { path: file, cursor: next, document_sha256: hash, max_units: maxUnits })
      if (version === generation.current) { setPreview(result); setPath(file); setCursor(next) }
    } catch (reason) { if (version === generation.current) { setError(calmActionError(reason, "load")); setPreview(null) } }
    finally { if (version === generation.current) setBusy(false) }
  }

  useEffect(() => {
    if (materialId) { void read('', null); return }
    if (!workspaceId) return
    const version = ++generation.current
    setBusy(true); setError(''); setPreview(null)
    void call<{ entries: Entry[]; truncated?: boolean }>(`/workspaces/${encodeURIComponent(workspaceId)}/documents/list`, { path: directory })
      .then(result => { if (version === generation.current) { setEntries(result.entries || []); setListTruncated(Boolean(result.truncated)) } })
      .catch(reason => { if (version === generation.current) setError(calmActionError(reason, "load")) })
      .finally(() => { if (version === generation.current) setBusy(false) })
    // The selected workspace and directory own this picker instance.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceId, directory, materialId])

  const select = async () => {
    if (!preview || busy) return
    setBusy(true); setError('')
    try {
      const result = await call<{ id: string }>(materialId ? `/materials/${encodeURIComponent(materialId)}/select-range` : '/materials/from-workspace',
        { workspace_id: workspaceId, path, cursor, document_sha256: preview.document.sha256, max_units: units })
      onSelected(result.id)
    } catch (reason) { setError(calmActionError(reason, "save")); setBusy(false) }
  }
  return <section ref={panel} data-anim="fold" className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-4" aria-label={standaloneCopy("Select workspace materials")}>
    <div className="flex items-center justify-between gap-3"><h3 className="font-medium">{materialId ? standaloneCopy("Select classroom reading range") : workspaceId ? standaloneCopy("Choose materials from the current workspace") : standaloneCopy("Which workspace is the file in?")}</h3>
      <button type="button" className={action} disabled={busy} onClick={onCancel}>{standaloneCopy("Close")}</button></div>
    {!materialId && <WorkspaceSourceStatus workspaceId={workspaceId} compact />}
    {!workspaceId && !materialId && <WorkspaceChoice onChoose={onChooseWorkspace} />}
    {error && <p role="alert" className="mt-3 text-sm text-[var(--destructive)]">{error}</p>}
    {!materialId && workspaceId && <div className="mt-3 max-h-56 overflow-y-auto rounded border border-[var(--border)] p-2" aria-label={standaloneCopy("Workspace files")}>
      {directory && <button type="button" disabled={busy} className="block p-2 text-sm" onClick={() => setDirectory(directory.split('/').slice(0, -1).join('/'))}>{standaloneCopy("Up one level")}</button>}
      {entries.map(entry => <button key={entry.path} type="button" disabled={busy} className="block w-full rounded p-2 text-left text-sm hover:bg-[var(--muted)]"
        onClick={() => { setHistory([]); if (entry.is_dir) setDirectory(entry.path); else void read(entry.path, null) }}>{entry.is_dir ? standaloneCopy("Folder: ") : ''}{entry.name}</button>)}
      {!entries.length && !busy && <p className="p-2 text-sm">{standaloneCopy("No usable materials in this directory.")}</p>}
      {listTruncated && <p className="p-2 text-xs">{standaloneCopy("Only part of this large directory is shown. Open a more specific subfolder.")}</p>}
    </div>}
    {busy && <p role="status" className="mt-3 text-sm">{standaloneCopy("Reading materials...")}</p>}
    {preview && <div className="mt-4 space-y-3">
      <p className="break-words text-sm font-medium">{path || standaloneCopy("Uploaded material")} · {sourceRangeLabel(preview.units?.map(unit => unit.locator))}</p>
      <label className="flex flex-wrap items-center gap-2 text-sm">{standaloneCopy("Range per read")}
        <select aria-label={standaloneCopy("Range per read")} className="rounded-lg border border-[var(--border)] bg-[var(--background)] px-2 py-1.5 text-sm text-[var(--foreground)]" disabled={busy} value={units} onChange={event => { const value = Number(event.target.value); setUnits(value); setHistory([]); void read(path, null, value, preview.document.sha256) }}>
          <option value={WIDEST}>{standaloneCopy("As much as one lesson can take")}</option>
          <option value={1}>{standaloneCopy("1 page / paragraph / slide")}</option><option value={5}>{standaloneCopy("5 pages / paragraphs / slides")}</option><option value={10}>{standaloneCopy("10 pages / paragraphs / slides")}</option>
        </select></label>
      <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded bg-[var(--muted)] p-3 text-xs leading-relaxed">{preview.text || standaloneCopy('No text could be extracted from this range.')}</pre>
      <p className="text-xs text-[var(--muted-foreground)]">{standaloneCopy("Press “Use the current reading range” to build the classroom from only what is shown here.")} {preview.truncated || preview.next_cursor ? standaloneCopy("More content follows. Continue browsing before selecting.") : standaloneCopy("End of document.")} {standaloneCopy("The original file stays in its current location.")}</p>
      {preview.warnings?.map((warning, index) => <p key={index} className="text-xs text-[var(--warning-foreground)]">{serviceMessage(warning)}</p>)}
      {preview.status === 'needs_ocr' && <p className="text-sm">{standaloneCopy("The scanned content does not yet have usable OCR. Pages with missing text cannot be used as complete source text for a classroom.")}</p>}
      <div className="flex flex-wrap gap-3">
        <button type="button" className={action} disabled={busy || !history.length} onClick={() => { const previous = history[history.length - 1]; setHistory(history.slice(0, -1)); void read(path, previous, units, preview.document.sha256) }}>{standaloneCopy("Previous section")}</button>
        <button type="button" className={action} disabled={busy || !preview.next_cursor} onClick={() => { setHistory([...history, cursor]); void read(path, preview.next_cursor || null, units, preview.document.sha256) }}>{standaloneCopy("Next section")}</button>
        <button type="button" className={pageActionClass('primary')} disabled={busy || !preview.text?.trim() || preview.status === 'needs_ocr'} onClick={() => void select()}>{standaloneCopy("Use the current reading range")}</button>
      </div>
    </div>}
  </section>
}

/** No workspace is open, so there is no folder to list yet: the learner chooses one here. */
function WorkspaceChoice({ onChoose }: { onChoose?: (id: string) => void }) {
  const { workspaces, error } = useChatWorkspaces()
  const open = workspaces.filter(row => !row.archived && row.status === 'ready')
  return <div className="mt-3 space-y-3 text-sm">
    {error && <p role="alert" className="text-[var(--destructive)]">{error}</p>}
    {open.length > 0 ? <>
      <div className="flex flex-wrap gap-2">{open.map(row => <button key={row.workspace_id} type="button" className={action} onClick={() => onChoose?.(row.workspace_id)}><FolderOpen size={14} aria-hidden="true" />{row.display_name}</button>)}</div>
      <p className="text-xs text-[var(--muted-foreground)]">{standaloneCopy("The page then shows the materials and classrooms of that workspace. What you typed stays.")}</p>
    </> : !error && <p>{standaloneCopy("There is no workspace yet. A workspace is a folder on this computer whose files DeepSteam may read.")}</p>}
    <Link href="/settings/workspace" className="inline-block text-xs underline underline-offset-4">{open.length > 0 ? standaloneCopy("Create another workspace") : standaloneCopy("Create a workspace")}</Link>
  </div>
}
