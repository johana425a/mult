// Turns that due scheduled tasks start on their own (ADR 0041).
//
// The page asks for every other turn itself. The account's event stream
// (`task-board-store`) hears of these and publishes them here; the chat runtime
// shows them. Same shape as `session-events`, for the same reason: the stream
// lives at the shell level, the conversation does not.

export interface ScheduledTurn {
  workspace_id: string
  session_id: string
  turn_id: string
  /** Due, but held back until the learner answers the conversation's question. */
  waiting: boolean
  /** The task's own name. */
  name: string
  /** The conversation's title. */
  title: string
  /** Epoch milliseconds. */
  started_at: number
}

type Listener = (turn: ScheduledTurn) => void
const listeners = new Set<Listener>()
const seen = new Set<string>()

/** Accepts the raw event data. A stream that connects again repeats recent
 *  turns; those from before this page was opened are no news to it. */
export function publishScheduledTurn(data: string): void {
  let turn: ScheduledTurn
  try {
    turn = JSON.parse(data) as ScheduledTurn
  } catch {
    return
  }
  if (!turn?.turn_id || !turn.session_id || seen.has(turn.turn_id)) return
  if (turn.started_at < performance.timeOrigin) return
  seen.add(turn.turn_id)
  listeners.forEach(listener => listener(turn))
}

export function subscribeScheduledTurns(listener: Listener): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}
