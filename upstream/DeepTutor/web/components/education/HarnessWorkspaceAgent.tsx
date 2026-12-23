'use client'

import { calmActionError } from "@/lib/learner-copy";
import { classifyTurnFailure, LearnerFacingError } from "@/lib/learner-failure";
import { standaloneCopy, useStandaloneCopy } from '@/i18n/standalone'
import Link from 'next/link'
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react'
import { Bot, FolderOpen, Loader2, Plus, RefreshCw, Send, ShieldCheck, Square, Terminal, X } from 'lucide-react'
import { FeaturePage, PageHeader, pageActionClass } from '@/components/layout/FeaturePage'
import { canPickWorkspaceDirectory, folderName, openWorkspaceDirectory, pickWorkspaceDirectory } from '@/lib/deepsteam-desktop'
import { inheritedWorkspaceResources, openWorkspaceFolder, saveWorkspace } from '@/lib/workspaces-api'
import { harnessWorkspaceAPI as api, harnessEventImages, harnessEventText, mergeHarnessEvents, type HarnessAccessLevel, type HarnessApproval, type HarnessEvent, type HarnessSession, type HarnessWorkspace } from '@/lib/harness-workspace'
import { deepsteamService, deepsteamServiceFetch } from '@/lib/deepsteam-api'
import { serviceMessage } from '@/lib/service-message'
import { UnifiedModelControl } from '@/components/common/UnifiedModelControl'
import MarkdownRenderer from '@/components/common/MarkdownRenderer'
import { ResolvedModelBadge } from '@/components/common/ResolvedModelBadge'
import { useChatAutoScroll } from '@/hooks/useChatAutoScroll'
import { useSurfaceModelSelection } from '@/hooks/useSurfaceModelSelection'
import { WorkspaceContextMenu } from '@/components/ui/WorkspaceContextMenu'
import { shouldSubmitOnEnter } from '@/lib/composer-keyboard'
import { useImeComposing } from '@/lib/use-ime-composing'
import { Dialog } from '@/shared/ui/Dialog'
import Tooltip from '@/shared/ui/Tooltip'
import { manageWorkspace } from '@/lib/workspace-management'
import { subscribeSessionChanges } from '@/lib/session-events'
import { AccessLevelControl } from './AccessLevelControl'
import { WORKSPACE_AGENT_SOURCE } from './DesktopControls'
import { WorkspaceInteractions } from './DesktopWorkspaceInteractions'
import { TurnFailureLine, StoppedLine } from '@/features/chat/messages/TurnEndLine'
import { useTaskDrafts } from '@/hooks/useTaskDrafts'
import { MAX_WORKSPACE_TASK_CHARS, migratedLocation, selectableWorkspace, workspaceDraftKey, workspaceTaskProblem } from '@/lib/workspace-agent-tasks'

const panel = 'rounded-xl border border-[var(--border)] bg-[var(--card)] p-4'
const input = 'w-full rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-2.5 text-sm outline-none focus:border-[var(--ring)] disabled:opacity-50'
const primary = pageActionClass('primary')
const secondary = pageActionClass('secondary')
const activeStatus = (status: string) => ['running', 'awaiting_approval', 'waiting_approval', 'cancelling'].includes(status)

function WorkspaceImage({ sessionId, attachmentId }: { sessionId: string; attachmentId: string }) {
  useStandaloneCopy()
  const [source, setSource] = useState('')
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    let objectURL = ''
    void deepsteamServiceFetch(`${deepsteamService(3791)}/api/harness/sessions/${encodeURIComponent(sessionId)}/attachments/${encodeURIComponent(attachmentId)}`, { signal: controller.signal, credentials: 'omit', cache: 'no-store' }).then(async response => {
      if (!response.ok) throw new Error('IMAGE_UNAVAILABLE')
      const blob = await response.blob()
      if (!/^image\/(png|jpeg|webp|gif)$/.test(blob.type) || blob.size > 32 * 1024 * 1024) throw new Error('IMAGE_INVALID')
      if (controller.signal.aborted) return
      objectURL = URL.createObjectURL(blob); setSource(objectURL)
    }).catch(() => { if (!controller.signal.aborted) setFailed(true) })
    return () => { controller.abort(); if (objectURL) URL.revokeObjectURL(objectURL) }
  }, [sessionId, attachmentId])
  return source ? <img alt={standaloneCopy("Image read from the workspace")} src={source} className="max-h-96 max-w-full rounded-lg object-contain" /> : <p role="status" className="text-xs text-[var(--muted-foreground)]">{failed ? standaloneCopy("The image is unavailable right now; the original tool record was preserved.") : standaloneCopy("Loading the workspace image...")}</p>
}

/** The learner's own name for a workspace; the built-in one is translated. */
function workspaceTitle(item: { title?: string; name?: string; path: string }): string {
  const title = item.title || item.name || folderName(item.path)
  return title === 'General workspace' ? standaloneCopy(title) : title
}

