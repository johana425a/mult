import { beforeEach, expect, it, vi } from 'vitest'

const apiFetch = vi.hoisted(() => vi.fn())
const follow = vi.hoisted(() => vi.fn())
const progress = vi.hoisted(() => vi.fn())
const notify = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', async original => ({ ...(await original<typeof import('@/lib/api')>()), apiFetch }))
vi.mock('@/lib/notifications', async original => ({ ...(await original<typeof import('@/lib/notifications')>()), notify }))
vi.mock('@/lib/materials', async original => ({
  ...(await original<typeof import('@/lib/materials')>()), followMaterials: follow, materialProgress: progress,
}))

import { initI18n } from '@/i18n/init'
import { materialsTakeLong, tellWhenRead } from '@/lib/goal-materials'
import type { TopicSource, TopicSourceKind } from '@/lib/learning-api'
import { placeOfBookSource, placeOfMaterial } from '@/lib/material-places'
import type { PlaceInMaterial } from '@/lib/reading-place'

initI18n('en')
const source = (kind: TopicSourceKind, id: string, metadata: Record<string, unknown> = { content_workspace_id: 'w1' }): TopicSource => ({
  id: 'source_1', kind, source_id: id, label: 'Enzymes', excerpt: '', position: 0, available: true, metadata, created_at: 0,
})
const at = async (kind: TopicSourceKind, id: string, metadata?: Record<string, unknown>) => {
  const place = await placeOfMaterial('p1', source(kind, id, metadata))
  return 'route' in place ? place.route : place
}
const reply = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status })
const there = (...first: string[]): PlaceInMaterial => ({ name: '', label: '', first, last: first })

beforeEach(() => {
  vi.clearAllMocks()
  window.history.replaceState(null, '', '/learning/mastery/p1?dt_workspace=here')
})

it('knows the page of each kind of material, in the workspace where it lives', async () => {
  expect(await at('book', 'b1')).toBe('/learning/books/b1?dt_workspace=w1')
  expect(await at('notebook', 'n1')).toBe('/notebooks/n1?dt_workspace=w1')
  expect(await at('knowledge_base', 'account:kb:生化')).toBe(`/knowledge-bases/${encodeURIComponent('account:kb:生化')}?dt_workspace=w1`)
  expect(await at('cowriter', 'd1')).toBe('/co-writer/d1?dt_workspace=w1')
  expect(await at('question_bank', '12')).toBe('/space/questions?question=12&dt_workspace=w1')
  expect(await at('partner_group', 'g1:web-1')).toMatch(/^\/partners\/groups\/g1\?/)
  expect(await at('chat', 'partner:p1:web-1')).toMatch(/^\/partners\/p1\?/)
  // The default workspace has an empty name; it is not the one the learner is in.
  expect(await at('book', 'b1', { content_workspace_id: '' })).toBe('/learning/books/b1?dt_workspace=')
  expect(apiFetch).not.toHaveBeenCalled()
})

it('opens a conversation where it was held', async () => {
  apiFetch.mockResolvedValueOnce(reply({ session_id: 's1', preferences: {} }))
  expect(await at('chat', 's1')).toBe('/chat/s1?dt_workspace=w1')
  expect(apiFetch.mock.calls[0][0]).toContain('dt_workspace=w1')
  apiFetch.mockResolvedValueOnce(reply({ session_id: 's2', preferences: { workspace_mode: 'mastery_path', mastery_path_id: 'p2' } }))
  expect(await at('chat', 's2')).toBe('/learning/mastery/p2/sessions/s2?dt_workspace=w1')
  apiFetch.mockResolvedValueOnce(reply({ detail: 'Session not found' }, 404))
  await expect(at('chat', 's3')).rejects.toBeDefined()
})

it('opens a document of the reading library in the reader', async () => {
  const own = { workspace_id: 'rw_1', title: 'Enzymes', updated_at: 1, tabs: [{ material: { material_id: 'rm_1' } }] }
  apiFetch.mockResolvedValueOnce(reply({ workspaces: [own] }))
  expect(await at('workspace_file', 'rm_1', { content_workspace_id: 'w1', material_id: 'rm_1', path: 'Enzymes' })).toBe('/learning/reading/rw_1?dt_workspace=w1')
  expect(apiFetch.mock.calls[0][0]).toContain('dt_workspace=w1')
})

