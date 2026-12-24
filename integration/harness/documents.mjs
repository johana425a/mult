/** Installation-owned document reader. No shell, downloads, or ambient credentials. */
import { spawn } from 'node:child_process';
import { opendir, lstat } from 'node:fs/promises';
import { isAbsolute, join, relative, extname, dirname } from 'node:path';
import { awake } from './awake.mjs';

const failure = (code, message) => ({ ok: false, status: 'error', error: { code, message } });
// The same folders as EXCLUDED_DIRS in workspace_document_inventory.py.
const omitted = new Set(['.git', 'node_modules', '.deeptutor', '__pycache__', '.dsh', '.codex', '.ssh', '.harness-deliveries', '.deepsteam-execution']);
const readableFormats = new Set(['.pdf', '.docx', '.pptx', '.xlsx', '.md', '.markdown', '.txt', '.csv', '.tsv', '.json', '.rst', '.log', '.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.tif', '.tiff']);
function environment() {
  const allowed = new Set(['SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATH', 'PATHEXT', 'TEMP', 'TMP']);
  const raw = process.env.EDUAGENT_DOCUMENT_MAX_BYTES?.trim();
  const parsed = raw && /^[+-]?\d+$/.test(raw) ? Number(raw) : NaN;
  const limit = Number.isSafeInteger(parsed) ? parsed : 512 * 1024 * 1024;
  return { ...Object.fromEntries(Object.entries(process.env).filter(([key]) => allowed.has(key.toUpperCase()))),
    PYTHONUTF8: '1', PYTHONDONTWRITEBYTECODE: '1', PYTHONNOUSERSITE: '1',
    EDUAGENT_DOCUMENT_MAX_BYTES: String(Math.min(512 * 1024 * 1024, Math.max(1024 * 1024, limit))) };
}

export function runReaderProcess(python, argv, payload, signal, timeoutMs = 90000) {
  if (!isAbsolute(python ?? '')) return Promise.resolve(failure('document_runtime_unavailable', 'The packaged document reader is unavailable.'));
  if (signal?.aborted) return Promise.resolve(failure('document_cancelled', 'Document was not read.'));
  return new Promise(resolveResult => {
    let settled = false; const chunks = []; let bytes = 0; let late = () => {}; let child; let stopped;
    const finish = value => { if (settled) return; settled = true; late(); signal?.removeEventListener('abort', abort); resolveResult(value); };
    const stop = (code, message) => { if (stopped) return; stopped = failure(code, message); child.kill(); };
    const abort = () => stop('document_cancelled', 'Document reading was cancelled.');
    try { child = spawn(python, ['-I', '-B', ...argv], { windowsHide: true, env: environment(), stdio: ['pipe', 'pipe', 'pipe'] }); }
    catch { finish(failure('document_runtime_unavailable', 'The packaged document reader is unavailable.')); return; }
    late = awake.after(timeoutMs, () => stop('document_timeout', 'Document reading timed out; request fewer pages.'));
    signal?.addEventListener('abort', abort, { once: true });
    child.stderr.resume();
    child.stdout.on('data', data => {
      bytes += data.length;
      if (bytes > 24 * 1024 * 1024) return stop('document_result_limit', 'Document result exceeded its limit.');
      chunks.push(data);
    });
    child.on('error', () => { finish(failure('document_runtime_unavailable', 'The packaged document reader is unavailable; repair the installation.')); });
    child.on('close', code => {
      if (settled) return;
      if (stopped) return finish(stopped);
      if (code !== 0) return finish(failure('document_reader_failed', 'Document was not read. The local reader did not complete.'));
      try { const value = JSON.parse(Buffer.concat(chunks).toString('utf8')); if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(); finish(value); }
      catch { finish(failure('document_reader_failed', 'Document was not read. The packaged reader did not return a valid result.')); }
    });
    child.stdin.on('error', () => {});
    child.stdin.end(payload === undefined ? '' : JSON.stringify(payload));
    if (signal?.aborted) abort();
  });
}

