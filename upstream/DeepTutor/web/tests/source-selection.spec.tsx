import { act, renderHook } from '@testing-library/react'
import { expect, it } from 'vitest'
import { useSourceSelection } from '@/hooks/useSourceSelection'
import type { SourceCandidate } from '@/hooks/useTopicSourceLibrary'
import { draftSourceKey } from '@/lib/book-draft-inputs'
import type { TopicSourceInput } from '@/lib/learning-api'

const row = (key: string, more: Partial<SourceCandidate> = {}): SourceCandidate => ({
  key, kind: 'notebook', sourceId: key, label: key, detail: '', available: true, ...more,
})

function choose(candidates: SourceCandidate[], more: { limit?: number; saved?: Map<string, TopicSourceInput> } = {}) {
  const view = renderHook(() =>
    useSourceSelection('test', { candidates, workspaceId: 'here', limit: 3, ...more })
  )
  return {
    now: () => view.result.current,
    toggle: (key: string) => act(() => view.result.current.toggle(key)),
  }
}

it('stops at what the server takes, and goes on when one is taken out', () => {
  const { now, toggle } = choose(['a', 'b', 'c', 'd'].map(key => row(key)))
  for (const key of ['a', 'b', 'c']) toggle(key)
  expect(now().full).toBe(3)
  toggle('d')
  expect([...now().selected]).toEqual(['a', 'b', 'c'])
  toggle('a')
  expect(now().full).toBe(0)
  toggle('d')
  expect(now().picked.map(item => item.key)).toEqual(['b', 'c', 'd'])
})

it('lets a whole library take the place of the files chosen in it, also at the limit', () => {
  const files = ['1', '2'].map(key => row(key, { kind: 'file', parentKey: 'kb' }))
  const { now, toggle } = choose([row('kb', { kind: 'knowledge_base' }), row('a'), ...files])
  for (const key of ['a', '1', '2', 'kb']) toggle(key)
  expect([...now().selected]).toEqual(['a', 'kb'])
})

it('keeps what is saved until it is taken out, whether or not a list shows it', () => {
  const saved = (path: string): TopicSourceInput => ({
    kind: 'workspace_file', source_id: path, label: path, metadata: { workspace_id: 'here', path },
  })
  const [a, b] = [saved('unit/a.pdf'), saved('b.pdf')]
  const known = new Map([a, b].map(source => [draftSourceKey(source), source]))
  const { now, toggle } = choose(
    [row(draftSourceKey(b), { kind: 'workspace_file', sourceId: 'b.pdf', path: 'b.pdf' }), row('new')],
    { saved: known }
  )
  toggle('new')
  expect(now().kept.map(([, source]) => source.label)).toEqual(['unit/a.pdf', 'b.pdf'])
  expect(now().picked.map(item => item.key)).toEqual(['new'])
  toggle(draftSourceKey(a))
  toggle(draftSourceKey(b))
  expect(now().kept).toEqual([])
})
