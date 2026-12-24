import { act, renderHook, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { hydrateTopicSource, useTopicSourceLibrary } from '@/hooks/useTopicSourceLibrary'
import { apiFetch } from '@/lib/api'
import { workspaceName } from '@/components/learning/LibraryWorkspace'
import { initI18n } from '@/i18n/init'
import i18next from 'i18next'

vi.mock('@/lib/api', () => ({ apiUrl: (path: string) => path, apiFetch: vi.fn() }))
vi.mock('@/lib/partners-api', () => ({ listPartners: async () => [], getPartnerSessions: vi.fn() }))
vi.mock('@/lib/partner-groups-api', () => ({
  listPartnerGroups: async () => [],
  listPartnerGroupSessions: vi.fn(),
}))
initI18n('en')
const translate = (key: string) => key

it('uses global indexes and pins file expansion and book hydration to their source', async () => {
  window.history.replaceState({}, '', '/learning/books?dt_workspace=destination')
  const origin = { content_workspace_id: 'original', content_workspace_name: 'Original' }
  vi.mocked(apiFetch).mockImplementation(async url => {
    const path = new URL(String(url), 'http://localhost').pathname
    const data = path.endsWith('/files')
      ? { files: [{ name: 'lesson.pdf', type: 'file' }] }
      : path.endsWith('/spine')
        ? {
            spine: {
              chapters: [{ title: 'Vectors', learning_objectives: [], summary: 'Geometry' }],
            },
          }
        : {
            items: path.endsWith('/knowledge')
              ? [{ id: 'workspace:original:kb:notes', name: 'notes', ...origin }]
              : path.endsWith('/books')
                ? [{ id: 'book1', title: 'Vectors', ...origin }]
                : [],
            unavailable_workspaces: [],
          }
    return new Response(JSON.stringify(data), { status: 200 })
  })
  const { result } = renderHook(() => useTopicSourceLibrary(translate))
  await waitFor(() => expect(result.current.loading).toBe(false))
  const kb = result.current.library.knowledgeBases[0]
  await act(() => result.current.loadChildren(kb))
  expect(result.current.childLists[kb.key].error).toBe('')
  expect(result.current.childLists[kb.key].candidates[0]).toMatchObject({
    sourceId: 'lesson.pdf',
    content_workspace_id: 'original',
  })
  const book = await hydrateTopicSource(result.current.library.books[0])
  expect(book.available).toBe(true)
  expect(book.metadata?.content_workspace_id).toBe('original')
  const urls = vi
    .mocked(apiFetch)
    .mock.calls.map(call => new URL(String(call[0]), 'http://localhost'))
  expect(
    urls
      .filter(url => url.pathname.includes('source-library'))
      .every(url => url.searchParams.get('dt_workspace') === '')
  ).toBe(true)
  expect(
    urls
      .filter(url => /\/(files|spine)$/.test(url.pathname))
      .every(url => url.searchParams.get('dt_workspace') === 'original')
  ).toBe(true)
  expect(window.location.search).toBe('?dt_workspace=destination')
})

it('names the folder of a workspace file as the learner named it', async () => {
  vi.mocked(apiFetch).mockImplementation(async url => {
    const path = new URL(String(url), 'http://localhost').pathname
    const data = path.endsWith('/documents/list')
      ? { ok: true, entries: [{ path: 'Books', name: 'Books', is_dir: true }] }
      : path.endsWith('/workspace/registrations')
        ? { workspaces: [{ workspace_id: 'ws_1', display_name: '848 Cell biology' }] }
        : { items: [], unavailable_workspaces: [] }
    return new Response(JSON.stringify(data), { status: 200, headers: { 'content-type': 'application/json' } })
  })
  const original = globalThis.fetch
  globalThis.fetch = vi.mocked(apiFetch) as unknown as typeof fetch
  try {
    const { result } = renderHook(() => useTopicSourceLibrary(translate, 'ws_1'))
    await waitFor(() => expect(result.current.library.workspaceFiles).toHaveLength(1))
    expect(result.current.library.workspaceFiles![0]).toMatchObject({
      label: 'Books', detail: '', content_workspace_name: '848 Cell biology',
    })
  } finally {
    globalThis.fetch = original
  }
})

it('says where a material comes from in words that are translated', async () => {
  window.history.replaceState({}, '', '/learning/books')
  vi.mocked(apiFetch).mockImplementation(async url => {
    const path = new URL(String(url), 'http://localhost').pathname
    const data = path.endsWith('/files')
      ? { files: [{ name: 'lesson.pdf', type: 'file' }] }
      : { items: path.endsWith('/knowledge') ? [{ id: 'kb1', name: 'Lecture notes', content_workspace_id: '' }] : [], unavailable_workspaces: [] }
    return new Response(JSON.stringify(data), { status: 200 })
  })
  const inChinese = i18next.getFixedT('zh')
  const { result } = renderHook(() => useTopicSourceLibrary(inChinese))
  await waitFor(() => expect(result.current.library.knowledgeBases).toHaveLength(1))
  const kb = result.current.library.knowledgeBases[0]
  await act(() => result.current.loadChildren(kb))
  expect(result.current.childLists[kb.key].candidates[0].detail).toBe('Lecture notes 中的文件')
  // The account's own place has no name of the learner's; the service calls it in English.
  const name = workspaceName({ content_workspace_id: '', content_workspace_name: 'Account library' }, inChinese)
  expect(name).toBe('默认工作区')
})

it('shows a file that was added while the form stood open, and keeps the list when looking again fails', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const original = globalThis.fetch
  const folders: Record<string, string[]> = { '': ['a.pdf', 'unit'], unit: ['unit/1.pdf'] }
  let broken = false
  const listed = vi.fn()
  vi.mocked(apiFetch).mockImplementation(async (url, init) => {
    const path = new URL(String(url), 'http://localhost').pathname
    if (broken) return new Response('{}', { status: 503 })
    const folder = path.endsWith('/documents/list') ? JSON.parse(String(init?.body)).path : undefined
    if (path.endsWith('/source-library/books')) listed()
    const data = folder !== undefined
      ? { ok: true, entries: folders[folder].map(file => ({ path: file, name: file.split('/').pop(), is_dir: file === 'unit' })) }
      : path.endsWith('/workspace/registrations')
        ? { workspaces: [] }
        : { items: [], unavailable_workspaces: [] }
    return new Response(JSON.stringify(data), { status: 200, headers: { 'content-type': 'application/json' } })
  })
  globalThis.fetch = vi.mocked(apiFetch) as unknown as typeof fetch
  try {
    const { result } = renderHook(() => useTopicSourceLibrary(translate, 'ws_1'))
    const names = () => result.current.library.workspaceFiles!.map(item => item.label)
    await waitFor(() => expect(names()).toEqual(['a.pdf', 'unit']))
    const unit = result.current.library.workspaceFiles![1]
    await act(() => result.current.loadChildren(unit))

    folders[''].push('b.pdf')
    folders.unit.push('unit/2.pdf')
    act(() => void window.dispatchEvent(new Event('focus'))) // Right after the first look.
    await act(() => vi.advanceTimersByTimeAsync(5_000))
    expect(listed).toHaveBeenCalledTimes(1)
    act(() => void window.dispatchEvent(new Event('focus')))
    expect(result.current.loading).toBe(false)
    await waitFor(() => expect(names()).toEqual(['a.pdf', 'unit', 'b.pdf']))
    expect(result.current.childLists[unit.key].candidates.map(item => item.label)).toEqual(['1.pdf', '2.pdf'])

    broken = true
    await act(() => vi.advanceTimersByTimeAsync(5_000))
    act(() => void window.dispatchEvent(new Event('focus')))
    await act(() => vi.advanceTimersByTimeAsync(60_000))
    expect(names()).toEqual(['a.pdf', 'unit', 'b.pdf'])
    expect(result.current.childLists[unit.key]).toMatchObject({ error: '', candidates: [{}, {}] })
    expect(result.current.library.failures).toEqual([])
  } finally {
    globalThis.fetch = original
    vi.useRealTimers()
  }
})
