import { standaloneCopy } from '@/i18n/standalone'

type Locator = Record<string, unknown>

/** Document positions that count up, with the copy that names them. */
const NUMBERED = [
  ['page', 'PDF page {{range}}'],
  ['slide', 'Slide {{range}}'],
  ['paragraph', 'Paragraph {{range}}'],
  ['table', 'Table {{range}}'],
  ['line_start', 'Lines {{range}}'],
] as const

/** Join neighbours, so 1, 2, 3, 7 reads as "1–3, 7". */
function ranges(spans: [number, number][]): string {
  const joined: [number, number][] = []
  for (const [start, end] of [...spans].sort((a, b) => a[0] - b[0])) {
    const last = joined[joined.length - 1]
    if (last && start <= last[1] + 1) last[1] = Math.max(last[1], end)
    else joined.push([start, end])
  }
  return joined.map(([start, end]) => start === end ? String(start) : `${start}–${end}`).join(', ')
}

/** Where the selected source text sits in its document, for the learner. */
export function sourceRangeLabel(locators?: Locator[]): string {
  if (!locators?.length) return standaloneCopy('Current text excerpt')
  const groups = new Map<string, [number, number][]>()
  const names: string[] = []
  const name = (text: string) => { if (!names.includes(text)) names.push(text) }
  for (const locator of locators) {
    const kind = NUMBERED.find(([field]) => Number(locator[field]) > 0)
    if (kind) {
      const start = Number(locator[kind[0]])
      const end = kind[0] === 'line_start' ? Math.max(start, Number(locator.line_end) || start) : start
      name(kind[1])
      groups.set(kind[1], [...(groups.get(kind[1]) || []), [start, end]])
    } else if (locator.sheet) name(standaloneCopy('Sheet {{range}}', { range: String(locator.sheet) }))
    else name(standaloneCopy('Text excerpt'))
  }
  return names.map(text => {
    const spans = groups.get(text)
    return spans ? standaloneCopy(text, { range: ranges(spans) }) : text
  }).join(', ')
}
