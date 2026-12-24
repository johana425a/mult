import React from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

import BookCreator from '@/app/(workspace)/learning/books/components/BookCreator'
import { ReadingFolderPage } from '@/components/reading/library/ReadingFolder'
import { MaterialLibraryPage } from '@/components/reading/library/MaterialLibrary'
import { CreateTopicWizard } from '@/components/space/learning/CreateTopicWizard'
import { readingCandidate, type SourceCandidate } from '@/hooks/useTopicSourceLibrary'
import { initI18n } from '@/i18n/init'
import { createMasteryTopic } from '@/lib/learning-api'

/**
 * A goal or a book that is made from documents of the reading library. Making
 * one there used to ask for the id of a path, read every page of a book one
 * after the other, and leave the goal without any materials.
 */
initI18n('en')
const nav = vi.hoisted(() => ({ push: vi.fn(), query: '' }))
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: nav.push, replace: vi.fn() }),
  usePathname: () => '/learning/mastery',
  useSearchParams: () => new URLSearchParams(nav.query),
}))
vi.mock('@/hooks/useChatWorkspaces', () => ({
  useChatWorkspaces: () => ({
    workspaces: [{ workspace_id: 'ws_a', display_name: 'Cell biology', status: 'ready' }], error: '',
  }),
}))
vi.mock('@/hooks/useMaterialProgress', () => ({ useMaterialProgress: () => new Map() }))
vi.mock('@/components/workspaces/WorkspaceSourceStatus', () => ({ WorkspaceSourceStatus: () => null }))
vi.mock('@/components/common/UnifiedModelControl', () => ({ UnifiedModelControl: () => null }))
vi.mock('@/context/AppShellContext', () => ({ useAppShell: () => ({ language: 'en' }) }))
vi.mock('@/lib/learning-api', async original => ({
  ...(await original<typeof import('@/lib/learning-api')>()),
  createMasteryTopic: vi.fn(async () => ({ path_id: 'p' })),
}))

const material = (id: string, title: string, status = 'ready') => ({
  material_id: id, title, status, filename: `${title}.pdf`, source_kind: 'upload', render_mode: 'pdf',
  unit_count: 12, created_at: 1, progress: 0, collections: [], duration_seconds: 0, content_workspace_id: 'ws_a',
})
vi.mock('@/lib/learning-library', async original => ({
  ...(await original<typeof import('@/lib/learning-library')>()),
  learningLibrary: async (kind: string) => ({
    unavailable_workspaces: [],
    items: kind === 'materials' ? [material('rm_1', 'Enzymes'), material('rm_2', 'Cells', 'processing')] : [],
  }),
}))
vi.mock('@/lib/reading-workspace-api', async original => ({
  ...(await original<typeof import('@/lib/reading-workspace-api')>()),
  getReadingWorkspace: async () => ({
    sessions: [],
    workspace: {
      workspace_id: 'w1', title: 'Biochemistry',
      tabs: [material('rm_1', 'Enzymes'), material('rm_2', 'Cells', 'failed'), material('rm_3', 'Lipids')]
        .map(row => ({ material: row, position: 0 })),
    },
  }),
}))

/** What the lists hold, and whether they are there yet. */
const shelf = vi.hoisted(() => ({ loading: false, titles: {} as Record<string, string> }))
vi.mock('@/hooks/useTopicSourceLibrary', async original => {
  const actual = await original<typeof import('@/hooks/useTopicSourceLibrary')>()
  return {
    ...actual,
    hydrateTopicSource: async (item: SourceCandidate) => ({ kind: item.kind, source_id: item.sourceId, label: item.label }),
    useTopicSourceLibrary: () => {
      const readings = shelf.loading ? [] : Object.entries(shelf.titles).map(([id, title]) =>
        readingCandidate({ material_id: id, title, filename: '', render_mode: 'pdf', unit_count: 12 }, 'ws_a', String))
      return {
        loading: shelf.loading, candidates: readings, childLists: {}, loadChildren: vi.fn(), refresh: vi.fn(),
        library: { readings, workspaceFiles: undefined, knowledgeBases: [], notebooks: [], books: [], questionSets: [], chats: [], drafts: [], partners: [], failures: [] },
      }
    },
  }
})

/** The page that a menu entry leads to. */
function arrive(address = String(nav.push.mock.lastCall![0])) {
  const target = new URL(address, 'http://localhost')
  window.history.replaceState(null, '', target)
  nav.query = target.search
}
const wizard = () => <CreateTopicWizard onClose={vi.fn()} onCreated={vi.fn()} returnFocusRef={{ current: null }} />
const chosen = () => within(screen.getByRole('list', { name: 'Chosen materials' })).getAllByRole('listitem').map(row => row.textContent)
const design = () => screen.getByRole('button', { name: /Design the outline/ })

