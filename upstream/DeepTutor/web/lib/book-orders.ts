import i18n from 'i18next'
import { fetchAuthStatus } from '@/lib/auth'
import { bookApi, type BookWsEvent, type CreateBookPayload } from '@/lib/book-api'
import { LearnerFacingError } from '@/lib/learner-failure'
import { followMaterials, hasFiles, isUnusable, type MaterialProgress } from '@/lib/materials'
import { randomUuid } from '@/lib/random-uuid'
import { browserStorage } from '@/shared/storage'

/**
 * Books that were asked for and have no proposal yet.
 *
 * A book is planned from all of its files, so they are read to their end
 * first. A scanned textbook takes a quarter of an hour for that. It goes on
 * here, outside of any page: the learner can do something else meanwhile.
 */
export interface BookOrder {
  id: string
  workspaceId: string
  payload: CreateBookPayload
  /** `failed` stays in the list until the learner decides what to do with it. */
  state: 'reading' | 'planning' | 'failed'
  /** How far each of the files has been read, in the order of `filesOf`. */
  progress: readonly MaterialProgress[]
  error: unknown
}

export type MadeBook = Awaited<ReturnType<typeof bookApi.create>>

let orders: readonly BookOrder[] = []
const readings = new Map<string, AbortController>()
const listeners = new Set<() => void>()

function publish(next: readonly BookOrder[]) {
  orders = next
  listeners.forEach(tell => tell())
  void keep()
}

function change(id: string, patch: Partial<BookOrder>) {
  publish(orders.map(order => (order.id === id ? { ...order, ...patch } : order)))
}

export const bookOrders = () => orders

export function subscribeBookOrders(tell: () => void): () => void {
  listeners.add(tell)
  return () => {
    listeners.delete(tell)
  }
}

export function filesOf(order: BookOrder) {
  return (order.payload.source_refs ?? []).filter(hasFiles)
}

/** Ask for a book. `made` is `null` when the order was dropped while its files were read. */
export function orderBook(
  payload: CreateBookPayload,
  workspaceId: string,
  onEvent?: (event: BookWsEvent) => void
): { id: string; made: Promise<MadeBook | null> } {
  const order: BookOrder = {
    id: randomUuid(), workspaceId, payload, state: 'reading', progress: [], error: null,
  }
  publish([...orders, order])
  return { id: order.id, made: fulfil(order, onEvent) }
}

export function retryBookOrder(id: string): Promise<MadeBook | null> {
  const order = orders.find(row => row.id === id)
  if (!order || order.state !== 'failed') return Promise.resolve(null)
  change(id, { state: 'reading', error: null })
  return fulfil(order)
}

/** Stops the waiting, not the reading: what was read is kept for the next time. */
export function dropBookOrder(id: string) {
  readings.get(id)?.abort()
  publish(orders.filter(order => order.id !== id))
}

async function fulfil(
  order: BookOrder,
  onEvent?: (event: BookWsEvent) => void
): Promise<MadeBook | null> {
  const dropped = new AbortController()
  readings.set(order.id, dropped)
  try {
    await readFiles(order, dropped.signal)
    change(order.id, { state: 'planning' })
    const made = await bookApi.create(order.payload, onEvent, order.workspaceId)
    dropBookOrder(order.id)
    return made
  } catch (error) {
    if (dropped.signal.aborted) return null
    change(order.id, { state: 'failed', error })
    throw error
  } finally {
    readings.delete(order.id)
  }
}

async function readFiles(order: BookOrder, signal: AbortSignal) {
  const files = filesOf(order)
  if (!files.length) return
  const rows = await followMaterials(files, {
    whole: true,
    goal: order.payload.user_intent,
    workspaceId: order.workspaceId,
    signal,
    onProgress: progress => change(order.id, { progress }),
  })
  const unusable = files.filter((_, index) => isUnusable(rows[index]))
  if (!unusable.length) return
  const names = new Intl.ListFormat(i18n.language || 'en', { type: 'conjunction' }).format(
    unusable.map(({ label }) => `“${label}”`)
  )
  throw new LearnerFacingError(
    String(i18n.t('{{names}} cannot be used. Take it out or choose another file, then try again.', { names }))
  )
}

/**
 * Closing DeepSteam does not lose an order. Each window writes its orders under
 * a name of its own and holds a lock of that name for as long as it is there:
 * what has no lock was left behind. A browser without locks keeps nothing.
 */
const KEPT = 'deeptutor.book-orders.'
const WINDOW = KEPT + randomUuid()

interface KeptOrders {
  /** Another account on this computer has its own orders. */
  account: string
  orders: Pick<BookOrder, 'id' | 'workspaceId' | 'payload' | 'state'>[]
}

let here: Promise<string> | undefined
let written = ''

/** The account, once this window holds its lock. */
function present(): Promise<string> {
  here ??= new Promise(resolve => {
    void navigator.locks.request(WINDOW, async () => {
      resolve((await fetchAuthStatus())?.user_id ?? '')
      return new Promise<never>(() => {})
    })
  })
  return here
}

async function keep() {
  if (!navigator.locks) return
  const account = await present()
  const kept: KeptOrders = {
    account,
    orders: orders.map(({ id, workspaceId, payload, state }) => ({ id, workspaceId, payload, state })),
  }
  // How far the files have been read changes often, and is not kept.
  const text = JSON.stringify(kept)
  if (text === written) return
  written = text
  if (orders.length) browserStorage.writeRaw('local', WINDOW, text)
  else browserStorage.removeRaw('local', WINDOW)
}

/**
 * Takes over the orders of windows that have been closed. Those whose files
 * were being read go on. A proposal may have been finished after its window
 * was closed, so the learner decides about the others.
 */
export async function adoptBookOrders(): Promise<
  { workspaceId: string; made: Promise<MadeBook | null> }[]
> {
  const leftBehind = () =>
    browserStorage.listRaw('local', KEPT).filter(([name]) => name !== WINDOW)
  if (!leftBehind().length || !navigator.locks) return []
  const account = await present()
  // One window at a time, or two of them would write the same book.
  return navigator.locks.request(KEPT, async () => {
    const { held = [] } = await navigator.locks.query()
    const adopted = leftBehind()
      .filter(([name]) => !held.some(lock => lock.name === name))
      .flatMap(([name, text]) => {
        const kept = JSON.parse(text) as KeptOrders
        if (kept.account !== account) return []
        browserStorage.removeRaw('local', name)
        return kept.orders
      })
      .map((order): BookOrder => ({
        ...order,
        progress: [],
        ...(order.state === 'reading'
          ? { state: 'reading', error: null }
          : {
              state: 'failed',
              error: new LearnerFacingError(
                String(i18n.t('DeepSteam was closed before this proposal was ready. If the book is not in your library, try again.'))
              ),
            }),
      }))
    publish([...adopted, ...orders])
    await keep()
    return adopted
      .filter(({ state }) => state === 'reading')
      .map(order => ({ workspaceId: order.workspaceId, made: fulfil(order) }))
  })
}
