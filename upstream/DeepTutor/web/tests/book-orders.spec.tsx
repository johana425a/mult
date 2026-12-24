import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const follow = vi.hoisted(() => vi.fn())
const create = vi.hoisted(() => vi.fn())
const signedIn = vi.hoisted(() => vi.fn())
vi.mock('@/lib/auth', () => ({ fetchAuthStatus: signedIn }))
vi.mock('@/lib/materials', async original => ({
  ...(await original<typeof import('@/lib/materials')>()),
  followMaterials: follow,
}))
vi.mock('@/lib/book-api', async original => ({
  ...(await original<typeof import('@/lib/book-api')>()),
  bookApi: { create },
}))

import { BookOrders } from '@/app/(workspace)/learning/books/components/BookOrders'
import { initI18n } from '@/i18n/init'
import type { CreateBookPayload } from '@/lib/book-api'
import { bookOrders, dropBookOrder, orderBook, retryBookOrder } from '@/lib/book-orders'
import type { MaterialProgress } from '@/lib/materials'
import { browserStorage } from '@/shared/storage'

initI18n('en')
const file = (label: string) => ({
  kind: 'workspace_file' as const, source_id: label, label, metadata: { workspace_id: 'lesson', path: label },
})
const base = { kind: 'knowledge_base', source_id: 'account:kb:bio', label: 'Biochemistry', metadata: {} }
const payload = (...labels: string[]) =>
  ({ user_intent: 'Learn enzymes', source_refs: labels.map(file) }) as unknown as CreateBookPayload
const row = (more: Partial<MaterialProgress>): MaterialProgress => ({
  state: 'ready', units_read: 0, unit_count: 0, format: 'pdf', recognized: false,
  empty: false, pictures: false, seconds_left: null, error: '', ...more,
})
/** What the reading says, and when it ends. */
let reading: { say: (rows: MaterialProgress[]) => void; end: (rows: MaterialProgress[]) => void }

beforeEach(() => {
  follow.mockImplementation(
    (_files, { signal, onProgress }) =>
      new Promise((resolve, reject) => {
        reading = { say: onProgress, end: resolve }
        signal.addEventListener('abort', () => reject(new Error('aborted')))
      })
  )
  create.mockResolvedValue({ book: { id: 'bk_1', title: 'Enzymes' }, proposal: {} })
})
afterEach(() => {
  cleanup()
  for (const order of bookOrders()) dropBookOrder(order.id)
  vi.clearAllMocks()
})

it('plans a book only when its files are read, in the workspace it was asked for', async () => {
  const { made } = orderBook(payload('scan.pdf'), 'lesson')
  render(<BookOrders onRetry={vi.fn()} onDrop={vi.fn()} />)
  expect(create).not.toHaveBeenCalled()
  act(() => reading.say([row({ state: 'reading', recognized: true, units_read: 6, unit_count: 40 })]))
  expect(screen.getByText(/scan\.pdf · Recognizing text · 6 of 40 pages/)).toBeInTheDocument()
  expect(follow.mock.calls[0][1]).toMatchObject({ whole: true, workspaceId: 'lesson' })
  await act(async () => {
    reading.end([row({})])
    expect((await made)?.book.id).toBe('bk_1')
  })
  expect(create).toHaveBeenCalledWith(expect.objectContaining({ user_intent: 'Learn enzymes' }), undefined, 'lesson')
  expect(screen.queryByText('Learn enzymes')).toBeNull()
})

it('waits for the documents of a knowledge base too', async () => {
  const notes = { kind: 'notebook', source_id: 'n1', label: 'Notes', metadata: {} }
  const { id } = orderBook({ ...payload('scan.pdf'), source_refs: [base, notes, file('scan.pdf')] } as CreateBookPayload, 'lesson')
  render(<BookOrders onRetry={vi.fn()} onDrop={vi.fn()} />)
  act(() => reading.say([row({ state: 'reading', format: 'documents', units_read: 3, unit_count: 12 }), row({})]))
  expect(screen.getByText('Biochemistry · Being read · 3 of 12 documents')).toBeInTheDocument()
  // Which of them are read depends on what the book is to teach.
  const [files, options] = follow.mock.calls[0]
  expect(files.map(({ label }: { label: string }) => label)).toEqual(['Biochemistry', 'scan.pdf'])
  expect(options.goal).toBe('Learn enzymes')
  await act(async () => dropBookOrder(id))
})