beforeEach(() => {
  vi.clearAllMocks()
  sessionStorage.clear()
  localStorage.clear()
  arrive('/learning/reading/materials')
  shelf.loading = false
  shelf.titles = { rm_1: 'Enzymes', rm_3: 'Lipids' }
})

it('opens the form for a goal from the menu of a document, in the workspace of that document', async () => {
  render(<MaterialLibraryPage />)
  const [enzymes, cells] = await screen.findAllByRole('button', { name: 'Material menu' })
  fireEvent.click(cells)
  // Nothing can be made from a document that is still being prepared.
  expect(screen.queryByText('New learning goal from this')).toBeNull()
  fireEvent.click(enzymes)
  fireEvent.click(screen.getByText('New learning goal from this'))
  expect(nav.push).toHaveBeenLastCalledWith('/learning/mastery?create=1&materials=rm_1&about=Enzymes&dt_workspace=ws_a')
  fireEvent.click(screen.getByText('Write a book from this'))
  expect(nav.push).toHaveBeenLastCalledWith('/learning/books?create=1&materials=rm_1&about=Enzymes&dt_workspace=ws_a')
})

it('makes a goal from the documents of a collection in two steps', async () => {
  arrive('/learning/reading/folders/w1?dt_workspace=ws_a')
  const page = render(<ReadingFolderPage folderId="w1" />)
  fireEvent.click(await screen.findByRole('button', { name: 'Collection menu' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'New learning goal from this' }))
  page.unmount()
  arrive()

  render(wizard())
  expect(screen.getByRole('textbox')).toHaveValue('Master what is in “Biochemistry”')
  // Before anything is asked for, the learner sees what the goal will be built on.
  expect(chosen()).toEqual(['Enzymes', 'Lipids'])
  fireEvent.click(screen.getByRole('button', { name: 'Choose sources' }))
  expect(screen.getByText('2 selected')).toBeInTheDocument()
  fireEvent.click(design())
  await waitFor(() => expect(createMasteryTopic).toHaveBeenCalled())
  expect(vi.mocked(createMasteryTopic).mock.calls[0][0]).toMatchObject({
    goal: 'Master what is in “Biochemistry”',
    sources: [{ kind: 'goal' }, { kind: 'reading', source_id: 'rm_1' }, { kind: 'reading', source_id: 'rm_3' }],
  })
})

it('is not made before the documents are there, and does not count one that is gone', async () => {
  arrive('/learning/mastery?create=1&materials=rm_1,rm_gone&about=Enzymes&dt_workspace=ws_a')
  shelf.loading = true
  const page = render(wizard())
  fireEvent.click(screen.getByRole('button', { name: 'Choose sources' }))
  expect(design()).toBeDisabled()
  shelf.loading = false
  await act(async () => page.rerender(wizard()))
  expect(design()).toBeEnabled()
  expect(screen.getByText('1 selected')).toBeInTheDocument()
  expect(chosen()).toEqual(['Enzymes'])
  // That one was not left out by the learner's choice of a place.
  expect(screen.queryByText(/were left out/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Remove Enzymes' }))
  expect(screen.getByText('0 selected')).toBeInTheDocument()
})

it('keeps the documents and the words when another place to save is chosen', () => {
  arrive('/learning/mastery?create=1&materials=rm_1&about=Enzymes&dt_workspace=ws_a')
  const page = render(<div key="here">{wizard()}</div>)
  fireEvent.change(screen.getByLabelText('Save to'), { target: { value: '' } })
  arrive('/learning/mastery?create=1')
  page.rerender(<div key="there">{wizard()}</div>)
  expect(screen.getByRole('textbox')).toHaveValue('Master what is in “Enzymes”')
  expect(chosen()).toEqual(['Enzymes'])

  // A form that is opened later is a new one.
  page.unmount()
  render(wizard())
  expect(screen.getByRole('textbox')).toHaveValue('')
  expect(screen.queryByRole('list', { name: 'Chosen materials' })).toBeNull()
})

it('does not replace what the learner wrote', () => {
  arrive('/learning/mastery?create=1')
  const first = render(wizard())
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Pass the exam' } })
  first.unmount()
  arrive('/learning/mastery?create=1&materials=rm_1&about=Enzymes')
  render(wizard())
  expect(screen.getByRole('textbox')).toHaveValue('Pass the exam')
})

it('starts a book with the documents, not with a topic', async () => {
  // Without a workspace of its own a book is written from a topic by default.
  arrive('/learning/books?create=1&materials=rm_1&about=Enzymes')
  shelf.titles = { rm_1: 'Enzymes' }
  const onCreate = vi.fn(async () => {})
  render(<BookCreator onCreate={onCreate} />)
  expect(screen.getByRole('radio', { name: 'Create from materials' })).toBeChecked()
  expect(screen.getAllByRole('textbox')[0]).toHaveValue('A book that teaches what is in “Enzymes”')
})
