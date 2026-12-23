'use client'

import { useCarriedState } from './useCarriedState'
import { toggleSourceSelection, type SourceCandidate } from './useTopicSourceLibrary'

/**
 * The materials chosen for something that is not created yet.
 *
 * Each is held whole, not only by its key: a file inside a folder is listed
 * only while that folder is open, and another place to save starts with every
 * folder closed. `saved` are the keys a reopened draft already has.
 */
export function useSourceSelection(
  form: string,
  candidates: readonly SourceCandidate[],
  workspaceId: string,
  saved: Iterable<string> = []
) {
  const [held, setHeld] = useCarriedState<ReadonlyMap<string, SourceCandidate | null>>(
    `${form}.sources`,
    () => new Map([...saved].map(key => [key, null]))
  )
  const listed = new Map(candidates.map(item => [item.key, item]))
  // A file stays in its folder: only what is saved to that workspace can use it.
  const usable = [...held].filter(
    ([, item]) =>
      item?.kind !== 'workspace_file' || (item.content_workspace_id ?? workspaceId) === workspaceId
  )
  const selected = new Set(usable.map(([key]) => key))
  const toggle = (key: string) => {
    const known = [...candidates, ...usable.flatMap(([, item]) => item ?? [])]
    setHeld(
      new Map(
        [...toggleSourceSelection(selected, key, known)].map(item => [
          item,
          listed.get(item) ?? held.get(item) ?? null,
        ])
      )
    )
  }
  return {
    selected,
    toggle,
    /** The chosen materials in the order they were chosen; what is listed now comes first-hand. */
    chosen: usable.flatMap(([key, item]) => listed.get(key) ?? item ?? []),
    /** Files of another workspace that cannot come along. */
    leftOut: held.size - usable.length,
  }
}
