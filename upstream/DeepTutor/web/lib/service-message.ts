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
  'The model service takes no more questions for the moment. The lesson goes on in about {{count}} seconds.',
  'The model service does not answer. The lesson goes on in about {{count}} seconds.',
  'Checking the lesson against your material and goal ({{round}}/{{rounds}})',
  'Generating TTS audio ({{written}}/{{total}})',
  'TTS generation INCOMPLETE: {{written}} written, {{silent}} speech actions left silent',
  'Pages that show only their key points, because the model did not write them in full: {{count}}.',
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
  // Files and folders of a knowledge base (deeptutor/api/routers/knowledge.py)
  "'{{title}}' already exists in the target folder",
  "Knowledge base '{{title}}' not found",
  "Knowledge base '{{title}}' uses legacy index format and needs reindex before accepting incremental uploads.",
  "Knowledge base '{{title}}' is connected to an external resource and is read-only. Local file operations and re-indexing are not available for it.",
  "Knowledge base '{{title}}' is connected to an external resource and has no local files.",
  "Knowledge base '{{title}}' is not in an error state. Use re-index when you want to rebuild a healthy knowledge base.",
  'Folder does not exist: {{title}}',
  'Not a directory: {{title}}',
  "Knowledge base '{{title}}' already has a ready {{detail}} index. Provider changes require an explicit re-index/migration instead of a silent config edit.",
  'PageIndex OSS preflight failed: {{detail}}',
  'GraphRAG preflight failed: {{detail}}',
  'PageIndex knowledge bases accept: {{detail}}. Unsupported: {{title}}.',
  "Engine '{{title}}' does not support linking an existing folder.",
  // Learning goals (deeptutor/api/routers/mastery_path.py)
  'Mastery path changed activity while the operation was starting; active session: {{title}}',
  // Courses (deeptutor/services/courses.py)
  'A course named "{{title}}" already exists.',
  // Requests whose fields do not fit (integration/refused_requests.py)
  'This text is too long. At most {{count}} characters fit here.',
  'This text is too short. It needs at least {{count}} characters.',
  '{{title}} is too small. The smallest number that fits here is {{detail}}.',
  '{{title}} is too large. The largest number that fits here is {{detail}}.',
  '{{title}} is too small. The number has to be larger than {{detail}}.',
  'That is too much at once. At most {{count}} fit here.',
  // Engines that read documents (deeptutor/services/parsing/engines)
  "The {{title}} model downloader wasn't found. Reinstall the engine (pip install deeptutor[parse-{{detail}}]) so its CLI is on PATH.",
  'A {{title}} is already running ({{detail}}).',
  'Failed to launch: {{detail}}',
  'Exited with code {{count}}.',
  'Docling server request failed: {{detail}}',
  'Docling server returned HTTP {{count}}.',
  'Tika server request failed: {{detail}}',
  'Tika server returned HTTP {{count}}.',
  '{{title}}. DeepSteam recommends Apache Tika >= {{detail}}; update the remote server to enable the current parser and format set.',
  // Files that are too large or empty (co_writer.py, partners.py)
  '"{{title}}" is empty.',
  '"{{title}}" exceeds the {{size}} MB limit.',
  // Word files opened as a draft (deeptutor/co_writer/docx_converter.py)
  '{{title}} is not a valid Word document. Please open it in Word and save it as a new .docx file.',
  '{{title}} could not be read. Please open it in Word and save it as a new .docx file.',
  '{{title}} is too large to unpack here. Split it in Word and import the parts one by one.',
  '{{title}} exceeds the Co-Writer character limit ({{detail}} characters).',
  '{{title}} has no extractable text.',
  'Attachment too large: {{title}}',
  // Workspaces and moving their data (deeptutor/services/workspace)
  'Unknown or inaccessible {{title}} resource.',
  'Choose the same folder as the current workspace: {{title}}',
  'The learning workspace is registered at {{title}}. Agent registration is incomplete. Retry with the same folder; its files remain in place. {{detail}}',
  'Destination already contains {{detail}} data. Choose an empty workspace.',
  'Destination already contains {{detail}} files with the same IDs.',
  'Knowledge bases are assigned to workspaces: {{title}}. Remove these assignments before moving the catalog, or export a copy.',
  'Database verification failed: {{title}}',
  'Symbolic links cannot be migrated: {{title}}',
  'Cannot migrate special file: {{title}}',
  'Migration journal is unreadable: {{title}}. Automatic recovery is unavailable; the journal and snapshots have been preserved for manual repair.',
  'A migration journal is unreadable, so a pending recovery cannot be ruled out: {{title}}. Automatic recovery is unavailable; preserve the journal and snapshots for manual repair before migrating data.',
  // Settings of models and services (deeptutor/services/settings, deeptutor/services/voice)
  'Search provider requires {{title}}.',
  'This speech model accepts at most {{count}} characters.',
  // Moving a knowledge base (deeptutor/services/workspace/kb_move.py)
  'Indexed source is missing: {{title}}',
  'Cannot rebase LlamaIndex paths in {{title}}.',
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
  MODEL_WINDOW_TOO_SMALL: 'The context length of this model is too small. Raise it to 32K or more in the program that runs the model, such as Ollama or LM Studio, or choose another model.',
  MODEL_VISION_UNSUPPORTED: 'The selected model does not read pictures. Choose one that does, or leave the pictures out.',
  MODEL_ADDRESS_WRONG: 'There is no model service at the address of this connection. In model settings, enter the base URL from the documentation of the provider; it usually ends in /v1.',
  MODEL_ACCESS_BLOCKED: 'The model service takes no requests from this network, or the protection of its website stopped this one; the API key is not the reason. Check where your proxy or VPN leads, or choose a model of another provider.',
  MODEL_OUTPUT_LIMIT: 'The answer is longer than the selected model can write, and its thinking counts too. Continue to get the rest, or ask for a smaller part.',
  MODEL_NOT_FOUND: 'The provider does not offer the selected model. Check its name and address in model settings.',
  MODEL_DECLINED: "The model's safety check declined this content. Word the question differently or choose another model.",
  MODEL_UNREACHABLE: 'The model service could not be reached. Check the network, and whether your proxy, VPN or the model on this computer is running.',
  MODEL_TOOLS_UNSUPPORTED: 'The selected model does not support tools, which a conversation needs. Choose a model that can call tools.',
  model_image_unverified: 'The selected model could not read a test picture, and this material has pictures. Choose a model that accepts images, or use the text only.',
}

/** The translation of one whole sentence, or null when none is known. */
function translated(sentence: string): string | null {
  // Errors of the classroom service arrive as "Error: …", and those of a model
  // that was asked again as "AI_RetryError: Failed after 3 attempts. Last error: …".
  // What was received of a broken answer is a matter of the model gateway: a lesson or a summary asks for all of it again.
  const text = sentence.replace(/^(?:\w*Error: |Failed after \d+ attempts?\. Last error: )+/, '')
    .replace(/ A partial response was retained; it was not automatically replayed\.$/, '')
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

/** Whether a sentence, or each of several joined by "; ", has a translation of its own. */
export function isKnownServiceMessage(message: string): boolean {
  const text = safeServiceError(message)
  return translated(text) !== null || [...text.matchAll(/; /g)].some(({ index }) =>
    translated(text.slice(0, index)) !== null && isKnownServiceMessage(text.slice(index + 2)))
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
