'use client'

import { useSyncExternalStore } from 'react'
import {
  getTaskBoard,
  normalizeTaskBoard,
  subscribeTaskBoardChanges,
  taskBoardUrl,
  type TaskBoard,
} from './task-board-api'
import { publishScheduledTurn } from './scheduled-turns'

interface State {
  board: TaskBoard | null
  error: boolean
}
/** The server says something at least every 5 seconds. */
const STREAM_SILENCE_MS = 16_000
const empty: State = { board: null, error: false }
let state = empty
const listeners = new Set<() => void>()
let generation = 0
let refreshing: Promise<void> | undefined
let owners = 0
let stop: (() => void) | undefined

function accept(board: TaskBoard) {
  // A delayed GET or mutation must not roll back a newer streamed snapshot.
  if (state.board && board.revision < state.board.revision) return
  state = { board: normalizeTaskBoard(board), error: false }
  listeners.forEach(listener => listener())
}
export async function refreshTaskBoard() {
  if (refreshing) return refreshing
  const currentGeneration = generation
  refreshing = (async () => {
    try {
      const board = await getTaskBoard()
      if (generation === currentGeneration) accept(board)
    } catch {
      if (generation === currentGeneration) {
        state = { ...state, error: true }
        listeners.forEach(listener => listener())
      }
    } finally {
      if (generation === currentGeneration) refreshing = undefined
    }
  })()
  return refreshing
}

/** One account-level connection, owned by the workspace shell, outside its scope reset. */
export function startTaskBoardSync() {
  if (++owners === 1) {
    const unsubscribe = subscribeTaskBoardChanges(accept)
    void refreshTaskBoard()
    let source: EventSource | null = null
    let heard = Date.now()
    let fallback: ReturnType<typeof setInterval> | undefined
    const startFallback = () => {
      fallback ??= setInterval(() => {
        if (!document.hidden) void refreshTaskBoard()
      }, 3000)
    }
    const open = () => {
      const stream = new EventSource(taskBoardUrl('/events'), { withCredentials: true })
      source = stream
      heard = Date.now()
      stream.addEventListener('alive', () => {
        heard = Date.now()
      })
      stream.onmessage = event => {
        heard = Date.now()
        try {
          accept(JSON.parse(event.data))
        } catch {
          void refreshTaskBoard()
        }
      }
      stream.addEventListener('scheduled-turn', event =>
        publishScheduledTurn((event as MessageEvent<string>).data)
      )
      stream.onerror = startFallback
      stream.onopen = () => {
        clearInterval(fallback)
        fallback = undefined
      }
    }
    // A stream can be dead without an error. When the backend restarts, the web
    // server in between keeps the page's connection open and silent, and an
    // error answer makes the browser give up for good. So silence decides.
    let watch: ReturnType<typeof setInterval> | undefined
    // A browser may keep a page that is left, for the way back, and the page's
    // connection with it. It allows only six to one address, so after six pages
    // the next one would not open until the first is given up, a minute later.
    const leave = () => source?.close()
    const back = (event: PageTransitionEvent) => {
      if (event.persisted) open()
    }
    if (typeof EventSource !== 'undefined') {
      window.addEventListener('pagehide', leave)
      window.addEventListener('pageshow', back)
      open()
      watch = setInterval(() => {
        if (Date.now() - heard < STREAM_SILENCE_MS) return
        source?.close()
        open()
      }, 5000)
    } else startFallback()
    const focus = () => {
      if (!document.hidden) void refreshTaskBoard()
    }
    window.addEventListener('focus', focus)
    document.addEventListener('visibilitychange', focus)
    stop = () => {
      unsubscribe()
      clearInterval(watch)
      source?.close()
      clearInterval(fallback)
      window.removeEventListener('pagehide', leave)
      window.removeEventListener('pageshow', back)
      window.removeEventListener('focus', focus)
      document.removeEventListener('visibilitychange', focus)
    }
  }
  return () => {
    if (--owners === 0) {
      stop?.()
      stop = undefined
      state = empty
      generation++
      refreshing = undefined
    }
  }
}
function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}
export function useTaskBoard() {
  return useSyncExternalStore(
    subscribe,
    () => state,
    () => empty
  )
}