/** A task that did not finish says why. The next one can be sent at once. */
function TaskEnd({ event }: { event: HarnessEvent }) {
  if (event.outcome === 'aborted') return <StoppedLine />
  if (event.outcome === 'max-tokens') return <TurnFailureLine kind="incomplete" partial />
  if (event.outcome === 'interrupted') return <TurnFailureLine kind="incomplete" />
  if (event.outcome !== 'error') return null
  return <TurnFailureLine kind={classifyTurnFailure({ code: event.error?.code, content: event.error?.message, retryable: event.error?.retryable }).kind} />
}

function EventCard({ event, pending, decision, sessionId }: { event: HarnessEvent; pending?: boolean; decision?: string; sessionId: string }) {
  useStandaloneCopy()
  if (event.approval) return pending ? null : <article className="rounded-lg border border-[var(--border)] p-3 text-xs"><strong>{standaloneCopy("Operation approval record:")} {decision === 'allowed-once' ? standaloneCopy("Allowed once") : decision === 'rejected' ? standaloneCopy("Rejected") : decision === 'cancelled' ? standaloneCopy("Cancelled") : standaloneCopy("Waiting for a result")}</strong><p className="mt-2 break-all">{standaloneCopy("Directory:")} {event.approval.exact_action.cwd}</p><pre className="mt-2 overflow-auto whitespace-pre-wrap break-words">{JSON.stringify(event.approval.exact_action.arguments, null, 2)}</pre></article>
  if (event.type === 'turn/end') return <TaskEnd event={event} />
  const text = harnessEventText(event)
  const images = harnessEventImages(event)
  const tool = Boolean(event.tool_name) || event.type.includes('tool')
  const user = event.type === 'user/message'
  if (!text && !tool && !images.length) return null
  return <article className={`${tool ? 'border border-[var(--border)]' : user ? 'ml-8 bg-[var(--secondary)]' : 'mr-4 bg-[var(--muted)]'} rounded-lg p-3 text-sm`}>
    <p className="mb-1 flex items-center gap-1.5 text-[11px] text-[var(--muted-foreground)]">{tool ? <Terminal size={12} /> : <Bot size={12} />}{tool ? `${event.tool_name || standaloneCopy("Tool")} · ${event.type.includes('result') ? standaloneCopy("Result") : standaloneCopy("Call")}` : user ? standaloneCopy("You") : standaloneCopy("Agent")}{event.is_error ? standaloneCopy(" · Operation incomplete") : ''}</p>
    {event.arguments !== undefined && <details className="mb-2 text-xs"><summary className="cursor-pointer">{standaloneCopy("View tool arguments")}</summary><pre className="mt-2 overflow-auto whitespace-pre-wrap break-words">{JSON.stringify(event.arguments, null, 2)}</pre></details>}
    {images.map(image => <WorkspaceImage key={image.attachmentId} sessionId={sessionId} attachmentId={image.attachmentId} />)}
    {text && (tool
      ? <details className="text-xs" open={event.is_error}><summary className="cursor-pointer">{standaloneCopy("View tool result")}</summary><pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap break-words font-mono leading-6">{text}</pre></details>
      : user
        ? <pre className="whitespace-pre-wrap break-words font-sans leading-7">{text}</pre>
        : <MarkdownRenderer content={text} className="text-sm leading-7" />)}
    {!user && !tool && <ResolvedModelBadge value={event.resolved_model} className="mt-2" />}
  </article>
}

/** A moved folder's history: readable, never sent to. Points at the new location when it is connected. */
function ReadOnlyHistory({ workspace, workspaces, disabled, onOpen }: { workspace: HarnessWorkspace; workspaces: HarnessWorkspace[]; disabled: boolean; onOpen: (id: string) => void }) {
  useStandaloneCopy()
  const next = migratedLocation(workspace, workspaces)
  return <div role="status" className="mb-4 break-all text-sm">
    {standaloneCopy("Read-only history. Open the new location to continue. ")}{workspace.migrated_to}
    {next
      ? <button type="button" className="ml-2 underline" disabled={disabled} onClick={() => onOpen(next.id)}>{standaloneCopy("Open new location")}</button>
      : <p>{standaloneCopy("New location not available. Refresh when it is connected.")}</p>}
  </div>
}