export function readDocument(python, helper, root, action, input, signal) {
  if (!isAbsolute(helper ?? '')) return Promise.resolve(failure('document_runtime_unavailable', 'The packaged document reader is unavailable.'));
  const allowed = ['path', 'cursor', 'start_unit', 'ocr', 'max_chars', 'max_units', 'max_recognized', 'asset_id', 'document_sha256', 'max_dimension', 'engine', 'job_id', 'tier', 'limit', 'refresh', 'coverage_cursor', 'paths', 'cancel', 'wait_seconds'];
  const request = Object.fromEntries(Object.entries(input).filter(([key]) => allowed.includes(key)));
  // This short-lived process is only a waiter. The durable Python dispatcher
  // owns the read and parse lanes and outlives HTTP disconnects/aborted waiters.
  const argv = [join(dirname(helper), 'document_job_worker.py')];
  if (process.env.DEEPSTEAM_HARNESS_TEST_ROOT) argv.push('--test-root', process.env.DEEPSTEAM_HARNESS_TEST_ROOT);
  const waitMs = action === 'read' ? Math.min(50, Math.max(0, Number(request.wait_seconds ?? 20) || 0)) * 1000 : 0;
  // prepare hashes up to 50 documents to bind each plan to its exact version.
  const timeoutMs = action === 'prepare' ? 120000 : Math.max(35000, waitMs + 15000);
  return runReaderProcess(python, argv, { ...request, action, root }, signal, timeoutMs);
}

const NOT_SEARCHED = 'This search covers UTF-8 text only. It does not look inside PDF, Word, PowerPoint or Excel files, or text in an older '
  + 'encoding such as GBK, which many Chinese .txt files have. Read those with read_document before you say that something is not there.';

/** The library's text tools read UTF-8 only. They called a Chinese text file of an older Windows program binary, and a
 * search in it found nothing, so the learner was told that the notes did not say what they say. */
export function installReadingHints(ctx) {
  ctx.on('tools/post-execute', async (exec, result, next) => {
    const decision = await next(), text = result.content?.[0]?.text;
    if (decision.kind !== 'accept' || decision.content || decision.value !== undefined) return decision;
    const unread = exec.name === 'read' && result.isError && /: (?:binary file|invalid UTF-8 text)$/.test(text)
      && readableFormats.has(extname(String(exec.arguments?.file_path ?? '')).toLowerCase());
    const hint = unread ? 'This tool reads UTF-8 text only. Read this file with read_document.'
      : exec.name === 'grep' && !result.isError && text === 'No matches found' ? NOT_SEARCHED : null;
    return hint ? { ...decision, content: [{ type: 'text', text: `${text}\n${hint}` }] } : decision;
  });
}

/** True while a read job is still queued, reading, or waiting on local MinerU. */
export const documentPending = value => Boolean(value?.ok && ['queued', 'running'].includes(value.status) && value.job_id && !Array.isArray(value.units));

// Text, Word and Excel have no pages: a page budget from the model must not end
// their read after a few lines. max_chars bounds them.
const flowingFormats = new Set(['.md', '.markdown', '.txt', '.csv', '.tsv', '.json', '.rst', '.log', '.docx', '.xlsx']);
export function withoutPageBudget(path, request) {
  if (!flowingFormats.has(extname(String(path ?? '')).toLowerCase())) return request;
  const { max_units: _pages, ...rest } = request;
  return rest;
}

const unitRanges = { line: ['line_start', 'line_end'], paragraph: ['paragraph', 'paragraph_end'], worksheet_row: ['row', 'row_end'] };

/**
 * Neighbouring lines, paragraphs and rows as one unit with one range. One unit
 * for each line of a note repeats the bookkeeping of a page for every line: the
 * reply was ten times as long as the text in it.
 */
export function joinedUnits(units) {
  const joined = []; const merged = new Set();
  for (const unit of units) {
    const [first, last] = unitRanges[unit?.kind] ?? [];
    const locator = unit?.locator ?? {};
    const plain = first && Number.isInteger(locator[first]) && !unit.assets?.length && !unit.table && !unit.equations?.length
      && (unit.extraction ?? 'text') === 'text' && [undefined, null, 'ready', 'empty'].includes(unit.status)
      && !unit.coverage?.unresolved?.length && !unit.char_start && !unit.truncated_unit;
    if (!plain) { joined.push(unit); continue; }
    const previous = joined.at(-1);
    if (merged.has(previous) && previous.kind === unit.kind && previous.locator.sheet === locator.sheet
      && previous.locator[last] + 1 === locator[first]) {
      previous.text += (previous.text.endsWith('\n') ? '' : '\n') + (unit.text ?? '');
      previous.locator = { ...previous.locator, [last]: locator[last] ?? locator[first] };
      if (Number.isInteger(unit.unit_index)) previous.unit_index_end = unit.unit_index;
      continue;
    }
    const start = { kind: unit.kind, text: unit.text ?? '', locator: { ...locator, [last]: locator[last] ?? locator[first] },
      ...(unit.unit_index === undefined ? {} : { unit_index: unit.unit_index }), extraction: 'text' };
    merged.add(start); joined.push(start);
  }
  return joined;
}

