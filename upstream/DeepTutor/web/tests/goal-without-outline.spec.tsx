import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

const fetchTopic = vi.hoisted(() => vi.fn())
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
