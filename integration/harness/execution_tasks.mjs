/** Durable bridge tasks share the existing Host; HTTP disconnects do not cancel work. */
import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { SEED_CHARS, conversationSeed } from './conversation_seed.mjs';
import { executionError, safeMessage } from './execution_errors.mjs';
import { isDeclined } from './model_failures.mjs';
import { openStateJournal } from './state_files.mjs';

const active = new Set(['queued', 'running', 'cancelling']);
const terminal = new Set(['completed', 'failed', 'cancelled', 'interrupted']);
const error = (code, status = 409) => Object.assign(new Error(code), { code, status });
const identity = value => typeof value === 'string' && /^[A-Za-z0-9_.:-]{1,200}$/.test(value);
const canonical = value => JSON.stringify(value, (_key, row) => row && typeof row === 'object' && !Array.isArray(row)
  ? Object.fromEntries(Object.keys(row).sort().map(key => [key, row[key]])) : row);
const sourceSnapshot = task => canonical(task.interaction?.source_snapshot ?? task.source_references ?? []);
const disabled = interaction => canonical([...new Set(interaction?.disabled_tools ?? [])].sort());
export const executionTaskId = (owner, source, key) => 'task-' + createHash('sha256').update(JSON.stringify([owner, source, key])).digest('hex').slice(0, 32);
const catalogOf = tools => canonical(tools.map(({name,parameters})=>({name,parameters})).sort((a,b)=>a.name.localeCompare(b.name)));
const catalogDigest = interaction => interaction?.tool_catalog_digest
  ?? createHash('sha256').update(catalogOf(interaction?.tools ?? [])).digest('hex');
// A finished task never runs again: a failed or interrupted one can. A
// finished one keeps only what later admissions compare. Its answer and files stay in the session. A driver still unwinding
// holds the original object, so replace the interaction instead of editing it.
const finished = new Set(['completed', 'cancelled']);
const REQUEST_ONLY = ['images', 'history', 'history_summary', 'learner_requirements', 'context', 'runtime_context', 'system_prompt'];
function releaseRequest(task) {
  delete task.unfinished_answer;
  const { interaction } = task;
  if (!interaction || interaction.tool_catalog_digest) return;
  const kept = Object.fromEntries(Object.entries(interaction).filter(([key]) => !REQUEST_ONLY.includes(key)));
  task.interaction = { ...kept, tools: [], tool_catalog_digest: catalogDigest(interaction) };
}
// Continue is a new message below the answer that broke off. That answer stays
// on the page, but a model reply that was cut is no part of the session, so the
// model would write all of it again.
const LONGEST_UNFINISHED = 12000;
function unfinishedAnswer(history) {
  let rows; try { rows = JSON.parse(history || '[]'); } catch { return ''; }
  const last = Array.isArray(rows) ? rows.at(-1) : null;
  const text = last?.role === 'assistant' && typeof last.content === 'string' ? last.content.trim() : '';
  if (text.length <= LONGEST_UNFINISHED) return text;
  const head = text.slice(0, 2000), tail = text.slice(head.length - LONGEST_UNFINISHED);
  return `${head}\n[... ${text.length - head.length - tail.length} characters left out here ...]\n${tail}`;
}
// A message that reached the longest length of the model is part of the session,
// without a tool call that was not complete. Its text stays on the page, and the
// backend attaches the next text to it (_DirectContinuation in orchestrator.py).
const LOST_CALL = 'A tool call that was not complete is lost. Make it again, and write a long file in parts: first its beginning, then the rest. '
  + 'If nothing of your answer is there yet, your thinking took the whole length: think briefly and write the answer. ';
const CUT = 'Your last message stopped because it had reached the longest length that one message can have. '
  + 'The learner reads it, and your next text is attached directly to its last character, also inside a sentence, a code block, a table or a formula. '
  + 'Go on from that character: do not repeat anything, do not open the block again, and do not say that you go on. ';
const resumeText = task => 'Resume the previous task. Check existing tool results and generated files first. '
  + 'Avoid repeating writes, submissions, or commands that already completed. Handle only unfinished work. '
  + (task.unfinished_answer ? 'The learner keeps the beginning of your answer on the page, in the message above:\n'
    + `<unfinished_answer>\n${task.unfinished_answer}\n</unfinished_answer>\n`
    + 'Go on from the exact place where it stops. Do not repeat it, sum it up or announce that you go on. '
    + 'If it stops inside a code block, a table or a formula, start that part again. ' : task.cut ? CUT : '')
  + (task.cut ? LOST_CALL : '')
  + `Original task:\n${task.prompt}`;
const nativeTip = task => task.native_tip ?? task.interaction?.native_branch;
const publicTask = task => structuredClone({...Object.fromEntries(Object.entries(task).filter(([key]) => !['prompt', 'fingerprint', 'interaction', 'native_tip', 'unfinished_answer', 'cut'].includes(key))),
  request_hash:createHash('sha256').update(task.prompt).digest('hex'),
  resume_binding:{owner:task.owner,workspace_id:task.workspace_id,native_workspace_id:task.native_workspace_id,
    ...(nativeTip(task) ? {native_branch:nativeTip(task)} : {}),
    llm_selection:task.llm_selection,resolved_model:task.resolved_model,output_dir:task.interaction?.output_dir}});

