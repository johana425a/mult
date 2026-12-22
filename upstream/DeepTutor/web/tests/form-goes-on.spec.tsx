import React from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { initI18n } from '@/i18n/init'
import BookCreator from '@/app/(workspace)/learning/books/components/BookCreator'
import { CreateTopicWizard } from '@/components/space/learning/CreateTopicWizard'
import { PracticeImport } from '@/components/learning/practice/PracticeImport'
import { SaveDestination } from '@/components/learning/LibraryWorkspace'
import { AddMaterialsDialog } from '@/components/reading/library/AddMaterialsDialog'
import { createMasteryTopic } from '@/lib/learning-api'
import { previewPracticeImport } from '@/lib/practice-api'
import { checkReadingDuplicates } from '@/lib/reading-workspace-api'
import type { SourceCandidate } from '@/hooks/useTopicSourceLibrary'

/**
 * Choosing another place to save builds the page anew (the workspace is part
 * of its address). The form that was open must go on where it was.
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
    workspaces: [
      { workspace_id: 'ws_a', display_name: 'Cell biology', status: 'ready' },
      { workspace_id: 'ws_b', display_name: 'Biochemistry', status: 'ready' },
    ],
    error: '',
  }),
}))
vi.mock('@/components/workspaces/WorkspaceSourceStatus', () => ({ WorkspaceSourceStatus: () => null }))
vi.mock('@/components/common/UnifiedModelControl', () => ({ UnifiedModelControl: () => null }))
vi.mock('@/context/AppShellContext', () => ({ useAppShell: () => ({ language: 'en' }) }))
vi.mock('@/lib/reading-workspace-api', async original => ({
  ...(await original<typeof import('@/lib/reading-workspace-api')>()),
  checkReadingDuplicates: vi.fn(async () => []),
  readingContentId: async (file: File) => `id of ${file.name}`,
}))
vi.mock('@/lib/learning-api', async original => ({
  ...(await original<typeof import('@/lib/learning-api')>()),
  createMasteryTopic: vi.fn(),
}))
vi.mock('@/lib/practice-api', async original => ({
  ...(await original<typeof import('@/lib/practice-api')>()),
  previewPracticeImport: vi.fn(),
}))

const library: SourceCandidate = {
  key: 'kb', kind: 'knowledge_base', sourceId: 'kb', label: 'Lecture notes', detail: '', available: true,
  expandable: true, content_workspace_id: '', content_workspace_name: 'Account library',
}
const inLibrary: SourceCandidate = {
  key: 'kb/enzymes.pdf', kind: 'file', sourceId: 'enzymes.pdf', path: 'enzymes.pdf', label: 'enzymes.pdf', detail: '',
  available: true, parentKey: 'kb', kbName: 'kb', content_workspace_id: '', content_workspace_name: 'Account library',
}
const onDisk: SourceCandidate = {
  key: 'ws_a/cells.pdf', kind: 'workspace_file', sourceId: 'cells.pdf', path: 'cells.pdf', label: 'cells.pdf', detail: '',
  available: true, content_workspace_id: 'ws_a', content_workspace_name: 'Cell biology',
}
vi.mock('@/hooks/useTopicSourceLibrary', async original => {
  const actual = await original<typeof import('@/hooks/useTopicSourceLibrary')>()
  const react = await import('react')
  return {
    ...actual,
    hydrateTopicSource: async (item: SourceCandidate) => ({ kind: item.kind, source_id: item.sourceId, label: item.label }),
    useTopicSourceLibrary: () => {
      // As in the app: what a library holds is listed only once it is opened.
      const [open, setOpen] = react.useState(false)
      const workspaceFiles = new URLSearchParams(window.location.search).get('dt_workspace') === 'ws_a' ? [onDisk] : undefined
      return {
        loading: false,
        library: {
          workspaceFiles, knowledgeBases: [library], notebooks: [], books: [], questionSets: [],
          chats: [], drafts: [], partners: [], failures: [],
        },
        candidates: [library, ...(open ? [inLibrary] : []), ...(workspaceFiles ?? [])],
        childLists: open ? { kb: { candidates: [inLibrary], loading: false, error: '' } } : {},
        loadChildren: () => setOpen(true),
      }
    },
  }
})

/** The address changes, and everything below the workspace is built anew. */
function goTo(view: ReturnType<typeof render>, form: React.ReactElement) {
  const target = new URL(String(nav.push.mock.lastCall![0]), 'http://localhost')
  window.history.replaceState(null, '', target)
  nav.query = target.search
  view.rerender(<div key={target.search}>{form}</div>)
}

const place = () => screen.getByLabelText('Save to')

beforeEach(() => {
  vi.clearAllMocks()
  sessionStorage.clear()
  localStorage.clear()
  nav.query = '?dt_workspace=ws_a'
  window.history.replaceState(null, '', '/learning/mastery?dt_workspace=ws_a')
})

const wizard = () => (
  <CreateTopicWizard onClose={vi.fn()} onCreated={vi.fn()} returnFocusRef={{ current: null }} />
)

