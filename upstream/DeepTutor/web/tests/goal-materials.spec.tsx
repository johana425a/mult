import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

const push = vi.hoisted(() => vi.fn())
const apiFetch = vi.hoisted(() => vi.fn())
const notify = vi.hoisted(() => vi.fn())
const place = vi.hoisted(() => vi.fn())
const change = vi.hoisted(() => vi.fn())
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }), usePathname: () => '/learning/mastery/p1', useSearchParams: () => new URLSearchParams(),
}))
vi.mock('next/dynamic', () => ({
  default: () => ({ source }: { source: { filename: string } }) => <div role="dialog" aria-label={source.filename} />,
}))
vi.mock('@/lib/api', async original => ({ ...(await original<typeof import('@/lib/api')>()), apiFetch }))
vi.mock('@/lib/notifications', async original => ({ ...(await original<typeof import('@/lib/notifications')>()), notify }))
vi.mock('@/lib/material-places', () => ({ placeOfMaterial: place }))
vi.mock('@/lib/learning-api', async original => ({ ...(await original<typeof import('@/lib/learning-api')>()), changeTopicSources: change }))
vi.mock('@/components/workspaces/WorkspaceSourceStatus', () => ({ WorkspaceSourceStatus: () => null }))
const book = vi.hoisted(() => ({ key: '["","book","b9"]', kind: 'book' as const, sourceId: 'b9', label: 'New book', detail: '', available: true, content_workspace_id: '' }))
const library = vi.hoisted(() => ({ readings: [], books: [book], notebooks: [], knowledgeBases: [], chats: [], questionSets: [], drafts: [], partners: [], failures: [] }))
vi.mock('@/hooks/useTopicSourceLibrary', async original => ({
  ...(await original<typeof import('@/hooks/useTopicSourceLibrary')>()),
  useTopicSourceLibrary: () => ({ library, loading: false, candidates: [book], childLists: {}, loadChildren: vi.fn() }),
  hydrateTopicSource: async () => ({ kind: 'book', source_id: 'b9', label: 'New book', metadata: { content_workspace_id: '' } }),
}))

import { GoalMaterials } from '@/components/space/learning/GoalMaterials'
import { initI18n } from '@/i18n/init'
import { LearnerFacingError } from '@/lib/learner-failure'
import type { MasteryTopic, TopicSource } from '@/lib/learning-api'
import type { MaterialProgress } from '@/lib/materials'

initI18n('en')
const source = (id: string, more: Partial<TopicSource> = {}): TopicSource => ({
  id, kind: 'notebook', source_id: `${id}-ref`, label: `Notes ${id}`, excerpt: '', position: 0,
  available: true, metadata: { content_workspace_id: '' }, created_at: 0, ...more,
})
const goal = (sources: TopicSource[], total = 4) => ({
  path_id: 'p1', sources: [source('g', { kind: 'goal', label: 'Learning goal' }), ...sources],
  map: { counts: { total }, modules: [] },
}) as unknown as MasteryTopic
const show = (topic: MasteryTopic, progress = new Map<string, MaterialProgress>(), onChanged = vi.fn()) =>
  render(<GoalMaterials topic={topic} progress={progress} onChanged={onChanged} />)
const chips = () => within(screen.getByRole('list', { name: 'Materials of this goal' }))

beforeEach(() => {
  vi.clearAllMocks()
  window.history.replaceState(null, '', '/learning/mastery/p1?dt_workspace=')
})

it('shows every material of a goal, the first ones at once', () => {
  show(goal(['1', '2', '3', '4', '5', '6', '7', '8'].map(id => source(id))))
  expect(chips().getAllByRole('button', { name: /^Open Notes/ })).toHaveLength(6)
  expect(screen.queryByText('Learning goal')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Show all' }))
  expect(chips().getAllByRole('button', { name: /^Open Notes/ })).toHaveLength(8)
})

it('opens a material on its own page, a file beside the goal, and says why one cannot be opened', async () => {
  show(goal([source('1'), source('2', { kind: 'workspace_file', label: 'a.pdf' })]))
  place.mockResolvedValueOnce({ route: '/notebooks/1-ref?dt_workspace=' })
  fireEvent.click(screen.getByRole('button', { name: 'Open Notes 1' }))
  await waitFor(() => expect(push).toHaveBeenCalledWith('/notebooks/1-ref?dt_workspace='))
  place.mockResolvedValueOnce({ file: { filename: 'a.pdf', mimeType: 'application/pdf', url: '/x', size: 1 } })
  fireEvent.click(screen.getByRole('button', { name: 'Open a.pdf' }))
  expect(await screen.findByRole('dialog', { name: 'a.pdf' })).toBeInTheDocument()
  place.mockRejectedValueOnce(new LearnerFacingError('This file cannot be found.'))
  fireEvent.click(screen.getByRole('button', { name: 'Open a.pdf' }))
  await waitFor(() => expect(notify).toHaveBeenCalledWith('This file cannot be found.', { tone: 'error' }))
})

it('says how far a file has been read', () => {
  show(goal([source('1', { kind: 'workspace_file', label: 'scan.pdf' })]), new Map([['1', {
    state: 'reading', units_read: 6, unit_count: 40, format: 'pdf', recognized: true, empty: false,
    pictures: true, seconds_left: 120, error: '',
  }]]))
  expect(screen.getByText('scan.pdf · Recognizing text · 6 of 40 pages · about 2 min left')).toBeInTheDocument()
})

it('changes the materials of a goal and offers to add them to its outline', async () => {
  const [first, second] = [source('1'), source('2')]
  const next = goal([second, source('3', { kind: 'book', label: 'New book' })])
  change.mockResolvedValue(next)
  const onChanged = vi.fn()
  show(goal([first, second]), undefined, onChanged)
  fireEvent.click(screen.getByRole('button', { name: 'Change materials' }))
  const dialog = within(screen.getByRole('dialog'))
  const save = dialog.getByRole('button', { name: 'Save' })
  expect(save).toBeDisabled()
  fireEvent.click(dialog.getByRole('button', { name: 'Remove Notes 1' }))
  fireEvent.click(dialog.getByRole('button', { name: /New book/ }))
  expect(dialog.getByText('2 selected')).toBeInTheDocument()
  fireEvent.click(save)
  await waitFor(() => expect(onChanged).toHaveBeenCalledWith(next))
  expect(change).toHaveBeenCalledWith('p1', { add: [expect.objectContaining({ kind: 'book', source_id: 'b9' })], remove: ['1'] })
  expect(screen.queryByRole('dialog')).toBeNull()
  const offer = screen.getByRole('link', { name: 'Add to the outline with the tutor' })
  expect(offer).toHaveAttribute('href', expect.stringContaining('mode=outline'))
  fireEvent.click(offer)
  expect(sessionStorage.getItem('deeptutor.pendingPrompt.mastery_opening')).toContain('I added New book')
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
  expect(screen.queryByText(/The outline is still the old one/)).toBeNull()
})

it('keeps the window open with the choice when saving fails', async () => {
  change.mockRejectedValue(new Error('Failed to change materials (500): Traceback'))
  show(goal([source('1')], 0))
  fireEvent.click(screen.getByRole('button', { name: 'Change materials' }))
  fireEvent.click(screen.getByRole('button', { name: 'Remove Notes 1' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).not.toHaveTextContent('Traceback')
  expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
})
