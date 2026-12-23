import { useState } from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { SourcesStep } from '@/components/space/learning/TopicWizardSteps'
import type { SourceCandidate, SourceLibrary } from '@/hooks/useTopicSourceLibrary'
import { initI18n } from '@/i18n/init'

const push = vi.hoisted(() => vi.fn())
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push }),
  usePathname: () => '/learning/books',
}))
const openWorkspaceFolder = vi.hoisted(() => vi.fn())
vi.mock('@/lib/workspaces-api', async original => ({
  ...(await original<typeof import('@/lib/workspaces-api')>()),
  openWorkspaceFolder,
}))
initI18n('en')
const source = (workspace: string, label: string): SourceCandidate => ({
  key: `${workspace}:book:1`,
  kind: 'book',
  sourceId: '1',
  label,
  detail: '',
  available: true,
  content_workspace_id: workspace,
  content_workspace_name: workspace || 'Default workspace',
})
const library: SourceLibrary = {
  readings: [],
  books: [source('', 'Original book'), source('Research', 'Research book')],
  notebooks: [],
  knowledgeBases: [],
  chats: [],
  questionSets: [],
  drafts: [],
  partners: [],
  failures: [],
}
function Picker() {
  const [selected, setSelected] = useState(new Set<string>())
  return (
    <SourcesStep
      library={library}
      loading={false}
      selected={selected}
      onToggle={key => setSelected(previous => new Set([...previous, key]))}
      childLists={{}}
      onExpand={vi.fn()}
    />
  )
}
it('shows all origins and preserves chosen sources while filtering and searching', () => {
  window.history.replaceState({}, '', '/learning/books?dt_workspace=destination')
  render(<Picker />)
  expect(screen.getByLabelText('Filter by workspace')).toHaveValue('*')
  fireEvent.click(screen.getByRole('tab', { name: /Books/ }))
  fireEvent.click(screen.getByRole('button', { name: /Original book/ }))
  fireEvent.change(screen.getByLabelText('Filter by workspace'), { target: { value: 'Research' } })
  expect(screen.queryByRole('button', { name: /Original book/ })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /Research book/ }))
  expect(screen.getByText('2 selected')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Filter by workspace'), { target: { value: '*' } })
  expect(screen.getByRole('button', { name: /Original book/ })).toHaveAttribute(
    'aria-pressed',
    'true'
  )
  fireEvent.change(screen.getByLabelText('Search materials'), { target: { value: 'Original' } })
  expect(screen.queryByRole('button', { name: /Research book/ })).not.toBeInTheDocument()
  expect(window.location.search).toBe('?dt_workspace=destination')
})

it('says how to bring in files of this computer when no folder is linked', () => {
  render(<Picker />)
  // The first tab is empty; it opens on the first one that is not.
  expect(screen.getByRole('tab', { name: /Books/ })).toHaveAttribute('aria-selected', 'true')
  fireEvent.click(screen.getByRole('tab', { name: /Knowledge bases/ }))
  expect(screen.getByText('Nothing here yet.')).toBeInTheDocument()
  expect(screen.getByText(/press “Add workspace” in the sidebar/)).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Search materials'), { target: { value: 'zzz' } })
  expect(screen.getByText('No matching materials')).toBeInTheDocument()
})

it('takes in a folder of this computer without leaving the form', async () => {
  // The way described led behind the dialog, to a sidebar that it covers.
  const pickWorkspaceDirectory = vi.fn(async () => 'D:\\Textbooks')
  Object.assign(window, { deepsteamDesktop: { pickWorkspaceDirectory } })
  openWorkspaceFolder.mockResolvedValue({ workspace_id: 'ws_books' })
  try {
    render(<Picker />)
    expect(screen.queryByText(/in the sidebar/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Use a folder on this computer' }))
    await waitFor(() => expect(push).toHaveBeenCalledOnce())
    expect(openWorkspaceFolder).toHaveBeenCalledWith('D:\\Textbooks')
    const next = new URL(push.mock.calls[0][0], 'http://local')
    expect(next.pathname).toBe('/learning/books')
    expect(next.searchParams.get('dt_workspace')).toBe('ws_books')
    expect(next.searchParams.get('create')).toBe('1')
  } finally {
    Reflect.deleteProperty(window, 'deepsteamDesktop')
  }
})

it('never shows an internal workspace id', () => {
  const file = { ...source('ws_60e71566aaa5561e8487acde9bd71a8d', 'Textbooks'), kind: 'workspace_directory' as const, content_workspace_name: undefined }
  render(
    <SourcesStep library={{ ...library, workspaceFiles: [file] }} loading={false} selected={new Set()} onToggle={vi.fn()} childLists={{}} onExpand={vi.fn()} />
  )
  expect(document.body.textContent).not.toContain('ws_60e7')
  expect(screen.queryByText(/press “Add workspace”/)).not.toBeInTheDocument()
})

it('says why a row cannot be chosen, and locks the rest once the limit is reached', () => {
  const file = (label: string, more: Partial<SourceCandidate> = {}): SourceCandidate => ({
    ...source('ws_1', label), key: label, kind: 'workspace_file', content_workspace_name: 'Textbooks', ...more,
  })
  const rows = [
    file('a.pdf'),
    file('b.pdf'),
    file('film.iso', { available: false, whyUnavailable: 'This kind of file cannot be read here.' }),
    file('unit', { kind: 'workspace_directory', selectable: false, expandable: true }),
  ]
  const onToggle = vi.fn()
  const { rerender } = render(
    <SourcesStep library={{ ...library, workspaceFiles: rows }} loading={false} selected={new Set(['a.pdf'])} full={1} onToggle={onToggle} childLists={{}} onExpand={vi.fn()} />
  )
  expect(screen.getByRole('button', { name: /^film\.iso/ })).toHaveTextContent('This kind of file cannot be read here.')
  expect(screen.getByRole('button', { name: /^film\.iso/ })).toBeDisabled()
  expect(screen.getByText(/^1 materials are the most that can be chosen/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /^b\.pdf/ })).toBeDisabled()
  // What is chosen can be taken out, and folders still open.
  expect(screen.getByRole('button', { name: /^a\.pdf/ })).toBeEnabled()
  expect(screen.getByRole('button', { name: /^unit/ })).toBeEnabled()
  rerender(
    <SourcesStep library={{ ...library, workspaceFiles: rows }} loading={false} selected={new Set()} onToggle={onToggle} childLists={{}} onExpand={vi.fn()} />
  )
  expect(screen.getByRole('button', { name: /^b\.pdf/ })).toBeEnabled()
})

it('offers no other place for something that has its place already', () => {
  const { rerender } = render(
    <SourcesStep library={library} loading={false} selected={new Set()} onToggle={vi.fn()} childLists={{}} onExpand={vi.fn()} />
  )
  expect(screen.getByText(/new content is saved to your chosen workspace/)).toBeInTheDocument()
  expect(screen.getByText(/press “Add workspace”/)).toBeInTheDocument()
  rerender(
    <SourcesStep library={library} loading={false} selected={new Set()} onToggle={vi.fn()} childLists={{}} onExpand={vi.fn()} placeIsOpen={false} />
  )
  expect(screen.queryByText(/new content is saved/)).not.toBeInTheDocument()
  expect(screen.queryByText(/press “Add workspace”/)).not.toBeInTheDocument()
})
