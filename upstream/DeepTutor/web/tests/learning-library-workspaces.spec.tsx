import React from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { SaveDestination, useLearningCreation, useLibraryFilter } from '@/components/learning/LibraryWorkspace'
import { useFormDraft } from '@/hooks/useFormDraft'

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  query: '',
  workspaces: [] as Array<{ workspace_id: string; display_name: string; status: string; archived?: boolean }>,
}))
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
  usePathname: () => '/learning/books',
  useSearchParams: () => new URLSearchParams(mocks.query),
}))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
vi.mock('@/hooks/useChatWorkspaces', () => ({ useChatWorkspaces: () => ({ workspaces: mocks.workspaces, error: '' }) }))

function Creation({ open }: { open: () => void }) {
  const creation = useLearningCreation(open)
  return <><button onClick={creation.begin}>New</button><SaveDestination /></>
}
const pressNew = () => fireEvent.click(screen.getByRole('button', { name: 'New' }))
const place = () => screen.queryByLabelText('Save to workspace') as HTMLSelectElement | null

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  sessionStorage.clear()
  mocks.query = ''
  mocks.workspaces = [{ workspace_id: 'other', display_name: 'Other', status: 'ready' }]
  window.history.replaceState({}, '', '/learning/books')
})

it('starts at once, without a question before the form', () => {
  const open = vi.fn()
  render(<Creation open={open} />)
  pressNew()
  expect(open).toHaveBeenCalledOnce()
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(mocks.push).not.toHaveBeenCalled()
})
it('names the place in the form, and goes to the chosen one the next time too', () => {
  const open = vi.fn()
  render(<Creation open={open} />)
  expect(place()!.value).toBe('')
  fireEvent.change(place()!, { target: { value: 'other' } })
  expect(mocks.push).toHaveBeenLastCalledWith('/learning/books?create=1&dt_workspace=other')
  pressNew()
  expect(mocks.push).toHaveBeenCalledTimes(2)
  expect(mocks.push).toHaveBeenLastCalledWith('/learning/books?create=1&dt_workspace=other')
  expect(open).not.toHaveBeenCalled()
})
it('forgets a place that is gone', () => {
  const open = vi.fn()
  const view = render(<Creation open={open} />)
  fireEvent.change(place()!, { target: { value: 'other' } })
  mocks.push.mockClear()
  mocks.workspaces = [{ workspace_id: 'other', display_name: 'Other', status: 'invalid' }]
  view.rerender(<Creation open={open} />)
  pressNew()
  expect(open).toHaveBeenCalledOnce()
  expect(mocks.push).not.toHaveBeenCalled()
})
it('says nothing about places while there is only one, or while a course decides', () => {
  const view = render(<Creation open={vi.fn()} />)
  mocks.query = 'course=c1'
  view.rerender(<Creation open={vi.fn()} />)
  expect(place()).toBeNull()
  mocks.query = ''
  mocks.workspaces = []
  view.rerender(<Creation open={vi.fn()} />)
  expect(place()).toBeNull()
})
it('opens creation after client navigation even before window.location reflects the new query', async () => {
  const open = vi.fn()
  const view = render(<Creation open={open} />)
  mocks.query = 'create=1&dt_workspace=other'
  view.rerender(<Creation open={open} />)
  await waitFor(() => expect(open).toHaveBeenCalledOnce())
  expect(mocks.replace).toHaveBeenCalledWith('/learning/books?dt_workspace=other', { scroll: false })
})

it('filters rows of several workspaces without changing where writes go', () => {
  const rows = [
    { id: 1, question: 'Original question', content_workspace_id: '', content_workspace_name: 'Default workspace' },
    { id: 1, question: 'Other question', content_workspace_id: 'other', content_workspace_name: 'Other' },
  ]
  function Library() {
    const { rows: shown, control } = useLibraryFilter(rows)
    return <>{control}{shown.map(row => <p key={row.content_workspace_id}>{row.question}</p>)}</>
  }
  render(<Library />)
  fireEvent.change(screen.getByLabelText('Filter by workspace'), { target: { value: 'other' } })
  expect(screen.queryByText('Original question')).toBeNull()
  expect(screen.getByText('Other question')).toBeInTheDocument()
  expect(mocks.push).not.toHaveBeenCalled()
  expect(window.location.search).toBe('')
})

function Draft({ saved, onUse }: { saved?: string; onUse?: () => void }) {
  const [text, change, forget] = useFormDraft('goal', saved)
  return <><input aria-label="goal" value={text} onChange={event => change(event.target.value)} /><button onClick={() => { forget(); onUse?.() }}>Create</button></>
}
const goal = () => (screen.getByLabelText('goal') as HTMLInputElement).value
it('keeps what was typed when the form is closed, until it has been used', () => {
  const first = render(<Draft />)
  fireEvent.change(screen.getByLabelText('goal'), { target: { value: 'Learn enzymes' } })
  first.unmount()
  const second = render(<Draft />)
  expect(goal()).toBe('Learn enzymes')
  fireEvent.click(screen.getByRole('button', { name: 'Create' }))
  second.unmount()
  render(<Draft />)
  expect(goal()).toBe('')
})
it('leaves the draft alone while something saved is edited', () => {
  const first = render(<Draft saved="A saved goal" />)
  fireEvent.change(screen.getByLabelText('goal'), { target: { value: 'Changed' } })
  first.unmount()
  render(<Draft />)
  expect(goal()).toBe('')
})
