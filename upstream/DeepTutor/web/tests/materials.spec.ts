import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const apiFetch = vi.fn()
vi.mock('@/lib/api', async original => ({
  ...(await original<typeof import('@/lib/api')>()),
  apiFetch: (...args: unknown[]) => apiFetch(...args),
}))

import { useMaterialProgress } from '@/hooks/useMaterialProgress'
import { fileSource, type SourceCandidate } from '@/hooks/useTopicSourceLibrary'
import { draftSourceKey, isDraftSource } from '@/lib/book-draft-inputs'
import type { TopicSourceInput } from '@/lib/learning-api'
import {
  aboutTime,
  followMaterials,
  isUnusable,
  materialNote,
  type MaterialProgress,
} from '@/lib/materials'

const fill = (text: string, values: Record<string, unknown> = {}) =>
  text.replace(/\{\{(\w+)\}\}/g, (_, name) => String(values[name]))
const row = (more: Partial<MaterialProgress>): MaterialProgress => ({
  state: 'ready', units_read: 0, unit_count: 0, format: 'pdf', recognized: false,
  empty: false, pictures: false, seconds_left: null, error: '', ...more,
})
const said = (more: Partial<MaterialProgress>) => materialNote(row(more), fill)?.text

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  vi.useRealTimers()
  apiFetch.mockReset()
})

it('says what a file costs, how far it is, and why it cannot be used', () => {
  expect(said({})).toBeUndefined()
  expect(said({ state: 'waiting', recognized: true, seconds_left: 840 })).toBe(
    'Scanned pages. Recognizing their text takes about 14 min the first time they are used.'
  )
  expect(said({ state: 'waiting' })).toMatch(/^A long document\. Reading it takes a while/)
  const scan = { recognized: true, units_read: 36, unit_count: 300 }
  expect(said({ state: 'reading', ...scan, seconds_left: 530 })).toBe(
    'Recognizing text · 36 of 300 pages · about 9 min left'
  )
  // The parts of a Word file are no pages.
  expect(said({ state: 'reading', format: 'docx', units_read: 1, unit_count: 4 })).toBe('Being read · 25%')
  expect(said({ state: 'reading' })).toBe('Being read')
  const base = { format: 'documents', units_read: 3, unit_count: 12 }
  expect(said({ state: 'reading', ...base, seconds_left: 130 })).toBe('Being read · 3 of 12 documents · about 2 min left')
  expect(said({ state: 'failed', error: 'workspace_document_locked' })).toMatch(/protected with a password/)
  expect(said({ state: 'failed', error: 'workspace_document_gone' })).toMatch(/cannot be found/)
  expect(said({ state: 'failed', error: 'Traceback (most recent call last)' })).toMatch(/could not be read just now/)
  expect(said({ state: 'failed', ...scan })).toBe('Only the first 36 of 300 pages could be read.')
  // Its reading ended before the document did (issue 62).
  expect(said({ units_read: 40, unit_count: 120 })).toBe('Only the first 40 of 120 pages could be read.')
  expect(said({ units_read: 120, unit_count: 120 })).toBeUndefined()
  // It is no file that has to be taken out: a search still finds something in it.
  expect(said({ state: 'failed', ...base, error: 'workspace_document_locked' })).toMatch(/^None of its documents/)
  expect(isUnusable(row({ state: 'failed', ...base }))).toBe(false)
  expect(said({ empty: true })).toBe('This file has no text to read.')
  expect(said({ empty: true, pictures: true })).toMatch(/Only its pictures/)
})

it('gives a time as exact as the guess behind it', () => {
  expect([20, 40, 600, 3400, 3600, 5000, 9000].map(seconds => aboutTime(seconds, fill))).toEqual([
    'less than a minute', 'about 1 min', 'about 10 min', 'about 57 min', 'about 1 h',
    'about 1 h 20 min', 'about 2 h 30 min',
  ])
})

it('takes a file for unusable only when nothing of it is there', () => {
  expect(isUnusable(row({ state: 'failed' }))).toBe(true)
  expect(isUnusable(row({ state: 'failed', units_read: 3 }))).toBe(false)
  expect(isUnusable(row({ empty: true }))).toBe(true)
  expect(isUnusable(row({ empty: true, pictures: true }))).toBe(false)
  expect(isUnusable(row({ state: 'reading', empty: true }))).toBe(false)
})

const file: TopicSourceInput = {
  kind: 'workspace_file', source_id: 'a.pdf', label: 'a.pdf', excerpt: 'x'.repeat(9000),
  metadata: { workspace_id: 'lesson', path: 'a.pdf' },
}
const answer = (...materials: MaterialProgress[]) => new Response(JSON.stringify({ materials }))

it('asks until a file is read, also while the local service starts again', async () => {
  apiFetch
    .mockResolvedValueOnce(answer(row({ state: 'reading' })))
    .mockRejectedValueOnce(new TypeError('Failed to fetch'))
    .mockResolvedValueOnce(answer(row({ state: 'waiting' })))
    .mockResolvedValueOnce(answer(row({})))
  const heard = vi.fn()
  const read = followMaterials([file], { whole: true, workspaceId: 'lesson', onProgress: heard })
  await vi.runAllTimersAsync()
  expect((await read)[0].state).toBe('ready')
  expect(heard.mock.calls.map(([rows]) => rows[0].state)).toEqual(['reading', 'waiting', 'ready'])
  const [url, init] = apiFetch.mock.calls[0]
  expect(url).toContain('dt_workspace=lesson')
  // The server refuses an excerpt of more than 8,000 characters.
  expect(JSON.parse(init.body)).toEqual({
    whole: true,
    sources: [{ kind: 'workspace_file', source_id: 'a.pdf', label: 'a.pdf', metadata: file.metadata }],
  })
})