// DeepTutor can edit a previous question, regenerate an answer or delete
// messages. A Harness session is append-only. Only extend a matching tip.
function sameMasteryPath(previous, task) {
  return (previous.interaction?.binding_identity?.mastery_path || null)
    === (task.interaction?.binding_identity?.mastery_path || null);
}
function canAppend(previous, task) {
  if (!sameMasteryPath(previous, task)) return false;
  const next = task.interaction?.native_branch;
  if (!next) return true; // Other surfaces retain their own session policies.
  if (previous.native_workspace_id !== task.native_workspace_id) return false;
  const prior = nativeTip(previous);
  // A turn that failed for a passing reason (connection, busy provider, a
  // failure on the learning side) keeps its session: the next message sees
  // the tool results and files it already produced. A refused request (too
  // long, invalid) starts a fresh session seeded with the visible history. One
  // that a safety check declined stays apart there (declined_history.mjs).
  const settled = previous.status === 'completed'
    || (previous.status === 'failed' && (previous.error?.retryable === true || isDeclined(previous.error?.message)));
  if (!prior || !prior.turn || !prior.path || !settled) return false;
  if (prior.turn === next.turn && prior.path === next.path) return true; // teaching finish guard
  return !next.regenerate && !next.unfinished && prior.turn === next.parent_turn
    && prior.path === next.parent_path;
}

const digest = value => createHash('sha256').update(JSON.stringify(value ?? '')).digest('hex');
function learnerMessages(history) {
  try { return JSON.parse(history).filter(message => message?.role === 'user').length; } catch { return 0; }
}
function summaryText(interaction, title) {
  const older = typeof interaction.history_summary === 'string' ? interaction.history_summary : '';
  return older && title + '\n' + (older.length > SEED_CHARS
    ? older.slice(0, SEED_CHARS) + `\n[... ${older.length - SEED_CHARS} characters left out here; read_surface_context with section=context has all of it ...]`
    : older);
}
function seedBranch(interaction) {
  interaction.seeded = true;
  const history = interaction.history;
  const summary = summaryText(interaction, 'Summary of the conversation before those messages:');
  if (typeof history !== 'string' || !history || history === '[]') {
    if (summary) interaction.runtime_context = [summary, interaction.runtime_context].filter(Boolean).join('\n\n');
    return;
  }
  const seed = conversationSeed(history);
  // The session never holds what is left out here: see passGap. The store itself
  // leaves out what it could not condense.
  const {learner_messages: needs = null, summarised = 0} = interaction.history_position ?? {};
  const all = needs === null || summarised + learnerMessages(history) >= needs;
  interaction.seed_gap = {needs, summary: digest(interaction.history_summary), ...(seed.whole && all ? {whole: true} : {})};
  interaction.runtime_context = [seed.text, summary, interaction.runtime_context].filter(Boolean).join('\n\n');
}

// A continued session holds the whole conversation, except what its seed left
// out: at once, or later for a model with a small window (compaction.mjs). When
// the store condenses those messages, its summary is the only place where they
// still reach the model, so the session gets each new version until the summary
// covers everything said before the session was seeded.
const GAP_TITLE = 'Summary of earlier messages that this session has not seen in full:';
const gapOf = task => task.interaction?.seed_gap ?? {whole: true};
const covers = (summarised, {needs}) => Number.isInteger(needs) && summarised >= needs;
function passGap(previous, interaction, seedShortened) {
  const {whole, ...gap} = gapOf(previous);
  if (!interaction?.native_branch) return;
  if (whole && !seedShortened) { if (gap.needs) interaction.seed_gap = {whole, ...gap}; return; }
  const summary = digest(interaction.history_summary);
  if (summary !== gap.summary) {
    const text = summaryText(interaction, GAP_TITLE);
    interaction.runtime_context = [text, interaction.runtime_context].filter(Boolean).join('\n\n');
  }
  // How far the summary has to reach stays known: the seed can still be shortened later.
  interaction.seed_gap = covers(interaction.history_position?.summarised, gap) && !seedShortened
    ? {whole: true, needs: gap.needs} : {...gap, summary};
}

// The stored session of a conversation can be gone or unreadable: a damaged
// file, a record that a move had to set aside (ADR 0108). DeepTutor keeps the
// conversation itself and sends it with every request, so a new session takes
// over from there. Only the tool results of earlier turns are lost.
function seedAgain(interaction) {
  if (interaction.seeded) return; // The lost session was this request's own.
  const gap = summaryText(interaction, GAP_TITLE), context = interaction.runtime_context;
  // passGap wrote this for the old session. The seed brings its own summary.
  if (gap && context?.startsWith(gap)) interaction.runtime_context = context.slice(gap.length).replace(/^\n\n/, '');
  delete interaction.seed_gap;
  seedBranch(interaction);
}
// Another process may still hold the session, as while a Host is replaced.
// It is whole then: the turn fails, and trying again finds everything.
const inUse = cause => cause?.name === 'SessionAlreadyOwnedError';

// Stop must always free the conversation. A healthy Host settles a stopped
// turn within a second or two; after this grace the task is closed locally
// even if the Host never reports idle, so a new message is never blocked.
export const DEFAULT_CANCEL_GRACE_MS = 5000;
const settleWithin = (promise, ms) => Promise.race([Promise.resolve(promise).catch(() => {}),
  new Promise(resolve => setTimeout(resolve, ms))]);
