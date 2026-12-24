/**
 * An answer that goes in circles ends (ADR-0101).
 *
 * The agent loop has no limit of its own. A model that asked for the same
 * failing tool again and again kept going, ten requests a second with a fast
 * service, each of them paid, until the learner pressed Stop. The number of steps
 * says nothing: reading a long book takes many. A step that brings nothing new
 * does: each of its calls failed, or gave what the same call had given before.
 * Failures that differ from each other can be a search, and the same key pressed
 * again can turn a page, so they get longer.
 */
import { createHash } from 'node:crypto';
import { LlmError } from '@deepseek-ai/dsh-llm';

export const REPEATS = 'model_repeats_itself';
export const TELL_AFTER = 4, END_AFTER = 15, END_TRIES_AFTER = 45;

const STOPPED = 'The model kept repeating the same step without getting further, so it was stopped. Word the task differently or choose another model.';
const NOTE = `[The last ${TELL_AFTER} steps or more brought nothing new: every call failed, or gave the same result as before. The same call `
  + 'will not give anything else. Change the arguments, use another tool, or answer now with what you have and say what is missing.]';

/** Tools that watch something which goes on by itself: the same state twice is not a circle. */
const WATCHING = new Set(['job_output', 'job_list', 'document_queue', 'document_engine_status', 'prepare_documents', 'read_task_progress']);
/** Tools that act on a screen: they say the same, and the screen has changed. */
const ON_SCREEN = /^(?:cua_driver_native__|mcp__playwright-mcp__)/;
/** Some of them only look. A program may take a while, so the model is told later than for a file. */
const LOOKING = /__(?:browser_snapshot|browser_take_screenshot|get_desktop_state|get_window_state|list_apps|list_windows|verify_state)$/;

/** Every failure has a number of its own, and many results the time of day. */
const lasting = text => text.replace(/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}/gi, 'id').replace(/\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?/g, 'time');
/** Each reading of a window has a number of its own (s0000000a), which also names its controls. */
const unnumbered = (name, text) => name.startsWith('cua_driver_native__') ? text.replace(/\bs[0-9a-f]{8}\b/g, 'reading') : text;
const fingerprint = (exec, content) => createHash('sha256').update(unnumbered(exec.name, lasting(JSON.stringify([exec.name, exec.arguments ?? null, content])))).digest('base64');

const withNote = content => {
  const last = content.at(-1);
  return last?.type === 'text' ? [...content.slice(0, -1), { ...last, text: `${last.text}\n${NOTE}` }] : [...content, { type: 'text', text: NOTE }];
};

export function installRepeatedSteps(ctx) {
  const turns = new WeakMap(), counted = new WeakSet();
  ctx.on('agent/pre-step', async ({ agent, turn }, next) => {
    let state = turns.get(agent);
    if (state?.turn !== turn) turns.set(agent, state = { turn, seen: new Set(), idle: 0, same: 0, called: false, moved: false, tried: false });
    if (state.moved) state.idle = state.same = 0;
    else if (state.called) { state.idle += 1; if (!state.tried) state.same += 1; }
    state.called = state.moved = state.tried = false;
    if (state.same >= END_AFTER || state.idle >= END_TRIES_AFTER) throw new LlmError(STOPPED, REPEATS);
    return next();
  });
  /** Whether the call brought something new; it is counted once. */
  const count = (exec, result) => {
    const state = turns.get(exec.agent);
    if (!state || counted.has(exec)) return true;
    counted.add(exec);
    const key = fingerprint(exec, result.content), fresh = !state.seen.has(key);
    state.seen.add(key);
    state.called = true;
    const acted = !result.isError && ON_SCREEN.test(exec.name);
    if (fresh || acted) state.tried = true;
    const moved = !result.isError && (fresh || WATCHING.has(exec.name));
    if (moved) state.moved = true;
    return moved || state.idle + 1 < (acted ? (LOOKING.test(exec.name) ? END_AFTER : Infinity) : TELL_AFTER);
  };
  ctx.on('tools/post-execute', async (exec, result, next) => {
    const decision = await next();
    if (count(exec, result) || decision.kind !== 'accept' || decision.value !== undefined) return decision;
    return { ...decision, content: withNote(decision.content ?? result.content ?? []) };
  });
  // A call that broke off, or was not allowed, may not come to the hook above.
  ctx.on('tools/result', (exec, result) => { count(exec, result); });
}