it('opens it in the reader at the page that was asked for', async () => {
  const own = { workspace_id: 'rw_1', title: 'Enzymes', updated_at: 1, tabs: [{ material: { material_id: 'rm_1' } }] }
  const document = source('workspace_file', 'rm_1', { content_workspace_id: 'w1', material_id: 'rm_1', path: 'Enzymes' })
  const left = vi.fn()
  apiFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    if (!url.includes('/position')) return reply({ workspaces: [own] })
    left(url, JSON.parse(String(init?.body)))
    return reply({ locator: 1, source_anchor: '', percentage: 0, updated_at: 1 })
  })
  const route = { route: '/learning/reading/rw_1?dt_workspace=w1' }
  expect(await placeOfMaterial('p1', document, there('page', '91'))).toEqual(route)
  expect(left).toHaveBeenLastCalledWith('/api/reading/materials/rm_1/position?dt_workspace=w1', { locator: 91, source_anchor: '' })
  // The chapter of an e-book has a name, and its number beside it.
  expect(await placeOfMaterial('p1', document, there('section', 'Summary', '8'))).toEqual(route)
  expect(left).toHaveBeenLastCalledWith(expect.anything(), { locator: 8, source_anchor: '' })
  left.mockClear()
  expect(await placeOfMaterial('p1', document)).toEqual(route)
  expect(await placeOfMaterial('p1', document, there('lines', '12-40'))).toEqual(route)
  expect(left).not.toHaveBeenCalled()
  // The page may be gone. The document is still worth opening.
  apiFetch.mockImplementation(async (url: string) => url.includes('/position') ? reply({ detail: 'out of range' }, 400) : reply({ workspaces: [own] }))
  expect(await placeOfMaterial('p1', document, there('page', '91'))).toEqual(route)
})

it('shows a file of a folder beside the goal, or says why it is not there', async () => {
  const file = { workspace_id: 'here', path: 'a.pdf' }
  apiFetch.mockResolvedValueOnce(reply({ item: { filename: 'a.pdf', mime_type: 'application/pdf', url: '/files/a.pdf', size_bytes: 7 } }))
  expect(await at('workspace_file', 'a.pdf', file)).toEqual({ file: { filename: 'a.pdf', mimeType: 'application/pdf', url: '/files/a.pdf', size: 7 } })
  expect(apiFetch).toHaveBeenCalledWith(expect.stringContaining('/api/mastery-paths/topics/p1/sources/source_1/open'), expect.objectContaining({ method: 'POST' }))
  apiFetch.mockResolvedValueOnce(reply({ item: { filename: 'a.pdf', mime_type: 'application/pdf', url: '/files/a.pdf', size_bytes: 7 } }))
  expect(await placeOfMaterial('p1', source('workspace_file', 'a.pdf', file), there('page', '12'))).toMatchObject({ file: { url: '/files/a.pdf', page: 12 } })
  apiFetch.mockResolvedValueOnce(reply({ detail: { code: 'workspace_document_gone' } }, 404))
  await expect(at('workspace_file', 'a.pdf', file)).rejects.toThrow(/cannot be found/)
})

it('opens a document of a knowledge base at its page', async () => {
  const item = { filename: 'a.pdf', mime_type: 'application/pdf', url: '/files/a.pdf', size_bytes: 7 }
  apiFetch.mockImplementation(async () => reply({ item }))
  const place = { ...there('page', '12'), name: 'unit 1/a.pdf' }
  const shown = { file: { filename: 'a.pdf', mimeType: 'application/pdf', url: '/files/a.pdf', size: 7, page: 12 } }
  const asked = () => JSON.parse(apiFetch.mock.lastCall?.[1].body)
  expect(await placeOfMaterial('p1', source('knowledge_base', 'account:kb:bio'), place)).toEqual(shown)
  expect(asked()).toEqual({ name: 'unit 1/a.pdf' })
  // One that was picked out of a base is the only one there.
  const picked = { content_workspace_id: 'w1', kb_name: 'account:kb:bio', path: 'unit 1/a.pdf' }
  expect(await placeOfMaterial('p1', source('file', 'unit 1/a.pdf', picked), place)).toEqual(shown)
  expect(asked()).toEqual({})
  expect(await at('file', 'unit 1/a.pdf', picked)).toMatchObject({ file: { filename: 'a.pdf' } })
  // A book without pages opens at the chapter.
  const chapter = { ...there('section', 'Energy', '8'), name: 'cells.epub' }
  const opened = await placeOfMaterial('p1', source('knowledge_base', 'account:kb:bio'), chapter)
  expect(opened).toMatchObject({ file: { heading: 'Energy' } })
  expect(opened).not.toMatchObject({ file: { page: expect.anything() } })
})