it('stays at the materials with what was chosen when the learner picks another place to save', async () => {
  vi.mocked(createMasteryTopic).mockResolvedValue({ path_id: 'p' } as never)
  const view = render(<div key="start">{wizard()}</div>)
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Learn enzymes' } })
  fireEvent.click(screen.getByRole('button', { name: 'Choose sources' }))
  fireEvent.click(screen.getByRole('tab', { name: /Knowledge bases/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Show what is inside' }))
  fireEvent.click(await screen.findByRole('button', { name: /enzymes\.pdf/ }))
  fireEvent.click(screen.getByRole('tab', { name: /Workspace files/ }))
  fireEvent.click(screen.getByRole('button', { name: /cells\.pdf/ }))
  expect(screen.getByText('2 selected')).toBeInTheDocument()

  fireEvent.change(place(), { target: { value: 'ws_b' } })
  goTo(view, wizard())

  expect(screen.getByRole('button', { name: /Design the outline/ })).toBeInTheDocument()
  expect(screen.getByText('1 selected')).toBeInTheDocument()
  // Its library is closed again, so it is named above the lists.
  const chosen = screen.getByRole('list', { name: 'Chosen materials' })
  expect(within(chosen).getByText('enzymes.pdf')).toBeInTheDocument()
  // A file of the first folder cannot be used from the second, and that is said.
  expect(within(chosen).queryByText('cells.pdf')).toBeNull()
  expect(screen.getByRole('status')).toHaveTextContent('1 files of the workspace chosen before were left out')

  fireEvent.click(screen.getByRole('button', { name: /Design the outline/ }))
  await waitFor(() => expect(createMasteryTopic).toHaveBeenCalled())
  const sent = vi.mocked(createMasteryTopic).mock.calls[0][0]
  expect(sent.goal).toBe('Learn enzymes')
  expect(sent.sources!.map(source => source.label)).toEqual(['Learning goal', 'enzymes.pdf'])
})

it('starts a new form at the beginning once the last one was closed', () => {
  const first = render(wizard())
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Learn enzymes' } })
  fireEvent.click(screen.getByRole('button', { name: 'Choose sources' }))
  first.unmount()
  render(wizard())
  expect(screen.getByRole('textbox')).toHaveValue('Learn enzymes')
  expect(screen.getByRole('button', { name: 'Choose sources' })).toBeInTheDocument()
})

it('reads the chosen question file again for the other workspace', async () => {
  vi.mocked(previewPracticeImport).mockResolvedValue({ token: 'one', valid: 2, total: 2, errors: [], samples: [] })
  const form = () => (
    <PracticeImport onClose={vi.fn()} onImported={vi.fn()} initialTarget="bank" destination={<SaveDestination />} />
  )
  const view = render(<div key="start">{form()}</div>)
  const file = new File(['question,answer'], 'cards.csv')
  fireEvent.change(screen.getByLabelText('Choose a question file'), { target: { files: [file] } })
  expect(await screen.findByText(/cards\.csv/)).toHaveTextContent('2 of 2 rows are valid')

  vi.mocked(previewPracticeImport).mockResolvedValue({ token: 'two', valid: 1, total: 2, errors: [], samples: [] })
  fireEvent.change(place(), { target: { value: 'ws_b' } })
  await act(async () => goTo(view, form()))
  expect(await screen.findByText(/cards\.csv/)).toHaveTextContent('1 of 2 rows are valid')
  expect(previewPracticeImport).toHaveBeenCalledTimes(2)
  expect(vi.mocked(previewPracticeImport).mock.lastCall![0]).toBe(file)
})

it('keeps the whole book form, also where a new book would start from a topic', async () => {
  const create = vi.fn()
  const form = () => <BookCreator onCreate={create} />
  const view = render(<div key="start">{form()}</div>)
  fireEvent.change(screen.getByPlaceholderText(/Build intuition/), { target: { value: 'Enzymes from scratch' } })
  fireEvent.click(screen.getByRole('button', { name: 'Deep' }))
  fireEvent.change(screen.getByRole('combobox', { name: /Language/ }), { target: { value: 'ja' } })
  fireEvent.click(screen.getByRole('tab', { name: /Knowledge bases/ }))
  fireEvent.click(screen.getByRole('button', { name: /Lecture notes/ }))

  fireEvent.change(place(), { target: { value: '' } })
  goTo(view, form())

  expect(screen.getByRole('radio', { name: 'Create from materials' })).toBeChecked()
  expect(screen.getByText('1 selected')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Generate proposal' }))
  await waitFor(() => expect(create).toHaveBeenCalled())
  expect(create.mock.calls[0][0]).toMatchObject({
    user_intent: 'Enzymes from scratch', depth: 'deep', language: 'ja', source_mode: 'materials',
    source_refs: [{ label: 'Lecture notes' }],
  })
})

it('keeps the files of an upload and asks the other library about them', async () => {
  const form = () => (
    <AddMaterialsDialog mode="upload" destination={<SaveDestination />} onClose={vi.fn()} onDone={vi.fn()} />
  )
  const view = render(<div key="start">{form()}</div>)
  const input = view.container.ownerDocument.querySelector('input[type="file"]')!
  await act(async () => {
    fireEvent.change(input, { target: { files: [new File(['%PDF'], 'lesson.pdf')] } })
  })
  expect(await screen.findByText('lesson.pdf')).toBeInTheDocument()
  await waitFor(() => expect(checkReadingDuplicates).toHaveBeenCalledTimes(1))

  fireEvent.change(place(), { target: { value: 'ws_b' } })
  await act(async () => goTo(view, form()))
  expect(await screen.findByText('lesson.pdf')).toBeInTheDocument()
  await waitFor(() => expect(checkReadingDuplicates).toHaveBeenCalledTimes(2))
})
