import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }))
const create = vi.hoisted(() => vi.fn())
const notify = vi.hoisted(() => vi.fn())
vi.mock('next/navigation', () => ({
  useParams: () => ({}),
  usePathname: () => '/learning/books',
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => router,
}))
vi.mock('@/lib/notifications', () => ({ notify }))
vi.mock('@/lib/learning-library', () => ({
  learningLibrary: async () => ({ items: [], can_create: true, unavailable_workspaces: [] }),
}))
vi.mock('@/lib/book-api', async original => ({
  ...(await original<typeof import('@/lib/book-api')>()),
  bookApi: { create },
}))
vi.mock('@/lib/use-book-stream', async original => ({
  ...(await original<typeof import('@/lib/use-book-stream')>()),
  useBookStream: vi.fn(),
}))
vi.mock('@/components/learning/LibraryWorkspace', () => ({
  useLearningCreation: () => ({ begin: vi.fn(), dialog: null }),
  requestedLearningCreation: () => true,
}))
vi.mock('@/app/(workspace)/learning/books/components/BookLibrary', () => ({
  default: () => <p>library</p>,
}))
vi.mock('@/app/(workspace)/learning/books/components/BookCreator', () => ({
  default: ({ onCreate, back }: { onCreate: (payload: unknown) => Promise<string>; back: React.ReactNode }) => (
    <>
      <button onClick={() => void onCreate({ user_intent: 'Learn enzymes' }).catch(() => {})}>order</button>
      {back}
    </>
  ),
}))

import BooksRoute from '@/app/(workspace)/learning/books/BooksRoute'
import { initI18n } from '@/i18n/init'
import { bookOrders, dropBookOrder } from '@/lib/book-orders'

initI18n('en')
/** Ends the writing of the proposal. */
let finish: { resolve: (made: unknown) => void; reject: (error: Error) => void }
const made = { book: { id: 'bk_1', title: 'Enzymes' }, proposal: {} }

beforeEach(() => {
  create.mockImplementation(() => new Promise((resolve, reject) => (finish = { resolve, reject })))
})
afterEach(() => {
  cleanup()
  for (const order of bookOrders()) dropBookOrder(order.id)
  vi.clearAllMocks()
})

async function order() {
  const page = render(<BooksRoute />)
  await act(async () => fireEvent.click(screen.getByText('order')))
  return page
}

it('opens the proposal for the learner who has waited in the form', async () => {
  await order()
  await act(async () => finish.resolve(made))
  expect(router.push).toHaveBeenCalledWith(expect.stringContaining('/learning/books/bk_1'))
  expect(notify).not.toHaveBeenCalled()
})

it('tells the learner who has left the form, and leaves them where they are', async () => {
  await order()
  await act(async () => fireEvent.click(screen.getByText('All books')))
  expect(screen.getByText('library')).toBeInTheDocument()
  await act(async () => finish.resolve(made))
  expect(router.push).not.toHaveBeenCalled()
  expect(notify).toHaveBeenCalledExactlyOnceWith(
    'The proposal for “Enzymes” is ready',
    expect.objectContaining({ link: { label: 'Open', href: expect.stringContaining('/learning/books/bk_1') } })
  )
})

it('says on another page that a book could not be planned, and keeps the order', async () => {
  const page = await order()
  page.unmount()
  await act(async () => finish.reject(new Error('Traceback (most recent call last)')))
  expect(notify).toHaveBeenCalledExactlyOnceWith(
    expect.not.stringContaining('Traceback'),
    expect.objectContaining({ tone: 'error', link: expect.objectContaining({ label: 'Books' }) })
  )
  expect(bookOrders()).toMatchObject([{ state: 'failed', payload: { user_intent: 'Learn enzymes' } }])
})
