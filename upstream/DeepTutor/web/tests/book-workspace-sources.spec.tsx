import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { initI18n } from '@/i18n/init'
import BookCreator from '@/app/(workspace)/learning/books/components/BookCreator'

initI18n('en')
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }), usePathname: () => '/learning/books', useSearchParams: () => new URLSearchParams(),
}))
vi.mock('@/hooks/useChatWorkspaces', () => ({ useChatWorkspaces: () => ({ workspaces: [], error: '' }) }))
vi.mock('@/context/AppShellContext', () => ({ useAppShell: () => ({ language: 'en' }) }))
vi.mock('@/components/workspaces/WorkspaceSourceStatus', () => ({ WorkspaceSourceStatus: () => <span>Bound workspace</span> }))
vi.mock('@/components/common/UnifiedModelControl', () => ({ UnifiedModelControl: () => <span>Model</span> }))
vi.mock('@/hooks/useTopicSourceLibrary', async original => ({
  ...(await original<typeof import('@/hooks/useTopicSourceLibrary')>()),
  useTopicSourceLibrary: () => ({ library: {}, loading: false, candidates: [{ key: 'file', kind: 'workspace_file', path: 'lesson.docx', sourceId: 'lesson.docx' }], childLists: {}, loadChildren: vi.fn() }),
  hydrateTopicSource: async () => ({ kind: 'workspace_file', source_id: 'lesson.docx', label: 'lesson.docx', metadata: { workspace_id: 'lesson', path: 'lesson.docx' } }),
}))
vi.mock('@/components/space/learning/TopicWizardSteps', () => ({ SourcesStep: ({ onToggle, automaticDiscovery }: { onToggle: (key: string) => void; automaticDiscovery: boolean }) => <div><button onClick={() => onToggle('file')}>Select workspace document</button><span>{String(automaticDiscovery)}</span></div> }))

beforeEach(() => sessionStorage.clear())

it('requires a selected source for a workspace-based book instead of silently generating without materials', async () => {
  window.history.replaceState(null, '', '/learning/books?dt_workspace=lesson')
  const create = vi.fn()
  render(<BookCreator onCreate={create} />)
  expect(screen.getByLabelText('Create from materials')).toBeChecked()
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Explain the chapter' } })
  fireEvent.click(screen.getByText('Generate proposal'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Choose at least one source below')
  expect(create).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Select workspace document'))
  fireEvent.click(screen.getByText('Generate proposal'))
  await waitFor(() => expect(create).toHaveBeenCalledWith(expect.objectContaining({ source_mode: 'materials', source_refs: [expect.objectContaining({ kind: 'workspace_file' })] })))
})

const draft = {
  id: 'bk_1', depth: 'deep', knowledge_bases: [], language: 'en', llm_selection: null,
} as unknown as import('@/lib/book-types').Book
const proposal = { title: 'Enzymes', description: '', scope: '', target_level: 'introductory', estimated_chapters: 3, rationale: '' }
const source = (path: string, more = {}) => ({
  kind: 'workspace_file' as const, source_id: path, label: path, available: true,
  metadata: { workspace_id: 'lesson', path }, ...more,
})

it('shows what a draft was made from and creates a new proposal from the same materials', async () => {
  window.history.replaceState(null, '', '/learning/books?dt_workspace=lesson')
  const create = vi.fn()
  const confirm = vi.fn()
  render(<BookCreator
    onCreate={create} onConfirmProposal={confirm} book={draft} proposal={proposal}
    inputs={{ user_intent: 'Learn enzymes', source_mode: 'materials', language: 'en', sources: [source('unit/a.pdf', { partial: true }), source('b.pdf', { available: false }), source('c.md')] }}
  />)
  expect(screen.queryByText(/rely on general knowledge/)).toBeNull()
  expect(screen.getByText('unit/a.pdf').parentElement).toHaveTextContent('Only partly read')
  expect(screen.getByText('b.pdf').parentElement).toHaveTextContent('Could not be read')
  expect(screen.getByText('3 selected')).toBeInTheDocument()
  expect(screen.getByDisplayValue('Introductory')).toBeInTheDocument()
  fireEvent.click(screen.getByText('Edit'))
  expect(screen.getByDisplayValue('Learn enzymes')).toBeInTheDocument()
  fireEvent.click(screen.getByLabelText('Remove b.pdf'))
  fireEvent.click(screen.getByText('Generate proposal'))
  await waitFor(() => expect(create).toHaveBeenCalled())
  expect(create.mock.calls[0][0]).toMatchObject({ user_intent: 'Learn enzymes', source_mode: 'materials', depth: 'deep' })
  expect(create.mock.calls[0][0].source_refs.map((row: { label: string }) => row.label)).toEqual(['unit/a.pdf', 'c.md'])
  expect(create.mock.calls[0][0].source_refs[0]).not.toHaveProperty('partial')
  // The level goes back as the model wrote it unless the learner changes it.
  fireEvent.click(screen.getByText('Confirm proposal & build spine'))
  expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ target_level: 'introductory' }))
})

