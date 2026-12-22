import { apiFetch, apiUrl } from '@/lib/api'

/** One due review. An objective carries its saved wrong questions (ADR 0019). */
export interface TodayObjectiveReview {
  kind: 'objective'
  path_id: string
  path_name: string
  objective_id: string
  objective_name: string
  module_name: string
  due_at: number
  forgetting_risk: number
  mastery: number
  question_count: number
  question_ids: number[]
  content_workspace_id: string
  content_workspace_name: string
}

/** Due questions that belong to no objective, grouped per workspace. */
export interface TodayQuestionReview {
  kind: 'questions'
  question_count: number
  question_ids: number[]
  due_at: number
  forgetting_risk: number
  mistakes: number
  preview: string
  content_workspace_id: string
  content_workspace_name: string
}

export type TodayReview = TodayObjectiveReview | TodayQuestionReview

export interface TodayLearnNext {
  path_id: string
  path_name: string
  objective_id: string
  objective_name: string
  module_name: string
  action: string
  mastered: number
  total: number
  updated_at: number
  content_workspace_id: string
  content_workspace_name: string
}

export interface TodayMistake {
  entry_id: number
  question: string
  source: string
  answered_in: string
  material_title: string
  result: 'incorrect' | 'partial'
  occurred_at: number
  path_id: string
  objective_id: string
  content_workspace_id: string
  content_workspace_name: string
}

export interface TodayPlan {
  generated_at: number
  day_start: number
  day_end: number
  timezone: string
  reviews: TodayReview[]
  learn_next: TodayLearnNext[]
  recent_mistakes: TodayMistake[]
  answered_today: number
  unavailable_workspaces: string[]
}

export function localTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
}

/** Today's plan across every workspace. Read-only. */
export async function getToday(init?: RequestInit): Promise<TodayPlan> {
  const query = new URLSearchParams({ timezone: localTimeZone() })
  const response = await apiFetch(apiUrl(`/api/dashboard/today?${query}`), {
    cache: 'no-store',
    ...init,
  })
  if (!response.ok) throw new Error(`Today unavailable: ${response.status}`)
  return response.json() as Promise<TodayPlan>
}