it('opens what a book was written from in the same way', async () => {
  apiFetch.mockResolvedValueOnce(reply({ item: { filename: 'a.pdf', mime_type: 'application/pdf', url: '/files/a.pdf', size_bytes: 7 } }))
  expect(await placeOfBookSource('b1', 'book-source-0', there('page', '12'))).toEqual({
    file: { filename: 'a.pdf', mimeType: 'application/pdf', url: '/files/a.pdf', size: 7, page: 12 },
  })
  expect(apiFetch).toHaveBeenCalledWith(expect.stringContaining('/api/books/b1/sources/book-source-0/open'), expect.objectContaining({ method: 'POST' }))
  const own = { workspace_id: 'rw_1', title: 'Enzymes', updated_at: 1, tabs: [{ material: { material_id: 'rm_1' } }] }
  apiFetch.mockResolvedValueOnce(reply({ reading: { material_id: 'rm_1', title: 'Enzymes', workspace_id: 'w1' } }))
  apiFetch.mockResolvedValueOnce(reply({ workspaces: [own] }))
  apiFetch.mockResolvedValueOnce(reply({ locator: 3, source_anchor: '', percentage: 0, updated_at: 1 }))
  expect(await placeOfBookSource('b1', 'book-source-1', there('page', '3'))).toEqual({ route: '/learning/reading/rw_1?dt_workspace=w1' })
  expect(apiFetch).toHaveBeenLastCalledWith('/api/reading/materials/rm_1/position?dt_workspace=w1', expect.objectContaining({ body: expect.stringContaining('"locator":3') }))
  apiFetch.mockResolvedValueOnce(reply({ detail: { code: 'workspace_document_gone' } }, 404))
  await expect(placeOfBookSource('b1', 'book-source-0')).rejects.toThrow(/cannot be found/)
})

it('lets an outline wait only for files that take long', async () => {
  vi.useFakeTimers()
  const files = [source('workspace_file', 'a.pdf'), source('notebook', 'n1')]
  const takes = async (...said: Array<[string, number | null]>) => {
    progress.mockReset()
    for (const [state, seconds_left] of said) progress.mockResolvedValueOnce([{ state, seconds_left }])
    progress.mockResolvedValue([{ state: 'reading', seconds_left: null }])
    const answer = materialsTakeLong('p1', files)
    await vi.runAllTimersAsync()
    return answer
  }
  expect(await takes(['reading', 600])).toBe(true)
  expect(await takes(['reading', 20])).toBe(false)
  expect(await takes(['ready', null])).toBe(false)
  expect(progress.mock.calls[0][0]).toHaveLength(1)
  expect(progress.mock.calls[0][1]).toEqual({ whole: true, pathId: 'p1' })
  // Its first pages have not been read yet.
  expect(await takes(['reading', null], ['reading', null], ['reading', 600])).toBe(true)
  expect(await takes(['reading', null], ['ready', null])).toBe(false)
  expect(await takes()).toBe(true)
  expect(progress.mock.calls.length).toBeLessThan(15)
  progress.mockReset()
  progress.mockRejectedValue(new Error('offline'))
  expect(await materialsTakeLong('p1', files)).toBe(false)
  expect(await materialsTakeLong('p1', [source('notebook', 'n1')])).toBe(false)
  vi.useRealTimers()
})

it('tells the learner once that everything has been read, unless they are looking at the goal', async () => {
  const files = [source('workspace_file', 'a.pdf')]
  let end: (rows: unknown[]) => void = () => {}
  const wait = () => follow.mockImplementationOnce(() => new Promise(resolve => { end = resolve }))
  wait()
  const told = tellWhenRead('p1', 'Biochemistry', files)
  expect(follow).toHaveBeenCalledWith(files, { whole: true, pathId: 'p1' })
  await tellWhenRead('p1', 'Biochemistry', files)
  expect(follow).toHaveBeenCalledTimes(1)
  window.history.replaceState(null, '', '/notebooks?dt_workspace=here')
  end([{ state: 'ready' }])
  await told
  expect(notify).toHaveBeenCalledWith('All materials of “Biochemistry” have been read.', {
    link: { label: 'Open', href: '/learning/mastery/p1?dt_workspace=here' },
  })
  notify.mockClear()
  wait()
  const seen = tellWhenRead('p1', 'Biochemistry', files)
  window.history.replaceState(null, '', '/learning/mastery/p1?dt_workspace=here')
  end([{ state: 'ready' }])
  await seen
  expect(notify).not.toHaveBeenCalled()
})