it('asks about all knowledge bases together until each of them is read', async () => {
  const base = (name: string): TopicSourceInput => ({ kind: 'knowledge_base', source_id: name, label: name })
  const files = [base('large'), file, base('small')]
  apiFetch
    .mockResolvedValueOnce(answer(row({ state: 'reading' }), row({}), row({})))
    .mockResolvedValueOnce(answer(row({}), row({})))
  const read = followMaterials(files, { whole: true, pathId: 'p1', goal: 'enzymes' })
  await vi.runAllTimersAsync()
  await read
  const asked = apiFetch.mock.calls.map(([, init]) => JSON.parse(init.body))
  // Alone, the large one would get the room of the small one and read more than is used.
  expect(asked.map(({ sources }) => sources.map(({ label }: TopicSourceInput) => label)))
    .toEqual([['large', 'a.pdf', 'small'], ['large', 'small']])
  expect(asked[1]).toMatchObject({ path_id: 'p1', goal: 'enzymes', whole: true })

  apiFetch.mockResolvedValue(answer(row({}), row({})))
  const { rerender } = renderHook(
    ({ items }) => useMaterialProgress(items, true, 'p1'),
    { initialProps: { items: [{ key: 'large', source: files[0] }] } }
  )
  await act(() => vi.runAllTimersAsync())
  rerender({ items: [{ key: 'large', source: files[0] }, { key: 'small', source: files[2] }] })
  await act(() => vi.runAllTimersAsync())
  expect(JSON.parse(apiFetch.mock.lastCall?.[1].body).sources).toHaveLength(2)
})

it('only looks at a long file while the learner is choosing, and stops when they leave', async () => {
  apiFetch.mockResolvedValue(answer(row({ state: 'waiting' })))
  await followMaterials([file], { whole: false })
  expect(apiFetch).toHaveBeenCalledTimes(1)
  apiFetch.mockResolvedValue(answer(row({ state: 'reading' })))
  const left = new AbortController()
  const read = followMaterials([file], { whole: true, signal: left.signal })
  const ended = expect(read).rejects.toBeDefined()
  await vi.advanceTimersByTimeAsync(6000)
  left.abort()
  await ended
  const asked = apiFetch.mock.calls.length
  await vi.advanceTimersByTimeAsync(20000)
  expect(apiFetch).toHaveBeenCalledTimes(asked)
})

it('does not try a refused file again while others are still being read', async () => {
  const [scan, locked, more] = ['scan.pdf', 'locked.pdf', 'c.pdf'].map(path => ({
    ...file, source_id: path, label: path, metadata: { workspace_id: 'lesson', path },
  }))
  const refused = row({ state: 'failed', error: 'workspace_document_locked' })
  apiFetch
    .mockResolvedValueOnce(answer(row({ state: 'reading' }), refused))
    .mockResolvedValueOnce(answer(row({ state: 'reading', units_read: 1 })))
    .mockResolvedValueOnce(answer(row({ state: 'waiting' })))
  const { result, rerender } = renderHook(
    ({ items }) => useMaterialProgress(items, false),
    { initialProps: { items: [scan, locked].map(source => ({ key: source.label, source })) } }
  )
  const asked = () => apiFetch.mock.calls.map(([, init]) =>
    JSON.parse(init.body).sources.map((source: TopicSourceInput) => source.label))
  await act(() => vi.runAllTimersAsync())
  expect(asked()).toEqual([['scan.pdf', 'locked.pdf'], ['scan.pdf'], ['scan.pdf']])
  expect(result.current.get('locked.pdf')).toEqual(refused)
  expect(result.current.get('scan.pdf')?.state).toBe('waiting')

  // Nor when another one is chosen.
  apiFetch.mockResolvedValue(answer(row({})))
  rerender({ items: [scan, locked, more].map(source => ({ key: source.label, source })) })
  await act(() => vi.runAllTimersAsync())
  expect(asked().slice(3)).toEqual([['c.pdf']])
  expect([...result.current.keys()].sort()).toEqual(['c.pdf', 'locked.pdf', 'scan.pdf'])
})

it('finds a saved file in the picker again', () => {
  const candidate = (more: Partial<SourceCandidate>): SourceCandidate => ({
    key: '', kind: 'reading', sourceId: '', label: 'Enzymes.pdf', detail: '', available: true, ...more,
  })
  const reading = candidate({ key: '["","reading","rm_1"]', sourceId: 'rm_1', content_workspace_id: '' })
  const inFolder = candidate({
    key: '["lesson","workspace_file","unit/a.pdf"]', kind: 'workspace_file', sourceId: 'unit/a.pdf',
    path: 'unit/a.pdf', label: 'a.pdf', content_workspace_id: 'lesson',
  })
  for (const item of [reading, inFolder]) {
    const source = fileSource(item)!
    expect(source.kind).toBe('workspace_file')
    expect(draftSourceKey(source)).toBe(item.key)
    expect(isDraftSource(source, item)).toBe(true)
  }
  expect(fileSource(reading)!.metadata).toMatchObject({ material_id: 'rm_1', path: 'Enzymes.pdf' })
  expect(fileSource(candidate({ kind: 'notebook' }))).toBeNull()
  // A talk with a partner is listed without a workspace.
  expect(draftSourceKey({ kind: 'chat', source_id: 'partner:p1:web', label: 'x', metadata: {} })).toBe('chat:partner:p1:web')
})
