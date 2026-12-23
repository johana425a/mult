'use client'

import { useCallback } from 'react'
import { isDraftSource } from '@/lib/book-draft-inputs'
import type { TopicSourceInput } from '@/lib/learning-api'
import { useCarriedState } from './useCarriedState'
import { toggleSourceSelection, type SourceCandidate } from './useTopicSourceLibrary'

const NONE: ReadonlyMap<string, TopicSourceInput> = new Map()

/**
 * The materials chosen in a form.
 *
 * Each is held whole, not only by its key: a file inside a folder is listed
 * only while that folder is open, and another place to save starts with every
 * folder closed. `saved` are the materials that a book or a goal already has,
 * `brought` those that the learner came with, by the key under which the picker
 * lists them.
 */
export function useSourceSelection(
  form: string,
  {
    candidates,
    workspaceId,
    limit,
    saved = NONE,
    brought = [],
  }: {
    candidates: readonly SourceCandidate[]
    workspaceId: string
    /** The server takes no more than this many. */
    limit: number
    saved?: ReadonlyMap<string, TopicSourceInput>
    brought?: readonly string[]
  }
) {
  const [held, setHeld] = useCarriedState<ReadonlyMap<string, SourceCandidate | null>>(
    `${form}.sources`,
    () => new Map([...saved.keys(), ...brought.slice(0, limit)].map(key => [key, null]))
  )
  const listed = new Map(candidates.map(item => [item.key, item]))
  // What was brought counts once the lists are there and still have it.
  const known = [...held].filter(([key, item]) => item || saved.has(key) || listed.has(key))
  // A file stays in its folder: only what is saved to that workspace can use it.
  const usable = known.filter(
    ([, item]) =>
      item?.kind !== 'workspace_file' || (item.content_workspace_id ?? workspaceId) === workspaceId
  )
  const selected = new Set(usable.map(([key]) => key))
  // The chosen ones in the order they were chosen; what is listed now comes first-hand.
  const chosen = usable.flatMap(([key, item]) => listed.get(key) ?? item ?? [])
  const kept = [...saved].filter(([key]) => selected.has(key))
  const toggle = (key: string) => {
    const rows = [...candidates, ...usable.flatMap(([, item]) => item ?? [])]
    const next = toggleSourceSelection(selected, key, rows)
    if (next.size > limit && next.size > selected.size) return
    setHeld(new Map([...next].map(item => [item, listed.get(item) ?? held.get(item) ?? null])))
  }
  // For what arrives later: by then something else may have been chosen.
  const choose = useCallback(
    (item: SourceCandidate) =>
      setHeld(previous =>
        previous.has(item.key) || previous.size >= limit
          ? previous
          : new Map([...previous, [item.key, item]])
      ),
    [limit, setHeld]
  )
  return {
    selected,
    toggle,
    choose,
    /** What was there before and stays, by key. */
    kept,
    /** What is new. */
    picked: chosen.filter(item => !kept.some(([, source]) => isDraftSource(source, item))),
    /** Files of another workspace that cannot come along. */
    leftOut: known.length - usable.length,
    /** How many can be chosen, once that many are. */
    full: selected.size >= limit ? limit : 0,
  }
}
