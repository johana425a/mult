import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

const { fetchTopic, deleteProgress, redoProgress, notify } = vi.hoisted(() => ({
  fetchTopic: vi.fn(), deleteProgress: vi.fn(), redoProgress: vi.fn(), notify: vi.fn(),
}))
vi.mock('@/lib/notifications', () => ({ notify }))
vi.mock('next/navigation', () => ({
  useParams: () => ({ pathId: 'topic_1' }),
  usePathname: () => '/learning/mastery/topic_1',
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))
vi.mock('@/lib/learning-api', async original => ({
  ...(await original<typeof import('@/lib/learning-api')>()),
  fetchMasteryTopic: fetchTopic,
  fetchMasteryTopicSessions: async () => [],
  deleteProgress,
  redoProgress,
}))
vi.mock('@/hooks/useMasteryPathActivity', () => ({
  useMasteryPathActivity: () => ({ revision: 0, signal: 0, refresh: vi.fn() }),
}))
vi.mock('@/components/space/learning/LearnerProfileCard', () => ({ LearnerProfileCard: () => null }))
vi.mock('@/components/space/learning/SessionCamp', () => ({ SessionCamp: () => null }))
vi.mock('@/components/space/learning/GoalMaterials', () => ({ GoalMaterials: () => null }))

import MasteryTopicPage from '@/app/(workspace)/learning/mastery/[pathId]/page'
import { initI18n } from '@/i18n/init'

initI18n('en')

it('names one next step for a goal without an outline: to design it with the tutor', async () => {
  fetchTopic.mockResolvedValue({
    path_id: 'topic_1',
    name: 'Enzymes',
    metadata: {},
    path_revision: 1,
    sources: [],
    reviews: [],
    next: { action: 'complete' },
    map: { modules: [], counts: { total: 0, mastered: 0 } },
  })
  render(<MasteryTopicPage />)
  expect(await screen.findByRole('link', { name: 'Design the outline with the tutor' })).toBeInTheDocument()
  expect(screen.queryByText('Next up')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Add modules' })).toBeNull()
})

it('keeps a goal told in many lines from pressing the panels below it flat', async () => {
  const goal = 'Everything about enzymes that the exam asks for. '.repeat(20).trim()
  fetchTopic.mockResolvedValue({
    path_id: 'topic_1',
    name: 'Enzymes',
    metadata: { goal },
    path_revision: 1,
    sources: [],
    reviews: [],
    next: { action: 'complete' },
    map: { modules: [], counts: { total: 0, mastered: 0 } },
  })
  render(<MasteryTopicPage />)
  expect(await screen.findByText(goal)).toHaveClass('lg:max-h-[4lh]', 'lg:overflow-y-auto')
  expect(screen.getByText('No outline yet').closest('.grid')).toHaveClass('lg:min-h-[20rem]')
})

it.each([
  ['Reset progress', 'Confirm reset', redoProgress],
  ['Delete this goal', 'Delete permanently', deleteProgress],
])('%s: says that it was not done, and leaves the question open', async (button, answer, action) => {
  notify.mockClear()
  fetchTopic.mockResolvedValue({
    path_id: 'topic_1',
    name: 'Enzymes',
    metadata: {},
    path_revision: 1,
    sources: [],
    reviews: [],
    next: { action: 'complete' },
    map: { modules: [], counts: { total: 0, mastered: 0 } },
  })
  action.mockRejectedValueOnce(new TypeError('Failed to fetch'))
  render(<MasteryTopicPage />)
  fireEvent.click(await screen.findByRole('button', { name: button }))
  const question = screen.getByRole('alertdialog')
  const yes = within(question).getByRole('button', { name: answer })
  fireEvent.click(yes)
  await waitFor(() => expect(notify).toHaveBeenCalledOnce())
  expect(notify.mock.calls[0][0]).not.toMatch(/fetch/i)
  await waitFor(() => expect(yes).toBeEnabled())
  expect(question).toBeInTheDocument()
})

it('closes its menu after a choice, beside it and with Escape', async () => {
  fetchTopic.mockResolvedValue({
    path_id: 'topic_1',
    name: 'Enzymes',
    metadata: {},
    path_revision: 1,
    sources: [],
    reviews: [],
    next: { action: 'complete' },
    map: { modules: [], counts: { total: 0, mastered: 0 } },
  })
  render(<MasteryTopicPage />)
  const reset = await screen.findByRole('button', { name: 'Reset progress' })
  const menu = reset.closest('details')!
  const opened = () => { menu.open = true }

  opened()
  fireEvent.mouseDown(document.body)
  expect(menu.open).toBe(false)

  opened()
  fireEvent.keyDown(reset, { key: 'Escape' })
  expect(menu.open).toBe(false)
  expect(menu.querySelector('summary')).toHaveFocus()

  opened()
  fireEvent.click(reset)
  expect(menu.open).toBe(false)
  fireEvent.click(within(screen.getByRole('alertdialog')).getByText('Cancel'))
  await waitFor(() => expect(menu.querySelector('summary')).toHaveFocus())
})