it('ends without a book when the learner stops waiting', async () => {
  const { id, made } = orderBook(payload('scan.pdf'), 'lesson')
  dropBookOrder(id)
  expect(await made).toBeNull()
  expect(create).not.toHaveBeenCalled()
  expect(bookOrders()).toEqual([])
})

it('names a file that cannot be used and tries again when asked to', async () => {
  const { id, made } = orderBook(payload('locked.pdf', 'ok.pdf'), 'lesson')
  const failed = expect(made).rejects.toThrow(/“locked\.pdf” cannot be used/)
  reading.end([row({ state: 'failed', error: 'workspace_document_locked' }), row({})])
  await failed
  const retry = vi.fn()
  render(<BookOrders onRetry={retry} onDrop={order => dropBookOrder(order.id)} />)
  expect(screen.getByRole('alert')).toHaveTextContent('“locked.pdf” cannot be used')
  fireEvent.click(screen.getByText('Try again'))
  expect(retry).toHaveBeenCalledWith(expect.objectContaining({ id }))
  await act(async () => {
    const again = retryBookOrder(id)
    reading.end([row({}), row({})])
    expect((await again)?.book.id).toBe('bk_1')
  })
})

it('keeps an order that failed until the learner takes it out', async () => {
  create.mockRejectedValue(new Error('Traceback (most recent call last)'))
  const { made } = orderBook(payload(), 'lesson')
  await expect(made).rejects.toBeDefined()
  expect(follow).not.toHaveBeenCalled()
  render(<BookOrders onRetry={vi.fn()} onDrop={order => dropBookOrder(order.id)} />)
  expect(screen.getByRole('alert')).not.toHaveTextContent('Traceback')
  fireEvent.click(screen.getByText('Remove'))
  expect(screen.queryByText('Learn enzymes')).toBeNull()
})

describe('an order whose window was closed', () => {
  /** The locks that the windows of this browser hold. */
  const held = new Set<string>()
  const locks = {
    request: async (name: string, work: () => Promise<unknown>) => {
      held.add(name)
      return work().finally(() => held.delete(name))
    },
    query: async () => ({ held: [...held].map(name => ({ name })) }),
  }
  const kept = () => browserStorage.listRaw('local', 'deeptutor.book-orders.').map(([, text]) => text)
  const openWindow = () => {
    vi.resetModules()
    return import('@/lib/book-orders')
  }
  const closeWindows = () => held.clear()

  beforeEach(() => {
    closeWindows()
    localStorage.clear()
    vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { locks }))
    signedIn.mockResolvedValue({ user_id: 'local-admin' })
  })
  afterEach(() => vi.unstubAllGlobals())

  it('goes on in the next window while its files are read', async () => {
    const first = await openWindow()
    first.orderBook(payload('scan.pdf'), 'lesson')
    await vi.waitFor(() => expect(kept()).toHaveLength(1))

    const second = await openWindow()
    expect(await second.adoptBookOrders()).toEqual([])
    closeWindows()
    const [order] = await second.adoptBookOrders()
    expect(order.workspaceId).toBe('lesson')
    expect(second.bookOrders()).toMatchObject([{ state: 'reading', payload: payload('scan.pdf') }])
    reading.end([row({})])
    expect((await order.made)?.book.id).toBe('bk_1')
    await vi.waitFor(() => expect(kept()).toHaveLength(0))
  })

  it('asks before a proposal is written again, which may have been finished', async () => {
    create.mockReturnValueOnce(new Promise(() => {}))
    const first = await openWindow()
    first.orderBook(payload(), 'lesson')
    await vi.waitFor(() => expect(first.bookOrders()[0].state).toBe('planning'))
    await vi.waitFor(() => expect(kept()[0]).toContain('planning'))
    closeWindows()

    const second = await openWindow()
    expect(await second.adoptBookOrders()).toEqual([])
    const [order] = second.bookOrders()
    expect(order).toMatchObject({ state: 'failed', error: { message: expect.stringMatching(/not in your library, try again/) } })
    expect((await second.retryBookOrder(order.id))?.book.id).toBe('bk_1')
  })

  it('stays with the account that asked for it', async () => {
    const first = await openWindow()
    first.orderBook(payload('scan.pdf'), '')
    await vi.waitFor(() => expect(kept()).toHaveLength(1))
    closeWindows()

    signedIn.mockResolvedValue({ user_id: 'u_other' })
    const second = await openWindow()
    expect(await second.adoptBookOrders()).toEqual([])
    expect(second.bookOrders()).toEqual([])
    expect(kept()).toHaveLength(1)
  })
})
