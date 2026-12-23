'use client'

import { useEffect, useRef, useState } from 'react'
import type { TopicSourceInput } from '@/lib/learning-api'
import { followMaterials, hasFiles, isUnderWay, toAskAbout, type MaterialProgress } from '@/lib/materials'

export interface MaterialItem {
  key: string
  source: TopicSourceInput
}

/**
 * How far the files among some materials have been read, by their keys, for as
 * long as one of them is being read. With `whole` they are read to their end;
 * without, a scanned textbook is only looked at, because the learner is still
 * choosing. *pathId* is the goal that has them.
 */
export function useMaterialProgress(
  items: readonly MaterialItem[],
  whole: boolean,
  pathId?: string
): ReadonlyMap<string, MaterialProgress> {
  const [known, setKnown] = useState<ReadonlyMap<string, MaterialProgress>>(new Map())
  const told = useRef(known)
  const wanted = JSON.stringify(
    items.filter(({ source }) => hasFiles(source)).map(({ key, source }) => ({ key, source }))
  )
  useEffect(() => {
    const files = JSON.parse(wanted) as MaterialItem[]
    // Another file was chosen: what has been said about the others stays true.
    const done = files.flatMap(({ key }) => {
      const row = told.current.get(key)
      return row && !isUnderWay(row, whole) ? [[key, row] as const] : []
    })
    told.current = new Map(done)
    const open = toAskAbout(
      files.map(({ source }) => source),
      index => !told.current.has(files[index].key)
    ).map(index => files[index])
    if (!open.length) return
    const left = new AbortController()
    followMaterials(
      open.map(({ source }) => source),
      {
        whole,
        pathId,
        signal: left.signal,
        onProgress: rows => {
          told.current = new Map([
            ...done,
            ...open.map(({ key }, index) => [key, rows[index]] as const),
          ])
          setKnown(told.current)
        },
      }
    ).catch(() => {
      // Nothing is said then. The next message or book reads the files anyway.
    })
    return () => left.abort()
  }, [wanted, whole, pathId])
  return known
}
