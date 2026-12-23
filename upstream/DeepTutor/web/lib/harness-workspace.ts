import { deepsteamJSON, deepsteamRequest } from './deepsteam-api'
import type { LLMSelection } from '@/features/chat/model/protocol'
import type { ResolvedModel } from './resolved-model'

export interface HarnessWorkspace {
  id: string; path: string; title: string; created_at: string; updated_at: string; session_ids: string[]; archived?: boolean
  /** Learning workspace this agent workspace belongs to. */
  native_workspace_id?: string | null
  /** A workspace whose folder moved: its history stays readable, new tasks go to the new location. */
  status?: string; read_only?: boolean; migrated_to?: string; migrated_workspace_id?: string | null
}
export type HarnessAccessLevel = 'workspace' | 'full'
export interface HarnessAccess { default_access: HarnessAccessLevel; levels: HarnessAccessLevel[]; locked?: boolean }
export interface HarnessSession { id: string; workspace_id: string; status: string; cwd: string; title?: string; llm_selection?: LLMSelection | null; resolved_model?: ResolvedModel; access_level?: HarnessAccessLevel; run_id?: string | null }
export interface HarnessApproval {
  id: string; session_id: string; tool_name: string
  exact_action: { name: string; arguments: unknown; cwd: string }
  status: string; warning?: string
}
export interface HarnessEvent {
  resolved_model?: ResolvedModel
  seq: number; type: string; timestamp: string; text?: string; tool_name?: string
  arguments?: unknown; content?: unknown; is_error?: boolean; approval?: HarnessApproval; approval_id?: string; outcome?: string
  /** Why a task ended with the outcome `error`. */
  error?: { code?: string; message?: string; retryable?: boolean }
}
export interface WorkspaceEvents { session: HarnessSession; events: HarnessEvent[]; next_seq: number; pending_approvals: HarnessApproval[] }

export function mergeHarnessEvents(previous: HarnessEvent[], incoming: HarnessEvent[]): HarnessEvent[] {
  const events = new Map(previous.map(event => [event.seq, event]))
  for (const event of incoming) if (Number.isInteger(event.seq) && event.seq >= 0) events.set(event.seq, event)
  return [...events.values()].sort((a, b) => a.seq - b.seq)
}

export function harnessEventText(event: HarnessEvent): string {
  if (typeof event.text === 'string') return event.text
  if (typeof event.content === 'string') return event.content
  if (Array.isArray(event.content)) return event.content.filter(block => block?.type === 'text' && typeof block.text === 'string').map(block => block.text).join('\n')
  return event.content === undefined ? '' : JSON.stringify(event.content, null, 2)
}

export interface HarnessImage { attachmentId: string; mediaType: string }
export function harnessEventImages(event: HarnessEvent): HarnessImage[] {
  const blocks = Array.isArray(event.content) ? event.content : [event.content]
  return blocks.flatMap(block => {
    const image = block && typeof block === 'object' ? block as { type?: string; attachment?: HarnessImage } : null
    return image?.type === 'image' && typeof image.attachment?.attachmentId === 'string'
      && /^image\/(png|jpeg|webp|gif)$/.test(image.attachment.mediaType) ? [image.attachment] : []
  })
}

export const harnessWorkspaceAPI = {
  access: () => deepsteamRequest<HarnessAccess>('/harness/workspace-access'),
  setAccess: (level: HarnessAccessLevel) => deepsteamRequest<HarnessAccess>('/harness/workspace-access', deepsteamJSON({ default_access: level })),
  list: () => deepsteamRequest<{ workspaces: HarnessWorkspace[] }>('/harness/workspaces'),
  create: (path: string, name: string) => deepsteamRequest<{ workspace: HarnessWorkspace }>('/harness/workspaces', deepsteamJSON({ path, name })),
  sessions: (id: string) => deepsteamRequest<{ sessions: HarnessSession[] }>(`/harness/workspaces/${encodeURIComponent(id)}/sessions`),
  newSession: (id: string) => deepsteamRequest<{ session: HarnessSession }>(`/harness/workspaces/${encodeURIComponent(id)}/sessions`, deepsteamJSON({})),
  events: (id: string, after: number) => deepsteamRequest<WorkspaceEvents>(`/harness/sessions/${encodeURIComponent(id)}/events?after_seq=${after}`),
  /** `accessLevel` is the level the learner saw confirmed when sending; the Host never widens it. */
  turn: (id: string, text: string, llmSelection: LLMSelection | null = null, accessLevel?: HarnessAccessLevel) => deepsteamRequest<{ run_id: string; session_id: string; status: string; resolved_model?: ResolvedModel; access_level?: HarnessAccessLevel }>(`/harness/sessions/${encodeURIComponent(id)}/turn`, deepsteamJSON(accessLevel ? { text, llm_selection: llmSelection, access_level: accessLevel } : { text, llm_selection: llmSelection })),
  /** Stops only the named run, so a Stop pressed late cannot end the next task. */
  cancel: (id: string, runId?: string | null) => deepsteamRequest<{ cancelled: boolean }>(`/harness/sessions/${encodeURIComponent(id)}/cancel`, deepsteamJSON(runId ? { run_id: runId } : {})),
  approve: (approval: HarnessApproval, decision: 'allow' | 'deny') => deepsteamRequest<{ accepted: boolean }>(`/harness/approvals/${encodeURIComponent(approval.id)}`, deepsteamJSON({ session_id: approval.session_id, decision })),
}
