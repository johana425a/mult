/**
 * The desktop's own services (portal, model connection, document reader and
 * classroom generation) report progress, warnings and failures as English
 * sentences that also serve as translation keys. This is the only place that
 * turns such a sentence into the learner's interface language.
 *
 * A sentence without a translation is returned unchanged, because it can hold
 * text the learner needs (a file name, a provider's own message).
 */
import { hasStandaloneCopy, standaloneCopy } from '@/i18n/standalone'
import { safeServiceError } from './deepsteam-transport'

/** Sentences with a changing part. The text is the translation key. */
export const SERVICE_MESSAGE_TEMPLATES = [
  // Classroom generation progress
  'Generated {{total}} scene outlines',
  'Generating scene {{page}}/{{total}}: {{title}}',
  'Generating outline {{page}}/{{total}}, page {{part}}/{{parts}}: {{title}}',
  'Completed {{page}}/{{total}} outlines; {{pages}} pages generated',
  'Retrying scene {{page}}/{{total}} content ({{attempt}}/{{limit}}): {{title}}',
  'Retrying scene {{page}}/{{total}} actions ({{attempt}}/{{limit}}): {{title}}',
  'Verifying source conditions, mechanisms, claims and figures ({{attempt}}/2)',
  'Generating TTS audio ({{written}}/{{total}})',
  'TTS generation INCOMPLETE: {{written}} written, {{silent}} speech actions left silent',
  // Materials and lessons
  'Materials must be nonempty and no larger than {{size}} MB.',
  'Materials cannot exceed {{size}} MB.',
  'Material parsing failed: {{detail}}',
  'The material scope is not ready: {{detail}}',
  'Materials are ready; the learning-course link needs retry: {{detail}}',
  'The demo classroom could not open. Check that the classroom service is running.{{detail}}',
  'Deletion is unfinished. Try again shortly.{{detail}}',
  'Deletion is unfinished: {{detail}}',
  // Document reading
  'Local scan OCR stopped after {{pages}} page(s) in this request so one read stays bounded and responsive. Continue with the cursor for the next pages; every original page image stays viewable.',
  'Unit {{number}} changed length since the previous page of results, so it is returned again from its beginning.',
  'Local OCR supplied the text of {{pages}} scanned page(s) in this result. Recognition can contain errors and formulas, tables or figures were not checked by the model; every original page image stays available to read_document_image.',
  'Markdown image not read: {{detail}}',
  'Embedded images were parsed locally with MinerU ({{tier}} tier); see image_analysis on each unit. Recognized text may contain errors; check the original images when it matters.',
  'These pages contain tables or display formulas, but the local VLM is not installed; they keep the basic result.{{detail}}',
  'The standard local VLM pass for these complex pages failed; they keep the basic result.{{detail}}',
  'The requested position is after the last unit. This document has {{count}} units; use start_unit between 1 and {{last}}.',
] as const

/** Parts that hold free text; every other part is a number. */
const FREE_TEXT = new Set(['detail', 'title', 'tier'])

const patterns = SERVICE_MESSAGE_TEMPLATES.map(key => {
  const names: string[] = []
  const source = key.split(/(\{\{\w+\}\})/).map(part => {
    const name = /^\{\{(\w+)\}\}$/.exec(part)?.[1]
    if (!name) return part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    names.push(name)
    return FREE_TEXT.has(name) ? '([\\s\\S]*)' : '(\\d+)'
  }).join('')
  return { key, names, expression: new RegExp(`^${source}$`) }
})

/** The translation of one whole sentence, or null when none is known. */
function translated(text: string): string | null {
  if (hasStandaloneCopy(text)) return standaloneCopy(text)
  for (const { key, names, expression } of patterns) {
    const match = expression.exec(text)
    if (!match) continue
    const values = Object.fromEntries(names.map((name, index) => {
      const value = match[index + 1]
      return [name, name === 'detail' ? serviceMessage(value.trim()) : value]
    }))
    return standaloneCopy(key, values)
  }
  return null
}

/** Whether a whole sentence has a translation of its own. */
export function isKnownServiceMessage(message: string): boolean {
  return translated(safeServiceError(message)) !== null
}

/** One service sentence, or several joined by "; ", in the interface language. */
export function serviceMessage(message: string): string {
  const text = safeServiceError(message)
  const whole = translated(text)
  if (whole !== null) return whole
  // A sentence can itself contain "; ", so take the longest known start.
  const joints = [...text.matchAll(/; /g)].map(match => match.index)
  for (const end of joints.reverse()) {
    const start = translated(text.slice(0, end))
    if (start !== null) return `${start}${start.endsWith('。') ? '' : ' '}${serviceMessage(text.slice(end + 2))}`
  }
  if (joints.length) {
    const first = joints[joints.length - 1]
    const rest = serviceMessage(text.slice(first + 2))
    if (rest !== text.slice(first + 2)) return `${text.slice(0, first)}; ${rest}`
  }
  return text
}
