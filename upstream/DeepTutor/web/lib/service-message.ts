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
  'Generating outline {{page}}/{{total}}, page {{part}}/{{parts}}: {{title}}',
  'Completed {{page}}/{{total}} outlines; {{pages}} pages generated',
  'Retrying scene {{page}}/{{total}} content ({{attempt}}/{{limit}}): {{title}}',
  'Retrying scene {{page}}/{{total}} actions ({{attempt}}/{{limit}}): {{title}}',
  'Checking the lesson against your material and goal ({{round}}/{{rounds}})',
  'Generating TTS audio ({{written}}/{{total}})',
  'TTS generation INCOMPLETE: {{written}} written, {{silent}} speech actions left silent',
  // Model calls (integration/model_failures.py)
  'The request exceeds the context window of the selected model. Its maximum context length is {{count}} tokens.',
  // Materials and lessons
  'Materials must be nonempty and no larger than {{size}} MB.',
  'Materials cannot exceed {{size}} MB.',
  'Material parsing failed: {{detail}}',
  'The material scope is not ready: {{detail}}',
  'Materials are ready; the learning-course link needs retry: {{detail}}',
  'The demo classroom could not open. Check that the classroom service is running.{{detail}}',
  'Deletion is unfinished. Try again shortly.{{detail}}',
  'Deletion is unfinished: {{detail}}',
  // Files attached to a question (deeptutor/utils/document_extractor.py)
  'Only the first {{kept}} of {{total}} characters were read. Attach only the part you need.',
  'Configured parser failed; using local PDF text: {{detail}}',
  // Files added to a knowledge base (deeptutor/knowledge/uploads.py)
  '"{{title}}" is too large to unpack here. Unpack it and upload its files in several parts.',
  '"{{title}}" is not a ZIP archive, or it is damaged.',
  '"{{title}}" is protected by a password. Unpack it and upload its files.',
  '"{{title}}" holds no file that a knowledge base can read.',
  "Knowledge base '{{title}}' already exists",
  // Moving a knowledge base (deeptutor/services/workspace/kb_move.py)
  "Destination already contains a knowledge base named '{{title}}'.",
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

/**
 * Failures that begin with a code. The rest of the sentence holds token counts
 * and internal names, so the learner reads one sentence for each code.
 */
const CODED_FAILURES: Record<string, string> = {
  SOURCE_CONTEXT_LIMIT: 'This material is too long for the selected model in one lesson. Choose a smaller part of it, or a model with a larger context.',
  OUTPUT_LIMIT: 'The selected model reached its answer limit before the lesson was complete. Choose a smaller part of the material, or another model.',
  model_context_unavailable: 'The context size of this model is not known. Enter it in the model settings, then generate again.',
  MODEL_NOT_FOUND: 'The provider does not offer the selected model. Check its name and address in model settings.',
  MODEL_DECLINED: "The model's safety check declined this content. Word the question differently or choose another model.",
  model_image_unverified: 'The selected model could not read a test picture, and this material has pictures. Choose a model that accepts images, or use the text only.',
}

/** The translation of one whole sentence, or null when none is known. */
function translated(sentence: string): string | null {
  // Errors of the classroom service arrive as "Error: …", and those of a model
  // that was asked again as "AI_RetryError: Failed after 3 attempts. Last error: …".
  const text = sentence.replace(/^(?:\w*Error: |Failed after \d+ attempts?\. Last error: )+/, '')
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
  const coded = CODED_FAILURES[/^(\w+): /.exec(text)?.[1] ?? '']
  return coded ? standaloneCopy(coded) : null
}

/** Whether a whole sentence has a translation of its own. */
export function isKnownServiceMessage(message: string): boolean {
  return translated(safeServiceError(message)) !== null
}

/**
 * Why the model did not answer, in the reader's language: an empty account, a
 * refused key, a busy service (integration/model_failures.py). Empty for
 * anything that nobody wrote for the reader, such as the provider's raw text.
 */
export function modelFailureReason(sentence: unknown): string {
  return typeof sentence === 'string' && isKnownServiceMessage(sentence) ? serviceMessage(sentence) : ''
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