// Facts of a reading that the model already has or cannot use: bookkeeping of
// the job, the settings, and what the units and the navigation say themselves.
const RESULT_BOOKKEEPING = new Set(['ok', 'text', 'units', 'navigation', 'next_cursor', 'next_start_unit', 'next_tool', 'truncated', 'visual_pending',
  'document_sha256', 'format', 'image_reading', 'reading_policy', 'schema_version', 'job_id', 'job_status', 'stage', 'attempt']);
const COVERAGE_BOOKKEEPING = new Set(['scope', 'semantic_completeness', 'source_units_enumerated', 'returned_unit_count', 'returned_locators', 'text_units',
  'visual_units', 'ocr_units', 'ocr_filtered_lines', 'ocr_watermark_lines', 'vision_verification']);
const UNIT_BOOKKEEPING = new Set(['unit_text_sha256', 'ocr_applied', 'visual_verification', 'image_reading']);
const UNIT_COVERAGE_BOOKKEEPING = new Set(['table_structure', 'text_method', 'visual_assets', 'visual_review_required', 'visual_verification', 'visual_status']);
// The answer "no" to these is news. Of everything else only a "yes" is.
const WHOLE = new Set(['document_fully_read', 'text_extraction_complete', 'text_layer_complete', 'visual_fully_read']);
const USUAL = { status: ['ready', 'empty'], engine: ['builtin'], extraction: ['text'], visual_status: ['not_requested', 'ocr_text_available'] };
const nothing = value => value == null || value === '' || value === 0 || value === false
  || (Array.isArray(value) ? !value.length : typeof value === 'object' && !Object.keys(value).length);
const news = (facts, bookkeeping) => Object.fromEntries(Object.entries(facts ?? {}).filter(([name, value]) =>
  !bookkeeping.has(name) && (WHOLE.has(name) ? value === false : !nothing(value) && !USUAL[name]?.includes(value))));
const sameValue = (one, other) => JSON.stringify(one) === JSON.stringify(other);

function unitView({ kind, locator, unit_index: index, text, assets, coverage, char_start: start, char_end: end, total_chars: total, ...unit }) {
  const part = unit.truncated_unit || start ? { char_start: start, char_end: end, total_chars: total } : {};
  const facts = news(coverage, UNIT_COVERAGE_BOOKKEEPING);
  return { ...(kind ? { kind } : {}), ...(locator ? { locator } : {}), ...(index === undefined ? {} : { unit_index: index }), ...part, text,
    ...news(unit, UNIT_BOOKKEEPING), ...(nothing(facts) ? {} : { coverage: facts }),
    ...(assets?.length ? { assets: assets.map(({ mime_type: _type, locator: place, ...asset }) => ({ ...asset, ...(place && !sameValue(place, locator) ? { locator: place } : {}) })) } : {}) };
}

/**
 * Model-facing view of a read result: the text with its places, how to go on,
 * and what is unusual. The full result stays in the session log and the task
 * ledger. The bookkeeping around a short note was twenty times the note, and
 * around the pages of a book half as long as the text. The next position stands
 * in front and, after a long text, also at the end: the official result pruner
 * keeps a head and a tail of long tool output. integration/workspace_documents.py
 * makes the same view; test/fixtures/reading-view.json is the contract of both.
 */
export function documentModelView(value) {
  if (documentPending(value)) {
    // Not an error: local work continues while the model does something else.
    const { retry_after_ms: _retry, status: _status, ...rest } = value;
    return { status: 'pending', ...rest, how_to_continue: `${value.message ?? 'The document is still being read on this computer.'} `
      + `To continue, call read_document again with the same arguments (it resumes job ${value.job_id}); document_queue shows progress.` };
  }
  if (!value || typeof value !== 'object' || !Array.isArray(value.units)) return value;
  const units = joinedUnits(value.units).map(unitView);
  const nav = value.navigation ?? { next_cursor: value.next_cursor ?? null, next_start_unit: value.next_start_unit ?? null, done: !value.truncated };
  const next = nav.done ? (value.visual_pending || value.vision_pending?.length
    ? 'Text-layer extraction is complete, but visual content remains unread. Call read_document_image for each vision_pending asset using the selected, image-verified model; do not mark the document fully read.'
    : 'Requested document data has been delivered. Delivery is not proof of semantic comprehension.')
    : `Continue with cursor=navigation.next_cursor or, equivalently, start_unit=${nav.next_start_unit}.`;
  const { coverage, document, ...rest } = value;
  const { document_fully_read: whole, ...facts } = coverage ?? {};
  // While pages are left, the navigation says that the text is not complete.
  if (!nav.done) { delete facts.text_extraction_complete; delete facts.text_layer_complete; }
  const told = { ...(whole === undefined ? {} : { document_fully_read: whole }), ...news(facts, COVERAGE_BOOKKEEPING) };
  // read_document_image asks for the checksum. Without pictures nothing does.
  const pictures = units.some(unit => unit.assets) || value.vision_pending?.length;
  const long = units.reduce((sum, unit) => sum + (unit.text?.length ?? 0), 0) > 4000;
  return { navigation: { done: Boolean(nav.done), ...news(nav, new Set(['done', 'complete_through_unit'])), how_to_continue: next },
    ...news(rest, RESULT_BOOKKEEPING), ...(nothing(told) ? {} : { coverage: told }),
    ...(pictures && document?.sha256 ? { document: { sha256: document.sha256 } } : {}),
    units, ...(long && !nav.done ? { navigation_end: { next_start_unit: nav.next_start_unit, how_to_continue: next } } : {}) };
}