export function HarnessWorkspaceAgent() {
  useStandaloneCopy()
  const [workspaces, setWorkspaces] = useState<HarnessWorkspace[]>([])
  const [workspaceId, setWorkspaceId] = useState('')
  const [sessions, setSessions] = useState<HarnessSession[]>([])
  const [session, setSession] = useState<HarnessSession | null>(null)
  const [events, setEvents] = useState<HarnessEvent[]>([])
  const [approvals, setApprovals] = useState<HarnessApproval[]>([])
  const [path, setPath] = useState('')
  const [name, setName] = useState('')
  const [creating, setCreating] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  // Goes away by itself once the session answers again.
  const [connectionError, setConnectionError] = useState('')
  const [notice, setNotice] = useState('')
  const [management, setManagement] = useState<{ workspace: HarnessWorkspace; mode: 'rename' | 'archive' } | null>(null)
  const [newName, setNewName] = useState('')
  const [managementError, setManagementError] = useState('')
  // The access level the selector has confirmed with the Host; null while it loads or after a failed read.
  const [accessLevel, setAccessLevel] = useState<HarnessAccessLevel | null>(null)
  const [accessSaving, setAccessSaving] = useState(false)
  const [accessRevision, setAccessRevision] = useState(0)
  const sequence = useRef(-1)
  const generation = useRef(0)
  const eventGeneration = useRef(0)
  const preparedSessions = useRef<{ workspaceId: string; sessions: HarnessSession[] } | null>(null)
  const actionPending = useRef(false)
  /** A session is being opened here: sessions that arrive meanwhile do not take its place. */
  const opening = useRef(false)
  const mounted = useRef(false)
  const refreshGeneration = useRef(0)
  const selectedWorkspaceId = useRef(workspaceId)
  selectedWorkspaceId.current = workspaceId
  const selected = workspaces.find(item => item.id === workspaceId && selectableWorkspace(item))
  const readOnly = Boolean(selected?.read_only)
  const activeWorkspaces = workspaces.filter(item => !item.archived)
  const archivedWorkspaces = workspaces.filter(item => item.archived)
  const running = Boolean(session && activeStatus(session.status))
  const [modelSelection, setModelSelection] = useSurfaceModelSelection(`workspace:${session?.id || workspaceId || 'draft'}`, session?.llm_selection)
  const { task: prompt, owner: draftOwner, write: writeDraft } = useTaskDrafts(workspaceId, session?.id)
  const setPrompt = (value: string) => writeDraft(draftOwner, value)
  const { isComposingRef, onCompositionStart, onCompositionEnd } = useImeComposing()
  const taskLength = prompt.trim().length
  const oversized = taskLength > MAX_WORKSPACE_TASK_CHARS

  const refresh = useCallback(async () => {
    const request = ++refreshGeneration.current
    try {
      const list = await api.list()
      if (!mounted.current || refreshGeneration.current !== request) return
      const previous = selectedWorkspaceId.current
      const next = list.workspaces.some(item => item.id === previous && selectableWorkspace(item)) ? previous : list.workspaces.find(item => !item.archived)?.id || ''
      setWorkspaces(list.workspaces)
      if (next !== previous) {
        // An external archive must also invalidate in-flight session/event
        // reads before switching, so a late approval cannot reappear.
        ++generation.current; ++eventGeneration.current
        preparedSessions.current = null; sequence.current = -1
        // Unsent drafts stay with their own sessions.
        setSessions([]); setSession(null); setEvents([]); setApprovals([])
        selectedWorkspaceId.current = next; setWorkspaceId(next)
        setManagement(null)
      }
    } catch (failure) {
      if (mounted.current && refreshGeneration.current === request) throw failure
    }
  }, [])
  useEffect(() => {
    mounted.current = true
    const reload = () => { void refresh().catch(failure => { if (mounted.current) setError(failure.message) }) }
    const unsubscribe = subscribeSessionChanges(reload)
    reload()
    return () => { mounted.current = false; ++refreshGeneration.current; ++generation.current; ++eventGeneration.current; unsubscribe() }
  }, [refresh])
  useEffect(() => {
    const current = ++generation.current
    setSessions([]); setSession(null); setEvents([]); setApprovals([]); sequence.current = -1
    if (!workspaceId) return
    if (preparedSessions.current?.workspaceId === workspaceId) {
      const prepared = preparedSessions.current.sessions
      preparedSessions.current = null
      setSessions(prepared); setSession(prepared[0] || null)
      return
    }
    void api.sessions(workspaceId).then(value => {
      if (!mounted.current || generation.current !== current) return
      setSessions(opened => [...opened.filter(item => !value.sessions.some(known => known.id === item.id)), ...value.sessions])
      setSession(opened => opened ?? (opening.current ? null : value.sessions[0] ?? null))
    }).catch(failure => { if (mounted.current && generation.current === current) setError(failure.message) })
    return () => { if (generation.current === current) ++generation.current }
  }, [workspaceId])
  useEffect(() => {
    const current = ++eventGeneration.current
    sequence.current = -1; setEvents([]); setApprovals([]); setConnectionError('')
    if (!session?.id) return
    let stopped = false
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      try {
        const value = await api.events(session.id, sequence.current)
        if (stopped || eventGeneration.current !== current) return
        setConnectionError('')
        sequence.current = value.next_seq
        setEvents(previous => mergeHarnessEvents(previous, value.events))
        setSession(value.session)
        setApprovals(value.pending_approvals || [])
        timer = setTimeout(poll, activeStatus(value.session.status) || value.pending_approvals?.length ? 900 : 3000)
      } catch (failure) {
        if (!stopped && eventGeneration.current === current) { setConnectionError(calmActionError(failure, "action")); timer = setTimeout(poll, 4000) }
      }
    }
    void poll()
    return () => { stopped = true; clearTimeout(timer) }
  }, [session?.id])

  const { containerRef: transcriptRef, handleScroll: followTranscript } = useChatAutoScroll({
    conversation: session?.id,
    hasMessages: events.length > 0,
    isStreaming: running,
    composerHeight: 0,
    messageCount: events.length,
    lastEventCount: approvals.length,
  })
  const composerRef = useRef<HTMLFormElement>(null)
  /** The session whose task was sent here, and how high its transcript was then. */
  const sentTo = useRef('')
  const transcriptHeight = useRef(0)
  // The transcript pushes the task box down until it has its full height. After
  // a task was sent here, the newest lines and the box stay on the screen.
  useLayoutEffect(() => {
    const height = transcriptRef.current?.clientHeight ?? 0
    const grew = height > transcriptHeight.current
    transcriptHeight.current = height
    if (grew && session && sentTo.current === session.id) composerRef.current?.scrollIntoView({ block: 'nearest' })
  }, [events, approvals, session, transcriptRef])

  const act = async (action: string, work: () => Promise<void>) => {
    if (actionPending.current) return
    actionPending.current = true
    setBusy(action); setError(''); setNotice('')
    try { await work() } catch (failure) { setError(calmActionError(failure, "action")) }
    finally { actionPending.current = false; opening.current = false; setBusy('') }
  }
  const chooseFolder = () => act('folder', async () => { const selectedPath = await pickWorkspaceDirectory(); if (selectedPath) { setPath(selectedPath); if (!name.trim()) setName(folderName(selectedPath)); setCreating(true) } })
  const registerFolder = async (directory: string, title: string) => {
    // Native learning and Harness use one canonical, existing directory.
    const native = await saveWorkspace({ name: title, path: directory, resources: inheritedWorkspaceResources() })
    try {
      return native.harness_workspace_id
        ? { id: native.harness_workspace_id, path: native.path }
        : (await api.create(native.path, native.display_name)).workspace
    } catch (failure) {
      throw new Error(`The learning workspace is registered at ${native.path}; Agent registration did not finish. Retry with the same folder. ${failure instanceof Error ? failure.message : ''}`)
    }
  }
  const openFolder = () => act('open-folder', async () => {
    const directory = await pickWorkspaceDirectory()
    if (!directory) return
    const native = await openWorkspaceFolder(directory)
    if (!native.harness_workspace_id) throw new Error(`The agent workspace could not be loaded. Retry: ${native.path}`)
    const registered = { id: native.harness_workspace_id, path: native.path }
    const list = await api.list()
    if (!list.workspaces.some(item => item.id === registered.id)) throw new Error(`The folder is registered, but the workspace could not be loaded. Retry: ${registered.path}`)
    if (list.workspaces.find(item => item.id === registered.id)?.archived) {
      const restored = await manageWorkspace(registered.id, { archived: false })
      if (restored.workspace.archived) throw new LearnerFacingError(standaloneCopy("The workspace has not been restored. Retry under Removed workspaces."))
      list.workspaces = list.workspaces.map(item => item.id === registered.id ? { ...item, archived: restored.workspace.archived, title: restored.workspace.title || restored.workspace.name, path: restored.workspace.path } : item)
    }
    const history = await api.sessions(registered.id)
    const restored = history.sessions.length ? history.sessions : [(await api.newSession(registered.id)).session]
    // Commit only after registration and a real session are ready. Cancelling or
    // failing the operation leaves the previously active workspace untouched.
    ++generation.current; ++refreshGeneration.current
    setWorkspaces(list.workspaces)
    if (workspaceId === registered.id) {
      preparedSessions.current = null
      setSessions(restored); setSession(restored[0])
    } else {
      preparedSessions.current = { workspaceId: registered.id, sessions: restored }
      ++eventGeneration.current
      setWorkspaceId(registered.id)
    }
    setCreating(false); setPath(''); setName('')
    setNotice(standaloneCopy('Opened folder: {{path}}', { path: registered.path }))
  })
  const create = (event: FormEvent) => {
    event.preventDefault()
    void act('create', async () => {
      if (!path.trim()) throw new LearnerFacingError(standaloneCopy("Select an existing local folder first."))
      const result = await registerFolder(path.trim(), name.trim() || folderName(path))
      await refresh(); setWorkspaceId(result.id); setCreating(false); setPath(''); setName('')
      setNotice(standaloneCopy('Using folder: {{path}}', { path: result.path }))
    })
  }
  const openSession = async (workspace: string) => {
    const { session: opened } = await api.newSession(workspace)
    if (!mounted.current || selectedWorkspaceId.current !== workspace) return null
    // What was typed before there was a session goes along to the first one.
    if (!session) { writeDraft(workspaceDraftKey(workspace, opened.id), prompt); writeDraft(draftOwner, '') }
    setSessions(previous => [opened, ...previous]); setSession(opened)
    return opened
  }
  const startSession = () => act('session', async () => {
    opening.current = true
    if (selected && !selected.read_only) await openSession(selected.id)
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!selected || selected.read_only || busy || !prompt.trim() || running) return
    const workspace = workspaceId, text = prompt.trim(), level = accessLevel
    void act('turn', async () => {
      opening.current = !session
      // The draft stays in the composer whenever the task is not admitted.
      const problem = workspaceTaskProblem({ accessSaving, accessLevel: level, text })
      if (problem === 'access' || !level) throw new LearnerFacingError(standaloneCopy("Wait for access settings to load."))
      if (problem === 'length') throw new LearnerFacingError(standaloneCopy("Split the task into shorter messages."))
      // Another window may have changed the shared level; never send a level the learner did not see.
      const current = (await api.access()).default_access
      if (!mounted.current || selectedWorkspaceId.current !== workspace) return
      if (current !== level) {
        setAccessLevel(null); setAccessRevision(value => value + 1)
        throw new LearnerFacingError(standaloneCopy("Access changed in another window. Check the updated setting before sending again."))
      }
      const sessionId = (session ?? await openSession(workspace))?.id
      if (!sessionId) return
      const value = await api.turn(sessionId, text, modelSelection, level)
      if (!mounted.current) return
      sentTo.current = sessionId
      writeDraft(workspaceDraftKey(workspace, sessionId), '')
      setSessions(previous => previous.map(item => item.id === sessionId && !item.title ? { ...item, title: text } : item))
      if (selectedWorkspaceId.current !== workspace) return
      setSession(previous => previous?.id === sessionId ? { ...previous, status: value.status, run_id: value.run_id, access_level: value.access_level ?? level, llm_selection: modelSelection, resolved_model: value.resolved_model } : previous)
    })
  }
  const decide = (approval: HarnessApproval, decision: 'allow' | 'deny') => act(`approval-${approval.id}`, async () => {
    if (approval.session_id !== session?.id) return
    await api.approve(approval, decision)
    setApprovals(previous => previous.filter(item => item.id !== approval.id))
  })
  const beginManagement = (workspace: HarnessWorkspace, mode: 'rename' | 'archive') => {
    if (busy) return
    if (mode === 'archive' && workspace.id === workspaceId && running) {
      setError(standaloneCopy("A task is running in this workspace. Stop it before removing the workspace."))
      return
    }
    setManagement({ workspace, mode }); setNewName(workspace.title || folderName(workspace.path)); setManagementError('')
  }
  const submitManagement = () => act('manage', async () => {
    if (!management) return
    const { workspace, mode } = management
    if (mode === 'rename' && !newName.trim()) { setManagementError(standaloneCopy("Enter a workspace name.")); return }
    if (mode === 'archive' && workspace.id === workspaceId && running) { setManagementError(standaloneCopy("The task is still running. Stop it first.")); return }
    try {
      const result = await manageWorkspace(workspace.id, mode === 'rename' ? { name: newName.trim() } : { archived: true })
      const updated = { ...workspace, title: result.workspace.title || result.workspace.name, path: result.workspace.path, archived: result.workspace.archived }
      setWorkspaces(previous => previous.map(item => item.id === workspace.id ? updated : item))
      if (updated.archived && workspace.id === workspaceId) {
        ++generation.current; ++eventGeneration.current; preparedSessions.current = null; sequence.current = -1
        setSessions([]); setSession(null); setEvents([]); setApprovals([])
        setWorkspaceId(workspaces.find(item => item.id !== workspace.id && !item.archived)?.id || '')
      }
      setManagement(null)
      setNotice(mode === 'rename' ? standaloneCopy('Workspace renamed: {{name}}', { name: updated.title }) : standaloneCopy('Workspace moved to Removed workspaces. Files and sessions were preserved; you can restore it anytime.'))
    } catch (failure) {
      setManagementError(calmActionError(failure, "save"))
    }
  })
  const restoreWorkspace = (workspace: HarnessWorkspace) => act('restore', async () => {
    const result = await manageWorkspace(workspace.id, { archived: false })
    setWorkspaces(previous => previous.map(item => item.id === workspace.id ? { ...item, title: result.workspace.title || result.workspace.name, path: result.workspace.path, archived: result.workspace.archived } : item))
    setNotice(standaloneCopy('Workspace restored: {{name}}', { name: workspaceTitle(result.workspace) }))
  })

  return <FeaturePage>
    <PageHeader title={standaloneCopy("Workspace agent")} description={standaloneCopy("Select a local folder for the agent to read, search and process files. Sessions and tool execution records are saved.")} action={<><button className={secondary} disabled={Boolean(busy)} onClick={() => void act('refresh', refresh)}><RefreshCw size={14} />{standaloneCopy("Refresh")}</button><Link className={secondary} href="/settings/workspace">{standaloneCopy("Learning workspace")}</Link></>} />
    <div className={`${panel} ds-rise mb-5 flex flex-wrap items-start justify-between gap-4`}><UnifiedModelControl value={modelSelection} onChange={setModelSelection} surface="workspace" placement="bottom" label={standaloneCopy("Model for this session")} disabled={Boolean(busy)} /><AccessLevelControl key={accessRevision} disabled={Boolean(busy) || running} onChange={setAccessLevel} onSaving={setAccessSaving} sessionId={session?.id} /><Link href="/settings" className="text-xs underline">{standaloneCopy("Full model and API settings")}</Link></div>
    {(error || connectionError) && <p role="alert" className="mb-4 rounded-lg border border-[var(--destructive)]/30 p-3 text-sm">{serviceMessage(error || connectionError)}</p>}
    {notice && <p role="status" className="mb-4 break-all text-xs text-[var(--muted-foreground)]">{notice}</p>}
    <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-5 lg:grid-cols-[250px_minmax(0,1fr)]">
      {/* One column: the conversation comes first once a folder is chosen. */}
      <aside className={`min-w-0 space-y-4 ${selected ? 'max-lg:order-last' : ''}`}>
        <section className={panel}>
          <h2 className="mb-3 text-sm font-semibold">{standaloneCopy("Folder workspaces")}</h2>
          {canPickWorkspaceDirectory() && <button className={`${primary} w-full justify-center`} disabled={Boolean(busy) || running} onClick={() => void openFolder()}>{busy === 'open-folder' ? <Loader2 className="animate-spin" size={14} /> : <FolderOpen size={14} />}{standaloneCopy("Open folder")}</button>}
          <button className={`${secondary} mt-2`} disabled={Boolean(busy) || running} onClick={() => canPickWorkspaceDirectory() ? void chooseFolder() : setCreating(true)}><Plus size={14} />{standaloneCopy("Create from a folder")}</button>
          {creating && <form data-anim="fold" onSubmit={create} className="mt-4 space-y-3">
            <label className="block text-xs">{standaloneCopy("Workspace name")}<input className={`${input} mt-1`} value={name} onChange={event => setName(event.target.value)} maxLength={100} /></label>
            <label className="block text-xs">{standaloneCopy("Existing folder path")}<input required className={`${input} mt-1 font-mono text-xs`} value={path} onChange={event => setPath(event.target.value)} placeholder={standaloneCopy("Enter the full local folder path")} /></label>
            {canPickWorkspaceDirectory() && <button type="button" className="text-xs underline" disabled={Boolean(busy)} onClick={() => void chooseFolder()}>{standaloneCopy("Choose another folder")}</button>}
            <p className="break-all text-[11px] text-[var(--muted-foreground)]">{path || standaloneCopy("Uses the original folder without automatically moving or copying files.")}</p>
            <div className="flex gap-2"><button className={primary} disabled={Boolean(busy) || !path.trim()} type="submit">{standaloneCopy("Create")} </button><button className={secondary} type="button" onClick={() => setCreating(false)}>{standaloneCopy("Cancel")}</button></div>
          </form>}
          <div className="mt-4 space-y-1">{activeWorkspaces.map(item => <WorkspaceContextMenu key={item.id} label={standaloneCopy('Workspace actions: {{name}}', { name: workspaceTitle(item) })} disabled={Boolean(busy)} items={[
            { id: 'rename', label: standaloneCopy('Rename'), onSelect: () => beginManagement(item, 'rename') },
            { id: 'open', label: standaloneCopy("Show in folder"), disabled: !canPickWorkspaceDirectory(), onSelect: () => void act('explorer', async () => { if (!(await openWorkspaceDirectory(item.path, item.id))) setNotice(standaloneCopy("Opening was cancelled.")) }) },
            { id: 'archive', label: standaloneCopy("Remove"), danger: true, onSelect: () => beginManagement(item, 'archive') },
          ]}><button disabled={running || Boolean(busy)} onClick={() => setWorkspaceId(item.id)} className={`w-full rounded-lg p-2 pr-9 text-left text-xs ${item.id === workspaceId ? 'bg-[var(--accent)]' : 'hover:bg-[var(--muted)]'}`}><strong className="block">{workspaceTitle(item)}</strong><Tooltip label={item.path} as="span" side="right" className="mt-1 max-w-full"><span className="min-w-0 truncate text-[10px] text-[var(--muted-foreground)]">{item.path}</span></Tooltip></button></WorkspaceContextMenu>)}</div>
          {archivedWorkspaces.length > 0 && <details className="mt-4 border-t border-[var(--border)] pt-3"><summary className="cursor-pointer text-xs text-[var(--muted-foreground)]">{standaloneCopy("Workspace history (")}{archivedWorkspaces.length})</summary><div className="mt-2 space-y-2">{archivedWorkspaces.map(item => <div key={item.id} className="rounded-lg bg-[var(--muted)] p-2 text-xs"><strong className="block">{workspaceTitle(item)}</strong><p className="mt-1 break-all text-[10px] text-[var(--muted-foreground)]">{item.path}</p>{item.read_only
            ? <div className="mt-2 break-all"><p>{standaloneCopy("Moved to ")}{item.migrated_to || ''}</p><button type="button" className="mt-2 underline" disabled={Boolean(busy) || running} onClick={() => setWorkspaceId(item.id)}>{standaloneCopy("View previous sessions")}</button></div>
            : <button className="mt-2 underline underline-offset-4" disabled={Boolean(busy)} onClick={() => void restoreWorkspace(item)}>{standaloneCopy("Restore workspace")}</button>}</div>)}</div></details>}
        </section>
        {selected && <section className={panel}><div className="mb-3 flex items-center justify-between"><h2 className="text-sm font-semibold">{standaloneCopy("Saved sessions")}</h2><button aria-label={standaloneCopy("New agent session")} className={secondary} disabled={Boolean(busy) || running || readOnly} onClick={() => void startSession()}><Plus size={14} /></button></div><div className="space-y-1">{sessions.map((item, index) => <Tooltip key={item.id} label={item.title || ''} as="div" side="right"><button disabled={Boolean(busy) || running} onClick={() => setSession(item)} className={`block w-full truncate rounded-lg p-2 text-left text-xs ${session?.id === item.id ? 'bg-[var(--accent)]' : 'hover:bg-[var(--muted)]'}`}>{item.title || standaloneCopy('Session {{number}}', { number: sessions.length - index })}</button></Tooltip>)}</div></section>}
      </aside>
      <section className={`${panel} min-w-0`}>
        <h2 className="flex items-center gap-2 text-sm font-semibold"><Bot size={18} />{selected ? workspaceTitle(selected) : standaloneCopy("Select a folder first")}</h2>
        {selected && <><p className="mt-2 break-all font-mono text-xs text-[var(--muted-foreground)]">{standaloneCopy("Workspace location:")} {session?.cwd || selected.path}{session?.access_level === 'full' ? standaloneCopy(" · last task used full computer access") : ''}</p>{!readOnly && canPickWorkspaceDirectory() && <button className={`${secondary} mt-2`} disabled={Boolean(busy)} onClick={() => void act('explorer', async () => { if (!(await openWorkspaceDirectory(session?.cwd || selected.path, selected.id))) setNotice(standaloneCopy("Opening was cancelled.")) })}><FolderOpen size={13} />{standaloneCopy("Show in folder")}</button>}</>}
        <div ref={transcriptRef} onScroll={followTranscript} data-chat-scroll-root="true" className="my-5 max-h-[56vh] min-h-48 space-y-3 overflow-y-auto" aria-live="polite" aria-relevant="additions text">
          {events.map(event => <EventCard key={event.seq} event={event} sessionId={session?.id || ''} pending={Boolean(event.approval && approvals.some(item => item.id === event.approval!.id))} decision={event.approval ? events.findLast(item => item.approval_id === event.approval!.id && item.type === 'approval/decided')?.outcome : undefined} />)}
          {!events.length && <div className="py-8 text-sm leading-relaxed text-[var(--muted-foreground)]"><p>{!selected ? standaloneCopy("Open a local folder to start working there.") : standaloneCopy("Ask the agent to work with files or run commands. Check the selected access level before sending.")}</p>{!selected && canPickWorkspaceDirectory() && <button className={`${primary} mt-4`} disabled={Boolean(busy)} onClick={() => void openFolder()}><FolderOpen size={14} />{standaloneCopy("Open folder")}</button>}</div>}
          {running && <p role="status" className="flex items-center gap-2 text-xs text-[var(--muted-foreground)]"><Loader2 className="animate-spin" size={13} />{approvals.length ? standaloneCopy("Waiting for you to confirm the operation below.") : standaloneCopy("Working; files and tool results will appear as they become available.")}</p>}
        </div>
        {!readOnly && approvals.map(approval => <article key={approval.id} className="mb-4 rounded-xl border border-[var(--warning-foreground)]/30 p-4" aria-label={standaloneCopy("Operation awaiting approval")}><h3 className="flex items-center gap-2 text-sm font-semibold"><ShieldCheck size={16} />{approval.tool_name} {standaloneCopy("requests execution")}</h3><p className="my-2 break-all text-xs">{standaloneCopy("Directory:")} {approval.exact_action.cwd}</p><pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-[var(--muted)] p-3 text-xs">{JSON.stringify(approval.exact_action.arguments, null, 2)}</pre>{approval.warning && <p className="mt-2 text-xs leading-relaxed">{approval.warning}</p>}<div className="mt-3 flex flex-wrap gap-2"><button className={primary} disabled={Boolean(busy)} onClick={() => void decide(approval, 'allow')}>{standaloneCopy("Allow once")}</button><button className={secondary} disabled={Boolean(busy)} onClick={() => void decide(approval, 'deny')}><X size={13} />{standaloneCopy("Deny")}</button></div></article>)}
        {readOnly && selected ? <ReadOnlyHistory workspace={selected} workspaces={workspaces} disabled={Boolean(busy) || running} onOpen={setWorkspaceId} />
          : session && <WorkspaceInteractions key={session.id} sessionId={session.id} running={running} busy={Boolean(busy)} />}
        {oversized && <p role="alert" className="my-2 text-xs text-[var(--destructive)]">{taskLength}{standaloneCopy(" / 24,000. Split the task or attach a file.")}</p>}
        <form ref={composerRef} data-deepsteam-source={WORKSPACE_AGENT_SOURCE} onSubmit={submit} className="flex items-end gap-2"><label htmlFor="workspace-agent-prompt" className="sr-only">{standaloneCopy("Workspace task")}</label><textarea id="workspace-agent-prompt" className={`${input} min-h-24 resize-y`} value={prompt} onChange={event => setPrompt(event.target.value)} onCompositionStart={onCompositionStart} onCompositionEnd={onCompositionEnd} onKeyDown={event => { if (!shouldSubmitOnEnter(event, isComposingRef.current)) return; event.preventDefault(); event.currentTarget.form?.requestSubmit() }} aria-invalid={oversized} placeholder={standaloneCopy("Tell the agent what to do in this folder")} disabled={!selected || readOnly || Boolean(busy) || running} /><button type="submit" className={primary} disabled={!selected || readOnly || !prompt.trim() || Boolean(busy) || running || accessSaving || !accessLevel || oversized} aria-label={standaloneCopy("Send workspace task")}><Send size={16} /></button>{running && <button type="button" className={`${secondary} shrink-0 whitespace-nowrap`} disabled={Boolean(busy) || !session?.run_id || readOnly} onClick={() => void act('cancel', async () => { if (session?.run_id && !readOnly) { await api.cancel(session.id, session.run_id); setNotice(standaloneCopy("Cancellation requested. Waiting for the tool to finish.")) } })}><Square size={13} />{standaloneCopy("Stop")}</button>}</form>
        <p className="mt-3 text-[11px] leading-relaxed text-[var(--muted-foreground)]">{standaloneCopy("Commands run with your user permissions. Full computer access can run them without another prompt. Screen, mouse and keyboard access requires separate confirmation.")}</p>
      </section>
    </div>
    <Dialog open={Boolean(management)} title={management?.mode === 'rename' ? standaloneCopy("Rename workspace") : standaloneCopy("Remove workspace")} onClose={() => setManagement(null)} size="sm" busy={busy === 'manage'} alert={management?.mode === 'archive'} closeLabel={standaloneCopy("Close")} footer={<><button data-autofocus={management?.mode === 'archive' || undefined} className={secondary} disabled={busy === 'manage'} onClick={() => setManagement(null)}>{standaloneCopy("Cancel")}</button><button className={primary} disabled={busy === 'manage' || (management?.mode === 'rename' && !newName.trim())} onClick={() => void submitManagement()}>{busy === 'manage' ? standaloneCopy("Saving...") : management?.mode === 'rename' ? standaloneCopy("Save name") : standaloneCopy("Remove workspace")}</button></>}>
      {management && <><p className="mb-3 break-all text-xs text-[var(--muted-foreground)]">{management.workspace.path}</p>{management.mode === 'rename' ? <form onSubmit={event => { event.preventDefault(); void submitManagement() }}><label className="text-sm">{standaloneCopy("New workspace name")}<input data-autofocus aria-label={standaloneCopy("New workspace name")} className={`${input} mt-2`} maxLength={100} value={newName} onChange={event => setNewName(event.target.value)} disabled={busy === 'manage'} /></label></form> : <p className="text-sm leading-relaxed">{standaloneCopy("The workspace will move to Removed workspaces. Folders, learning records and agent sessions are preserved and can be restored anytime.")}</p>}{managementError && <p role="alert" className="mt-3 text-sm text-[var(--destructive)]">{managementError}</p>}</>}
    </Dialog>
  </FeaturePage>
}