it('does not start the old proposal while a new one is being written', async () => {
  const create = vi.fn(() => new Promise<'made'>(() => {}))
  render(<BookCreator onCreate={create} onConfirmProposal={vi.fn()} book={draft} proposal={proposal} inputs={{ user_intent: 'x', source_mode: 'general', language: 'en', sources: [] }} />)
  const confirm = screen.getByText('Confirm proposal & build spine').closest('button')
  expect(confirm).toBeEnabled()
  fireEvent.click(screen.getByText('Edit'))
  fireEvent.click(screen.getByText('Generate proposal'))
  await waitFor(() => expect(create).toHaveBeenCalled())
  expect(confirm).toBeDisabled()
})

it('opens a draft made from a topic as one made from a topic', () => {
  window.history.replaceState(null, '', '/learning/books?dt_workspace=lesson')
  render(<BookCreator onCreate={vi.fn()} book={draft} inputs={{ user_intent: 'x', source_mode: 'general', language: 'en', sources: [] }} />)
  expect(screen.getByLabelText('Create from a topic')).toBeChecked()
})

it('keeps the wish for a new book when the page is left, until the proposal is there', async () => {
  const create = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue(undefined)
  const first = render(<BookCreator onCreate={create} />)
  fireEvent.click(screen.getByLabelText('Create from a topic'))
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Learn enzymes' } })
  fireEvent.click(screen.getByText('Generate proposal'))
  await screen.findByRole('alert')
  first.unmount()
  const second = render(<BookCreator onCreate={create} />)
  expect(screen.getByRole('textbox')).toHaveValue('Learn enzymes')
  fireEvent.click(screen.getByLabelText('Create from a topic'))
  fireEvent.click(screen.getByText('Generate proposal'))
  await waitFor(() => expect(create).toHaveBeenCalledTimes(2))
  second.unmount()
  render(<BookCreator onCreate={create} />)
  expect(screen.getByRole('textbox')).toHaveValue('')
})

it('keeps the level a learner types as typed', () => {
  render(<BookCreator onCreate={vi.fn()} onConfirmProposal={vi.fn()} book={draft} proposal={proposal} inputs={{ user_intent: 'x', source_mode: 'general', language: 'en', sources: [] }} />)
  expect(screen.getByText('No materials selected. The book will rely on general knowledge.')).toBeInTheDocument()
  fireEvent.change(screen.getByDisplayValue('Introductory'), { target: { value: 'mixed' } })
  expect(screen.getByDisplayValue('mixed')).toBeInTheDocument()
})

it('allows an explicit general-knowledge book without pretending to use workspace files', async () => {
  window.history.replaceState(null, '', '/learning/books?dt_workspace=lesson')
  const create = vi.fn()
  render(<BookCreator onCreate={create} />)
  fireEvent.click(screen.getByLabelText('Create from a topic'))
  expect(screen.getByText(/does not claim to have read/)).toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'A general introduction' } })
  fireEvent.click(screen.getByText('Generate proposal'))
  await waitFor(() => expect(create).toHaveBeenCalledWith(expect.objectContaining({ source_mode: 'general', source_refs: [], knowledge_bases: [] })))
})