/** Local MinerU readiness: model, llama.cpp backend, default tier. No network. */
export function documentEngineStatus(python, helper, verify, signal) {
  if (!isAbsolute(helper ?? '')) return Promise.resolve(failure('document_runtime_unavailable', 'The packaged document reader is unavailable.'));
  return runReaderProcess(python, [join(dirname(helper), 'document_job_worker.py')],
    { action: 'engine_status', ...(verify ? { refresh: true } : {}) }, signal, verify ? 260000 : 100000);
}

export async function workspaceFileCatalog(root, input, checkPath, signal) {
  // Browsing a directory must not flatten descendants into the current level.
  // Callers performing a bounded recursive search choose depth explicitly.
  const maxDepth = Math.max(1, Math.min(Number(input.depth) || 1, 5));
  const limit = Math.max(1, Math.min(Number(input.limit) || 60, 200));
  const query = String(input.query ?? '').toLocaleLowerCase();
  const entries = []; let visited = 0; let truncated = false;
  const base = await checkPath(input.path || '.');
  async function walk(directory, depth) {
    const children = [];
    for await (const child of await opendir(directory)) {
      if (children.length >= 1000) { truncated = true; break; }
      children.push(child);
    }
    children.sort((a, b) => Number(b.isDirectory()) - Number(a.isDirectory()) || a.name.localeCompare(b.name));
    for (const [index, child] of children.entries()) {
      if (signal?.aborted) throw Object.assign(new Error('Document reading cancelled'), { code: 'document_cancelled' });
      if (++visited > 1000 || entries.length >= limit) { truncated = true; return; }
      if (omitted.has(child.name) || child.isSymbolicLink()) continue;
      const candidate = join(directory, child.name); let safe;
      try { safe = await checkPath(relative(root, candidate)); } catch { continue; }
      const info = await lstat(safe);
      if (info.isSymbolicLink() || (!info.isFile() && !info.isDirectory())) continue;
      const path = relative(root, safe).replaceAll('\\', '/');
      const matched = !query || path.toLocaleLowerCase().includes(query);
      if (matched) entries.push({ path, name: child.name, is_dir: info.isDirectory(), size_bytes: info.isFile() ? info.size : null,
        supported: info.isFile() && readableFormats.has(extname(path).toLowerCase()) });
      if (info.isDirectory() && depth < maxDepth) await walk(safe, depth + 1);
      if (visited > 1000 || entries.length >= limit) {
        if (index < children.length - 1) truncated = true;
        return;
      }
    }
  }
  await walk(base, 1);
  return { ok: true, status: 'ready', path: input.path || '.', entries, matches: entries, truncated,
    ...(query ? { search_scope: 'filenames only; use document read for safely bounded content extraction' } : {}) };
}

export async function packagedDependencies(python, signal) {
  const code = 'import sys,json,importlib.metadata as m; names=["PyMuPDF","pypdf","pdfplumber","python-docx","python-pptx","openpyxl","Pillow","rapidocr-onnxruntime","rapidocr","onnxruntime","opencv-python-headless","shapely","pypdfium2"]; rows=[]\nfor n in names:\n try: rows.append({"name":n,"version":m.version(n),"available":True})\n except m.PackageNotFoundError: rows.append({"name":n,"available":False})\nprint(json.dumps({"ok":True,"python":{"executable":sys.executable,"version":sys.version.split()[0]},"libraries":rows}))';
  const result = await runReaderProcess(python, ['-c', code], undefined, signal, 15000);
  return result.ok ? { ...result, node: { executable: process.execPath, version: process.versions.node },
    note: 'Use these installed runtimes. Document read tools require no package installation. In authorized-task mode, execution follows the user-authorized task scope; legacy exact-action mode still requires approval for each exact action.' } : result;
}
