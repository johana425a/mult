import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { expect, it, vi } from 'vitest'
import { WorkspaceNavigation } from '@/components/workspaces/WorkspaceNavigation'
import { WorkspaceRuntimeBoundary } from '@/components/workspaces/WorkspaceRuntimeBoundary'
import * as routes from '@/lib/learning-routes'
import { navigateTask, selectWorkspace } from '@/lib/workspace-scope'
import { invalidateClientCache, withClientCache } from '@/lib/client-cache'

const fixture = vi.hoisted(() => ({ push: vi.fn(), query: new URLSearchParams() }))
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: fixture.push }),
  useSearchParams: () => fixture.query,
}))

it('keeps the active folder when following an unscoped feature link', () => {
  window.history.replaceState(null, '', '/chat?dt_workspace=physics')
  render(<><WorkspaceNavigation /><a href="/learning/books">Books in this workspace</a></>)
  fireEvent.click(screen.getByText('Books in this workspace'))
  expect(fixture.push).toHaveBeenCalledWith('/learning/books?dt_workspace=physics')
})

it('leaves a link to a place on this page to the page', () => {
  // The address has no workspace yet, as after the first message of a conversation.
  window.history.replaceState(null, '', '/learning/reading/w/sessions/s')
  fixture.push.mockClear()
  const followed = vi.fn()
  document.addEventListener('click', followed)
  render(<><WorkspaceNavigation /><a href="#dt-material-aaaaaaaa-locator-7">page 7</a></>)
  fireEvent.click(screen.getByText('page 7'))
  document.removeEventListener('click', followed)
  expect(fixture.push).not.toHaveBeenCalled()
  expect(followed).toHaveBeenCalledOnce()
})

it('preserves an explicit default-workspace binding instead of inheriting another folder', async () => {
  window.history.replaceState(null, '', '/chat?dt_workspace=physics')
  render(<><WorkspaceNavigation /><a href="/learning/books?book_id=saved&dt_workspace=">Saved default book</a></>)
  fireEvent.click(screen.getByText('Saved default book'))
  await act(async () => {})
  expect(fixture.push).toHaveBeenCalledWith('/learning/books?book_id=saved&dt_workspace=')
})

it('opens a goal, a folder and a book of the default workspace there, also from another workspace', async () => {
  window.history.replaceState(null, '', '/learning/mastery?dt_workspace=physics')
  const links = [
    routes.masteryTopicRoute('p1', ''),
    routes.masterySessionRoute('p1', 's1', ''),
    routes.readingFolderRoute('rw_1', ''),
    routes.readingCollectionRoute('rw_1', ''),
    routes.readingSessionRoute('rw_1', 's1', ''),
    routes.bookRoute('b1', 'page', ''),
    routes.watchingRoute('s1', ''),
  ]
  render(<><WorkspaceNavigation />{links.map((href, at) => <a key={href} href={href}>{`link ${at}`}</a>)}</>)
  for (const [at, href] of links.entries()) {
    fixture.push.mockClear()
    fireEvent.click(screen.getByText(`link ${at}`))
    await act(async () => {})
    expect(new URL(href, window.location.origin).searchParams.get('dt_workspace')).toBe('')
    expect(fixture.push).toHaveBeenCalledExactlyOnceWith(href)
  }
})

it('leads to the workspace of the page when a route is given none, and leaves it out for one who adds it', () => {
  window.history.replaceState(null, '', '/learning?dt_workspace=physics')
  expect(routes.masteryTopicRoute('p1')).toBe('/learning/mastery/p1?dt_workspace=physics')
  expect(routes.masteryTopicRoute('p1', undefined)).toBe('/learning/mastery/p1?dt_workspace=physics')
  expect(routes.masterySessionsRoute('p1', undefined, null)).toBe('/learning/mastery/p1/sessions')
  window.history.replaceState(null, '', '/learning')
  expect(routes.masteryTopicRoute('p1')).toBe('/learning/mastery/p1')
})

it('inherits task scope in programmatic feature navigation without storing a global preference', () => {
  window.history.replaceState(null, '', '/chat?dt_workspace=physics')
  navigateTask('/learning', fixture.push)
  expect(fixture.push).toHaveBeenCalledWith('/learning?dt_workspace=physics')
  expect(sessionStorage.getItem('deeptutor:workspace')).toBeNull()
})

it('waits for draft persistence and uses client navigation for cross-workspace links', async () => {
  window.history.replaceState(null, '', '/chat?dt_workspace=first')
  let saved!: () => void
  const saving = new Promise<void>(resolve => { saved = resolve })
  const save = (event: Event) => (event as CustomEvent<Promise<void>[]>).detail.push(saving)
  window.addEventListener('deeptutor:before-workspace-switch', save)
  render(<><WorkspaceNavigation /><a href="/chat?dt_workspace=second">Second workspace</a></>)
  fireEvent.click(screen.getByText('Second workspace'))
  expect(fixture.push).not.toHaveBeenCalled()
  await act(async () => saved())
  expect(fixture.push).toHaveBeenCalledWith('/chat?dt_workspace=second')
  // A real document navigation would change location; only the router is called.
  expect(window.location.search).toBe('?dt_workspace=first')
  window.removeEventListener('deeptutor:before-workspace-switch', save)
})

it('lets the latest navigation win when several switches await a draft', async () => {
  render(<WorkspaceNavigation />)
  const first = selectWorkspace('first', '/chat')
  const second = selectWorkspace('second', '/learning')
  await Promise.all([first, second])
  expect(fixture.push).toHaveBeenCalledExactlyOnceWith('/learning?dt_workspace=second')
})

it('resets content for query-only switches and back navigation, but retains it within one workspace', () => {
  function Content() {
    const [value, setValue] = useState('')
    return <input aria-label="Local state" value={value} onChange={event => setValue(event.target.value)} />
  }
  fixture.query = new URLSearchParams('dt_workspace=first')
  const view = render(<WorkspaceRuntimeBoundary><Content /></WorkspaceRuntimeBoundary>)
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'First workspace only' } })
  fixture.query = new URLSearchParams('dt_workspace=first&tab=files')
  view.rerender(<WorkspaceRuntimeBoundary><Content /></WorkspaceRuntimeBoundary>)
  expect(screen.getByRole('textbox')).toHaveValue('First workspace only')
  for (const scope of ['second', 'first']) {
    fixture.query = new URLSearchParams(`dt_workspace=${scope}`)
    view.rerender(<WorkspaceRuntimeBoundary><Content /></WorkspaceRuntimeBoundary>)
    expect(screen.getByRole('textbox')).toHaveValue('')
  }
})

it('does not let invalidated in-flight requests overwrite fresh cache entries', async () => {
  let finishOld!: (value: string) => void
  const old = withClientCache('scope-regression', () => new Promise<string>(resolve => { finishOld = resolve }))
  invalidateClientCache('scope-regression')
  await withClientCache('scope-regression', async () => 'fresh')
  finishOld('stale')
  await old
  expect(await withClientCache('scope-regression', async () => 'unexpected')).toBe('fresh')
})