// The bridge stops a task whose turn failed on the DeepTutor side (a lost
// delivery, an answer that could not be posted). That is not the learner's
// Stop: the task ends as failed, keeps its session, and Continue resumes it.
export const TURN_FAILED_STOP = 'turn_failed';

export async function createExecutionTasks({ profile, workspaces, interactions, pollMs = 200,
  cancelGraceMs = DEFAULT_CANCEL_GRACE_MS }) {
  // Freeze the requested scope on admission. Delayed starts and replays may
  // inherit a stricter setting, but never gain rights from a different turn.
  const scope = (...levels) => {
    if (levels.some(value => value != null && !['workspace','full'].includes(value))) throw error('workspace_access_invalid',422);
    return workspaces.access?.()?.default_access === 'full' && !levels.includes('workspace') ? 'full' : 'workspace';
  };
  const root = join(profile, 'execution-tasks');
  await mkdir(root, { recursive: true });
  const CANCELLED = 'cancelled:', stopEntries = entries => entries.map(([id, value]) => [CANCELLED + id, value]);
  const saved = await openStateJournal(join(root, 'tasks.jsonl'), { former: { path: join(root, 'tasks.json'),
    entries: ({ tasks = {}, cancellations = {} }) => [...Object.entries(tasks), ...stopEntries(Object.entries(cancellations))] } });
  const tasks = {}, cancellations = {};
  for (const [key, value] of saved.entries) {
    if (key.startsWith(CANCELLED)) cancellations[key.slice(CANCELLED.length)] = value; else tasks[key] = value;
  }
  let closed = false;
  const drivers = new Map();
  const controllers = new Map();
  const cancelling = new Map();
  let admitting = Promise.resolve();
  // A concurrent sibling must see the committed tip before it can rebind
  // the teaching callback. Cancellation still runs without entering this queue.
  function orderedAdmission(operation) {
    const job = admitting.then(operation);
    admitting = job.catch(() => {});
    return job;
  }
  const save = (...changed) => {
    for (const task of changed) if (finished.has(task.status)) releaseRequest(task);
    return saved.save([...changed.map(task => [task.id, task]),
      ...stopEntries(changed.filter(task => cancellations[task.id]).map(task => [task.id, cancellations[task.id]]))]);
  };
  // An accepted write might have run before the process stopped. Explicit resume
  // inspects its persisted session; startup never replays the original prompt.
  function cancelled(task, seen = new Set()) {
    if (!task || seen.has(task.id)) return false;
    seen.add(task.id);
    return Boolean(task.cancel_requested_at || ['cancelling','cancelled'].includes(task.status)
      || cancellations[task.id]?.owner === task.owner || cancelled(tasks[task.parent_task_id], seen));
  }
  // Only the learner (or a cancelled parent) cancels. A bridge failure stop
  // passes through 'cancelling' but must end as a resumable failure.
  function userCancelled(task, seen = new Set()) {
    if (!task || seen.has(task.id)) return false;
    seen.add(task.id);
    return Boolean(task.cancel_requested_at || task.status === 'cancelled'
      || (task.status === 'cancelling' && !task.stop_failure)
      || cancellations[task.id]?.owner === task.owner || userCancelled(tasks[task.parent_task_id], seen));
  }
  const stopped = task => task.stop_failure && !userCancelled(task) ? 'failed' : 'cancelled';
  function failedByBridge(task) {
    task.status = 'failed';
    task.error_code = task.stop_failure;
    task.error = executionError({ code: task.stop_failure, retryable: true,
      message: 'The turn could not finish on the learning side. Continue to resume the saved task.' }, 'execution', task.id);
  }
  function rememberCancellation(task) {
    task.cancel_requested_at ??= cancellations[task.id]?.cancelled_at ?? new Date().toISOString();
    cancellations[task.id] = {owner:task.owner, cancelled_at:task.cancel_requested_at};
  }
  const found = [];
  for (const task of Object.values(tasks)) {
    const { status } = task;
    if (task.stop_failure && !userCancelled(task) && ['cancelling', 'failed'].includes(task.status)) {
      if (task.status !== 'failed') { failedByBridge(task); task.updated_at = new Date().toISOString(); }
    } else if (cancelled(task) && task.status !== 'completed') {
      if (task.status !== 'cancelled') task.updated_at = new Date().toISOString();
      rememberCancellation(task); task.status = 'cancelled';
    } else if (active.has(task.status)) {
      task.status = 'interrupted'; task.recovery = 'inspect_existing_results_before_continue';
      task.requires_context_rebind = Boolean(task.interaction?.tools?.length);
      // The caller may still be waiting for this answer. Tell it that the task
      // can be resumed, so it continues on its own instead of showing an error.
      task.error_code = 'execution_interrupted';
      task.error = executionError({ code: task.error_code, retryable: true,
        message: 'The execution service restarted. Continue to resume the saved task.' }, 'execution', task.id);
      task.updated_at = new Date().toISOString();
    }
    if (task.status !== status || finished.has(status) && task.interaction && !task.interaction.tool_catalog_digest) found.push(task);
  }
  if (found.length) await save(...found);
  // An interrupted task no longer owns the active session controller. Its
  // restored question may still be open in the separate interaction journal.
  // Old hosts did not include a binding, so allow an exact persisted run match.
  function questionCancelled(sessionId, binding) {
    if (binding?.task_id) {
      const task = tasks[binding.task_id];
      return task?.session_id === sessionId && cancelled(task);
    }
    return Boolean(binding?.run_id && Object.values(tasks).some(task => task.session_id === sessionId
      && (task.run_id === binding.run_id || task.runs?.some(run => run.run_id === binding.run_id)) && cancelled(task)));
  }
  await interactions?.discardCancelledQuestions?.(questionCancelled);
  const find = (taskId, owner) => {
    const task = tasks[taskId];
    if (!task || task.owner !== owner) throw error('execution_task_missing', 404);
    return task;
  };
  function checkSession(task) {
    if (Object.values(tasks).some(other => other.id !== task.id && active.has(other.status)
        && ((task.session_id && task.session_id === other.session_id) || (task.conversation_id
          && task.conversation_id === other.conversation_id && task.workspace_id === other.workspace_id
          && task.owner === other.owner && task.surface === other.surface)))) throw error('execution_conversation_busy');
  }
  function runEvents(task, events) {
    // Workspace events are ordered and each run occupies one contiguous
    // interval. A session can outlive any individual task or recovery.
    const scoped = [];
    for (const event of events) {
      if (event.seq <= task.start_seq) continue;
      if (Number.isSafeInteger(task.end_seq) && event.seq > task.end_seq) break;
      if (event.run_id === task.run_id) scoped.push(event);
      else if (scoped.length) break;
    }
    return scoped;
  }
  function settle(task, events) {
    const recent = runEvents(task, events);
    const ending = recent.findLast(event => event.type === 'turn/end');
    if (!ending) return false;
    task.end_seq = ending.seq;
    const scoped = recent.filter(event => event.seq <= task.end_seq);
    task.status = cancelled(task) || ['aborted', 'user', 'cancelled'].includes(ending.outcome)
      ? stopped(task) : ending.outcome === 'completed' ? 'completed' : 'failed';
    // An attempt that left no message in the session changes nothing about the one before it.
    if (ending.outcome === 'max-tokens') { task.cut = true; delete task.unfinished_answer; }
    else if (scoped.some(event => event.type === 'assistant/message' && event.text?.trim())) delete task.cut;
    task.result = scoped.filter(event => event.type === 'assistant/message').map(event => event.text).filter(Boolean).join('\n');
    if (task.status === 'failed' && task.stop_failure && cancelled(task)) failedByBridge(task);
    else if (task.status === 'failed') task.error = ending.error ?? executionError(ending.outcome === 'max-tokens'
      ? { code: 'MODEL_OUTPUT_LIMIT', message: 'MODEL_OUTPUT_LIMIT: The answer is longer than the selected model can write, and its thinking counts too. Continue to get the rest, or ask for a smaller part.' }
      : { message: 'The agent ended before completing the task.' }, 'agent', task.id);
    task.artifacts = scoped.filter(event => event.type === 'deliverables/presented')
      .flatMap(event => (event.files ?? []).map((file, index) => ({ ...file, seq: event.seq, index,
        session_id: task.session_id, url: `/api/harness/sessions/${task.session_id}/deliverables/${event.seq}/files/${index}?mode=download` })));
    task.updated_at = new Date().toISOString();
    return true;
  }
  async function drive(task, text) {
    const controller = controllers.get(task.id);
    // Continue can start a new driver on the same task while this one is
    // still inside a slow Host call (Stop stopped waiting for it). From then
    // on this driver owns nothing: it must not settle, fail or cancel the
    // resumed run, nor rewrite its sequence bounds.
    const superseded = () => controllers.get(task.id) !== controller;
    const check = () => {
      if (superseded()) throw error('execution_driver_superseded');
      if (closed || cancelled(task)) controller.abort(); controller.signal.throwIfAborted();
    };
    try {
      if (closed || task.status !== 'queued') return;
      if (!task.session_id) {
        const result = await workspaces.createSession({ workspace_id: task.workspace_id, title: task.source });
        task.session_id = result.session.id; await save(task);
        check();
      }
      if (closed || task.status !== 'queued') return;
      const previous = await workspaces.events(task.session_id).catch(async cause => {
        check();
        if (!task.interaction?.native_branch || inUse(cause)) throw cause;
        // A workspace that is not there refuses this too. The task then keeps
        // its session, which may be whole on a drive that is not connected.
        const result = await workspaces.createSession({ workspace_id: task.workspace_id, title: task.source });
        console.warn('Stored conversation cannot be opened; a new session continues it:', task.session_id, cause?.code ?? cause?.name, safeMessage(cause?.message));
        check();
        seedAgain(task.interaction);
        task.session_id = result.session.id; await save(task);
        return workspaces.events(task.session_id);
      });
      check();
      task.start_seq = previous.next_seq;
      delete task.end_seq;
      // Save queued intent before admission. A crash here pauses rather than replays.
      await save(task);
      check();
      task.workspace_access = scope(task.workspace_access ?? 'workspace');
      const result = await workspaces.turn(task.session_id, { text, llm_selection: task.llm_selection,
        access_level: task.workspace_access,
        task_context: { task_id: task.id, owner: task.owner, source: task.source, native_workspace_id: task.native_workspace_id,
          expected_model: task.resolved_model, interaction: task.interaction, source_references: task.source_references,
          conversation_id: task.conversation_id, parent_task_id: task.parent_task_id,
          provider_call_budget: task.provider_call_budget } }, controller.signal);
      if (superseded()) throw error('execution_driver_superseded');
      if (!identity(result?.run_id)) throw error('execution_run_missing');
      task.run_id = result.run_id; task.resolved_model = result.resolved_model;
      if (result.access_level === 'workspace') task.workspace_access = 'workspace';
      check();
      task.status = 'running';
      task.llm_selection = result.llm_selection ?? task.llm_selection;
      task.updated_at = new Date().toISOString(); await save(task);
      let stopDeadline = null;
      while (!closed && active.has(task.status)) {
        if (controller.signal.aborted || task.status === 'cancelling') {
          // Give the Host a short grace to record turn/end, then stop waiting
          // for it. A stuck Host must never keep the conversation locked.
          stopDeadline ??= performance.now() + cancelGraceMs;
          if (performance.now() >= stopDeadline) { controller.abort(); controller.signal.throwIfAborted(); }
        }
        const snapshot = await workspaces.events(task.session_id, { after_seq: task.start_seq });
        if (superseded()) return;
        if (closed) break;
        if (snapshot.session.status === 'idle' && !(snapshot.active_child_count > 0)) {
          // A stopped turn can become idle before the first session event.
          // Never wait indefinitely for a turn/end the idle agent cannot emit.
          if (!settle(task, snapshot.events)) throw error('execution_turn_incomplete');
          await save(task); break;
        }
        await new Promise(resolve => setTimeout(resolve, pollMs));
        if (superseded()) return;
      }
    } catch (cause) {
      if (superseded()) return; // a newer driver owns the task now
      if (terminal.has(task.status) && task.status !== 'interrupted') {
        // Stop already closed this task locally; a late driver failure must
        // not rewrite the outcome the learner was shown.
        task.updated_at = new Date().toISOString(); await save(task);
        return;
      }
      task.status = cancelled(task) ? stopped(task) : closed ? 'interrupted' : controller.signal.aborted ? 'cancelled' : 'failed';
      if (task.status === 'failed' && task.stop_failure) failedByBridge(task);
      else {
        task.error_code = /^[A-Za-z0-9_]{1,80}$/.test(cause.code ?? '') ? cause.code : 'execution_interrupted';
        task.error = executionError(cause, task.run_id ? 'execution' : 'admission', task.id);
      }
      task.updated_at = new Date().toISOString(); await save(task);
    } finally {
      const runId = task.run_id;
      if (!superseded() && task.session_id && runId && !Number.isSafeInteger(task.end_seq) && terminal.has(task.status)) {
        const end = await workspaces.events(task.session_id, { after_seq: task.start_seq }).catch(() => null);
        if (end && !superseded() && task.run_id === runId && terminal.has(task.status)) {
          task.end_seq = runEvents(task, end.events).at(-1)?.seq ?? task.start_seq;
          await save(task);
        }
      }
    }
  }
  function start(task, text) {
    // A driver that Stop stopped waiting for may still be running. Abort it
    // and take ownership; it bails out at its next step (see drive()).
    controllers.get(task.id)?.abort();
    controllers.set(task.id, new AbortController());
    const job = drive(task, text).finally(() => {
      if (drivers.get(task.id) === job) { drivers.delete(task.id); controllers.delete(task.id); }
    });
    drivers.set(task.id, job); job.catch(() => {});
  }
  const api = {
    async create(input) {
      return orderedAdmission(() => api.admit(structuredClone(input)));
    },
    /** Asked before the model condenses a long conversation: that takes up to a minute and reads all of it once
     * more. A session that goes on and holds the conversation itself does not need it. */
    async remembers({owner, native_workspace_id, conversation_id, surface, interaction, summarised}) {
      if (!identity(conversation_id) || !identity(interaction?.native_branch?.turn)) throw error('execution_conversation_invalid', 422);
      const previous = Object.values(tasks).findLast(task => task.owner === owner && task.native_workspace_id === native_workspace_id
        && task.surface === surface && task.conversation_id === conversation_id && task.session_id);
      if (!previous || !canAppend(previous, {native_workspace_id, interaction})) return {remembers: false};
      const gap = gapOf(previous);
      return {remembers: Boolean(gap.whole) && !workspaces.seedShortened?.(previous.session_id) || covers(summarised, gap)};
    },
    async admit(input) {
      if (closed) throw error('execution_host_closing', 503);
      if (!identity(input.owner) || !identity(input.task_key) || !identity(input.workspace_id)
        || typeof input.source !== 'string' || !input.source || input.source.length > 100
        || typeof input.text !== 'string' || !input.text.trim() || input.text.length > 200000) throw error('execution_task_invalid', 422);
      const id = executionTaskId(input.owner, input.source, input.task_key);
      let requested = scope(input.workspace_access, input.interaction?.workspace_access);
      if (input.parent_task_id) {
        const parent = find(input.parent_task_id, input.owner);
        if (!active.has(parent.status) || cancelled(parent)) throw error('execution_parent_not_running');
        requested = scope(requested, parent.workspace_access ?? 'workspace');
        input = {...input, workspace_id:parent.workspace_id, native_workspace_id:parent.native_workspace_id,
          llm_selection:parent.llm_selection, expected_model:parent.resolved_model, source_references:parent.source_references,
          interaction:input.interaction ? {...input.interaction, source_snapshot:parent.interaction?.source_snapshot ?? parent.source_references ?? []} : input.interaction};
      }
      const fingerprint = createHash('sha256').update(JSON.stringify([input.workspace_id, input.text, input.llm_selection ?? null, input.native_workspace_id ?? null, input.continuation_task_id ?? null, input.conversation_id ?? null, input.surface ?? null])).digest('hex');
      if (tasks[id]) {
        if (tasks[id].fingerprint !== fingerprint) throw error('execution_task_key_conflict');
        if (canonical(tasks[id].interaction?.native_branch) !== canonical(input.interaction?.native_branch))
          throw error('execution_task_key_conflict');
        if (!sameMasteryPath(tasks[id], input) || sourceSnapshot(tasks[id]) !== sourceSnapshot(input))
          throw error('execution_source_context_changed');
        if (disabled(tasks[id].interaction) !== disabled(input.interaction)) throw error('execution_tool_catalog_changed');
        return { task: publicTask(tasks[id]), reused: true };
      }
      const task = { id, owner: input.owner, source: input.source, task_key: input.task_key,
        workspace_access: requested,
        workspace_id: input.workspace_id, native_workspace_id: input.native_workspace_id ?? null,
        llm_selection: input.llm_selection ?? null, resolved_model: input.expected_model ?? null, source_references: input.source_references ?? [],
        parent_task_id: input.parent_task_id ?? null, provider_call_budget: input.provider_call_budget ?? null, prompt: input.text, fingerprint,
        conversation_id: input.conversation_id ?? null, surface: input.surface ?? null, interaction: input.interaction ?? null,
        status: cancellations[id]?.owner === input.owner ? 'cancelled' : 'queued', created_at: new Date().toISOString(), updated_at: new Date().toISOString() };
      if (input.conversation_id) {
        if (!identity(input.conversation_id)) throw error('execution_conversation_invalid', 422);
        const previous = Object.values(tasks).findLast(t => t.owner === input.owner && t.workspace_id === input.workspace_id
          && t.surface === task.surface && t.conversation_id === task.conversation_id && t.session_id);
        if (previous?.session_id && canAppend(previous, task)) {
          task.session_id = previous.session_id;
          passGap(previous, task.interaction, workspaces.seedShortened?.(previous.session_id));
        }
        else if (task.interaction?.native_branch && !input.continuation_task_id) seedBranch(task.interaction);
      }
      if (task.parent_task_id) find(task.parent_task_id, input.owner);
      if (input.continuation_task_id) {
        const previous = find(input.continuation_task_id, input.owner);
        if (!sameMasteryPath(previous, task)) throw error('execution_source_context_changed');
        if (previous.workspace_id !== input.workspace_id || !terminal.has(previous.status) || !previous.session_id)
          throw error('execution_continuation_not_ready');
        if (task.session_id !== previous.session_id) passGap(previous, task.interaction, workspaces.seedShortened?.(previous.session_id));
        task.session_id = previous.session_id;
        task.continuation_task_id = previous.id;
        task.workspace_access = scope(task.workspace_access, previous.workspace_access ?? 'workspace');
      }
      if (task.status === 'queued') checkSession(task);
      tasks[id] = task; await save(task);
      if (task.parent_task_id) {
        const parent=find(task.parent_task_id,input.owner);
        if(!active.has(parent.status)||cancelled(parent)){rememberCancellation(task);task.status='cancelled';await save(task);}
      }
      if (task.status === 'queued') start(task, task.prompt);
      return { task: publicTask(task), reused: false };
    },
    async get(id, owner, afterSeq = -1) {
      // A polling request may span final settlement. Return a single revision
      // so the caller never sees "completed" with an earlier partial event list.
      const task = publicTask(find(id, owner));
      const link = task.session_id ? { session_id_link: task.session_id } : {};
      // Queued intent is saved before turn() accepts the request. A restart
      // can mark it interrupted without ever assigning a run in this session.
      if (!task.session_id || !identity(task.run_id) || !Number.isSafeInteger(task.start_seq) || task.status === 'queued') {
        return { task, events: [], next_seq: -1, live_response: null, capabilities: null,
          jobs: [], active_job_count: 0, ...link };
      }
      // Historical cards use sequence bounds, not run IDs. Reconstruct their
      // interval independently of the caller's cursor, even after the last page.
      const historical = terminal.has(task.status);
      const cursor = historical ? task.start_seq : Math.max(afterSeq, task.start_seq);
      const snapshot = await workspaces.events(task.session_id, { after_seq: cursor });
      const scoped = runEvents(task, snapshot.events);
      const end = Math.min(snapshot.next_seq, scoped.at(-1)?.seq ?? cursor);
      const start = historical && scoped.length ? scoped[0].seq - 1 : task.start_seq;
      let capabilities = interactions && (!historical || scoped.length) ? await interactions.state(task.session_id,
        {after_seq:start, before_seq:end, active:task.status === 'running', task_poll:true}) : null;
      const current = find(id, owner);
      // Another turn can start in the same session while a delivery is being
      // read. Never attach its controls or live response to this older poll.
      const currentRun = current.run_id === task.run_id && current.status === task.status;
      if (!currentRun) capabilities = null;
      const waiting = task.status === 'running' && !cancelled(current) && capabilities?.pending_questions?.length > 0;
      // Admission can await model resolution before turn() clears the session's
      // previous live buffer. Never replay that prior answer into a new task.
      const live = snapshot.live_response;
      const liveResponse = currentRun && live?.run_id === task.run_id && task.status === 'running'
        && Number.isSafeInteger(live.start_seq) && live.start_seq > task.start_seq ? live : null;
      // A model can finish its reply before a background command settles.
      // Query by the captured run, including for historical task requests.
      const activity = workspaces.jobs?.({ session_id: task.session_id, task_id: task.id, run_id: task.run_id });
      return { task: { ...task, ...(waiting ? { status: 'awaiting_input', runtime_status: task.status } : {}) },
        jobs: activity?.jobs ?? [], active_job_count: activity?.active_count ?? 0,
        events: scoped.filter(event => event.seq > afterSeq),
        next_seq: end, live_response: liveResponse, capabilities, ...link };
    },
    async list(owner) { return { tasks: Object.values(tasks).filter(task => task.owner === owner).map(publicTask) }; },
    async cancelAdmission(input) {
      if (!identity(input.owner) || !identity(input.task_key) || typeof input.source !== 'string' || !input.source || input.source.length > 100) throw error('execution_task_invalid',422);
      const id = executionTaskId(input.owner,input.source,input.task_key);
      // A resumed task keeps its admission key. A disconnected poller may
      // only stop the run it observed, including while the next run queues.
      if (input.run_id != null) {
        if (!identity(input.run_id)) throw error('execution_task_invalid',422);
        const current = tasks[id];
        if (!current || current.run_id !== input.run_id)
          return { ...(current ? {task:publicTask(current)} : {}), cancelled:false, stale:true };
      }
      if (tasks[id]) return api.cancel(id,input.owner);
      cancellations[id] = {owner:input.owner, cancelled_at:new Date().toISOString()};
      await saved.save(stopEntries([[id, cancellations[id]]])); return {task:{id,status:'cancelled'},pending_admission_cancelled:true};
    },
    async cancel(id, owner, options) {
      const task = find(id, owner);
      // The HTTP route forwards its optional body object here. Only the
      // bridge's own failure stop is recognised; anything else is a Stop.
      if (options?.stop_reason === TURN_FAILED_STOP) return api.stopFailed(task, options.run_id);
      if (cancelling.has(id) && !task.stop_failure) return cancelling.get(id);
      if (['completed', 'cancelled'].includes(task.status)) return { task: publicTask(task) };
      // A learner's Stop overrides an in-flight failure stop: same teardown,
      // but the outcome is 'cancelled'.
      if (cancelling.has(id)) {
        rememberCancellation(task);
        delete task.stop_failure; await save(task);
        await cancelling.get(id);
        return { task: publicTask(task) };
      }
      const job = api.cancelOnce(task).finally(() => cancelling.delete(id));
      cancelling.set(id, job);
      return job;
    },
    async stopFailed(task, runId) {
      const {id} = task;
      if (runId != null && (!identity(runId) || task.run_id !== runId)) return { task: publicTask(task), stale: true };
      if (cancelling.has(id)) return cancelling.get(id);
      if (terminal.has(task.status) || cancelled(task)) return { task: publicTask(task) };
      task.stop_failure = 'execution_turn_failed';
      const job = api.cancelOnce(task, { failure: true }).finally(() => cancelling.delete(id));
      cancelling.set(id, job);
      return job;
    },
    async cancelOnce(task, { failure = false } = {}) {
      const {id, owner} = task;
      const wasActive = active.has(task.status);
      if (!failure) rememberCancellation(task);
      task.status = 'cancelling'; controllers.get(id)?.abort(); await save(task);
      await interactions?.discardCancelledQuestions?.(questionCancelled);
      await Promise.all(Object.values(tasks).filter(child => child.parent_task_id === id && child.status !== 'completed').map(child => api.cancel(child.id,owner)));
      // A past task may share a session with a newer turn. Persist its cancelled
      // intent without aborting that newer turn on a repeated cancel request.
      // Both waits are bounded: Stop always frees the conversation.
      if (wasActive && task.session_id) await settleWithin(workspaces.cancel(task.session_id, { task_id: id }), cancelGraceMs);
      if (wasActive) await settleWithin(drivers.get(id), cancelGraceMs + 1000);
      if (stopped(task) === 'failed') failedByBridge(task);
      else task.status = 'cancelled';
      task.updated_at = new Date().toISOString(); await save(task);
      return { task: publicTask(task) };
    },
    async rebind(id, owner, interaction) {
      return orderedAdmission(() => api.rebindNow(id, owner, interaction));
    },
    async rebindNow(id, owner, interaction) {
      const task = find(id,owner);
      if (closed) throw error('execution_host_closing', 503);
      if (cancelled(task)) throw error('execution_task_cancelled');
      if (!interaction || interaction.surface !== task.surface || typeof interaction.context_ref !== 'string'
        || !Array.isArray(interaction.tools)) throw error('execution_context_invalid',422);
      if(canonical(task.interaction?.binding_identity??null)!==canonical(interaction.binding_identity??null)
        || sourceSnapshot(task) !== sourceSnapshot({interaction}))
        throw error('execution_source_context_changed');
      if (disabled(task.interaction) !== disabled(interaction)
          || catalogDigest(task.interaction) !== catalogDigest({tools:interaction.tools})) throw error('execution_tool_catalog_changed');
      // Continue creates a new native user row while the Harness task keeps
      // its original idempotency key, tool permissions and execution context.
      const prior = nativeTip(task), tip = interaction.native_branch;
      const advance = canonical(prior) !== canonical(tip);
      if (advance) {
        const binding = interaction.binding_identity;
        if (!identity(prior?.turn) || !identity(prior.path) || !identity(tip?.turn) || !identity(tip.path)
            || tip.regenerate || tip.turn === prior.turn || tip.parent_turn !== prior.turn || tip.parent_path !== prior.path
            || !task.conversation_id || !task.native_workspace_id || binding?.owner !== task.owner
            || binding.workspace !== task.native_workspace_id || binding.conversation !== task.conversation_id) {
          throw error('execution_source_context_changed');
        }
        checkSession(task);
        const latest = Object.values(tasks).findLast(other => other.owner === task.owner && other.surface === task.surface
          && other.source === task.source && other.native_workspace_id === task.native_workspace_id
          && other.conversation_id === task.conversation_id);
        if (latest !== task) throw error('execution_source_context_changed');
      }
      // During queued admission the session may still hold the previous turn.
      // Update the pending reference in place, without rebinding an older run.
      const next = {...task.interaction, context_ref:interaction.context_ref};
      const rebound = scope(task.workspace_access ?? 'workspace', interaction.workspace_access);
      if (active.has(task.status) && rebound !== task.workspace_access)
        throw error('execution_access_changed');
      if (!active.has(task.status)) task.workspace_access = rebound;
      if (task.session_id && task.status === 'running') await workspaces.rebind?.(task.session_id,task.id,next);
      if (cancelled(task)) throw error('execution_task_cancelled');
      if (task.interaction) task.interaction.context_ref = next.context_ref;
      else task.interaction = next;
      if (advance) {
        task.native_tip = structuredClone(tip);
        task.unfinished_answer = unfinishedAnswer(interaction.history);
      }
      task.requires_context_rebind = false;
      await save(task); return {task:publicTask(task)};
    },
    async resume(id, owner, interaction) {
      return orderedAdmission(() => api.resumeNow(id, owner, interaction));
    },
    async resumeNow(id, owner, interaction) {
      const task = find(id, owner);
      if (cancelled(task)) throw error('execution_task_cancelled');
      if (interaction) await api.rebindNow(id,owner,interaction);
      if (closed) throw error('execution_host_closing', 503);
      if (cancelled(task)) throw error('execution_task_cancelled');
      if (active.has(task.status) || task.status === 'completed') return { task: publicTask(task), reused: true };
      if (task.requires_context_rebind || task.interaction?.tools?.length && !interaction) throw error('execution_context_rebind_required');
      checkSession(task);
      task.runs = [...(task.runs ?? []), {run_id:task.run_id,start_seq:task.start_seq,end_seq:task.end_seq,status:task.status,
        result:task.result,artifacts:task.artifacts}];
      for (const field of ['error_code','error','run_id','start_seq','end_seq','result','artifacts','recovery','stop_failure']) delete task[field];
      task.status = 'queued'; await save(task);
      if (closed || cancelled(task)) return {task:publicTask(task),reused:true};
      start(task, resumeText(task));
      return { task: publicTask(task), reused: false };
    },
    async close() {
      closed = true;
      for (const controller of controllers.values()) controller.abort();
      // Shutdown is bounded like Stop: a stuck Host cannot hold the app open.
      await settleWithin(Promise.allSettled(Object.values(tasks).filter(task => active.has(task.status) && task.session_id)
        .map(task => workspaces.cancel(task.session_id, { task_id: task.id, interrupted: true }))), cancelGraceMs);
      await settleWithin(Promise.allSettled([...drivers.values()]), cancelGraceMs + 1000);
      const open = Object.values(tasks).filter(task => active.has(task.status));
      for (const task of open) task.status = cancelled(task) ? 'cancelled' : 'interrupted';
      await save(...open);
    },
  };
  return api;
}

export async function executionTaskRequest(tasks, method, path, query, body) {
  if (!path.startsWith('/execution-tasks')) return null;
  const owner = method === 'GET' ? query.get('owner') : body.owner;
  if (!identity(owner)) throw error('execution_owner_required', 422);
  if (path === '/execution-tasks' && method === 'POST') return tasks.create(body);
  if (path === '/execution-tasks/cancel-admission' && method === 'POST') return tasks.cancelAdmission(body);
  if (path === '/execution-tasks/remembers' && method === 'POST') return tasks.remembers(body);
  if (path === '/execution-tasks' && method === 'GET') return tasks.list(owner);
  const match = /^\/execution-tasks\/(task-[a-f0-9]{32})(?:\/(cancel|resume|rebind))?$/.exec(path);
  if (!match) throw error('execution_task_missing', 404);
  if (method === 'GET' && !match[2]) {
    const after = Number(query.get('after_seq') ?? -1);
    if (!Number.isSafeInteger(after) || after < -1) throw error('execution_cursor_invalid', 422);
    return tasks.get(match[1], owner, after);
  }
  if (method === 'POST' && match[2] === 'cancel') {
    const stop = body.interaction && typeof body.interaction === 'object' ? body.interaction : null;
    return tasks.cancel(match[1], owner, stop?.stop_reason === TURN_FAILED_STOP
      ? { stop_reason: TURN_FAILED_STOP, run_id: stop.run_id } : undefined);
  }
  if (method === 'POST' && match[2]) return tasks[match[2]](match[1], owner, body.interaction);
  throw error('execution_method_invalid', 405);
}
