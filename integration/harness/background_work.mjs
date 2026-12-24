/** The one ledger for work that goes on behind the screens (ADR 0104).
 *
 * It holds what is to be done, for whom and how far it is, and it decides what
 * may start. It does none of the work: a module of the Host (background_runner.mjs)
 * or a runner in another process (background_work_http.mjs) does, through the
 * same calls and with the number of its grant.
 *
 *  1. One writer for each piece of data. Work names what it writes. The number
 *     of a grant grows; a call with an older number is refused.
 *  2. Every step can go on after a break. Results and paid answers of a model
 *     are on disk before the step counts as done.
 *  3. What the learner does now goes first.
 *  4. The state shown is true. Work with a missing step is never "done". */
import { createHash } from 'node:crypto';
import { mkdir, readdir, rm, stat } from 'node:fs/promises';
import { basename, dirname, join } from 'node:path';
import { readStateFile, writeStateFile } from './state_files.mjs';
import { PRIORITIES, SEAT_NEEDED, isOver, rank, toldFailure } from './background_seats.mjs';

export const FINISHED = new Set(['done', 'partial', 'failed', 'stopped']);
const STATES = new Set([...FINISHED, 'queued', 'running', 'waiting', 'stopping']);
const WORK_ID = /^work-[a-f0-9]{32}$/;
/** Tries of one step while other requests on the same connection get through. */
const OWN_FAILURES = 5;
/** Tries of a step whose failure does not come from a model connection. */
const LOOSE_FAILURES = 8;
const STORAGE_PAUSE_MS = 30_000;

export const fail = (code, status = 409, message = code) => Object.assign(new Error(message), { code, status });
const digest = value => createHash('sha256').update(canonical(value)).digest('hex').slice(0, 32);
function canonical(value) {
  if (Array.isArray(value)) return '[' + value.map(item => canonical(item ?? null)).join(',') + ']';
  if (value && typeof value === 'object') return '{' + Object.keys(value).filter(key => value[key] !== undefined).sort().map(key => JSON.stringify(key) + ':' + canonical(value[key])).join(',') + '}';
  return JSON.stringify(value) ?? 'null';
}
const text = (value, name, most = 300) => typeof value === 'string' && value && value.length <= most ? value : (() => { throw fail(name, 422); })();
export const workId = (workspace, key) => 'work-' + digest([workspace, key]);
/** ADR 0101 names a failure and says whether asking again helps. Anything else is a fault in the work itself. */
export function failureOf(cause) {
  const told = toldFailure(cause);
  if (told) return { ...told, ...(cause.connection ? { connection: cause.connection } : {}), ...(cause.model ? { model: cause.model } : {}), message: String(told.message ?? told.name).slice(0, 1000) };
  return { name: String(cause?.code ?? 'WORK_ERROR'), again: 'never', scope: 'request', message: String(cause?.message ?? cause).slice(0, 1000) };
}
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done; }); return { promise, resolve }; };

export async function createBackgroundWork({
  directory, seats, send, clock = Date.now, tickMs = 1_000,
  /** Work of a class that may run at once. "now" has no limit. */
  slots = { next: 4, background: 3 },
  /** Awake time without a sign after which a runner counts as gone. */
  leaseMs = 30_000, hostLeaseMs = 15 * 60_000,
  stopGraceMs = 5_000, closeMs = 3_000, sliceMs = 120_000, gatherMs = 100, keepMs = 14 * 86_400_000, crashLimit = 3,
} = {}) {
  const works = new Map(), lives = new Map(), kinds = new Map(), savers = new Map();
  const unsaved = new Set(), telling = new Set(), arriving = new Map(), removing = new Set(), held = new Map(), claimers = [], pollers = new Set(), listeners = new Set();
  let closed = false, awake = 0, lastTick = clock(), revision = clock(), number = 0, removed = {}, blocked = new Map();

  // ---- files -------------------------------------------------------------
  const folder = id => join(directory, id);
  const stepFile = (id, key) => join(folder(id), 'step-' + digest(key) + '.json');
  const answerFile = (id, key) => join(folder(id), 'answer-' + key + '.json');
  /** Whole-file saves of one work, in order. Calls that meet share the next one. */
  function save(work) {
    if (works.get(work.id) !== work) return Promise.resolve();
    let saver = savers.get(work.id);
    if (!saver) savers.set(work.id, saver = { active: null, next: null });
    const start = () => {
      saver.next = null;
      if (works.get(work.id) !== work) return Promise.resolve();
      const active = writeStateFile(join(folder(work.id), 'work.json'), JSON.stringify(work))
        .then(() => { unsaved.delete(work.id); }, cause => { unsaved.add(work.id); throw cause; })
        .finally(() => { if (saver.active === active) saver.active = null; });
      return saver.active = active;
    };
    if (!saver.active) return start();
    return saver.next ??= saver.active.catch(() => {}).then(start);
  }
  /** Save where a failure must not break off anything. The clock tries again. */
  const keep = work => save(work).then(() => true, cause => { console.warn('Background work is not saved yet:', cause.code ?? cause.message); return false; });
  const saveLedger = () => writeStateFile(join(directory, 'ledger.json'), JSON.stringify({ version: 1, number, removed }));
  /** Numbers start from the time, so that a lost ledger does not begin below
   * the numbers other modules have stored beside their data. */
  const nextNumber = () => number = Math.max(number + 1, clock());

  // ---- views -------------------------------------------------------------
  const priorityOf = work => Object.values(work.wanted_by).reduce((best, one) => rank(one) < rank(best) ? one : best, 'background');
  function shown(work) {
    if (work.state === 'queued' && blocked.has(work.id)) return { state: 'waiting', reason: blocked.get(work.id) };
    const live = lives.get(work.id);
    if (work.state === 'running' && seats && (live?.inflight.size || live?.runner)) {
      const mine = seats.list().filter(entry => entry.what === work.id);
      if (mine.length && mine.every(entry => entry.waiting)) return { state: 'waiting', reason: { code: 'seat', connection: mine[0].connection } };
    }
    if (work.state === 'waiting' && work.reason.code === 'connection') {
      // A longer limit since then is shown as it is now.
      const still = seats?.blocked(work.reason.connection, work.reason.model);
      if (still?.retry_after_ms !== undefined) return { state: 'waiting', reason: { ...work.reason, name: still.name, until: clock() + still.retry_after_ms } };
    }
    return { state: work.state, reason: work.reason };
  }
  function view(work, { steps = true } = {}) {
    const live = lives.get(work.id), done = work.steps.filter(step => step.state === 'done').length;
    const calls = Object.values(work.calls);
    return structuredClone({
      id: work.id, key: work.key, kind: work.kind, title: work.title, workspace: work.workspace, ...shown(work),
      priority: priorityOf(work), wanted_by: Object.keys(work.wanted_by), round: work.round, revision: work.revision ?? 0,
      progress: { done, total: work.steps.length, ...(live?.progress ? { step: live.progress } : {}) },
      ...(steps ? { steps: work.steps.map(({ key, title, state, failure }) => ({ key, title, state, ...(failure ? { failure } : {}) })) } : {}),
      missing: work.missing, result: work.result, stopped_by: work.stopped_by,
      // Every request to a model is on record (ADR 0041), the ones cut off too.
      model_calls: { asked: calls.reduce((sum, call) => sum + call.asked, 0), answered: calls.filter(call => call.state === 'answered').length },
      created_at: work.created_at, finished_at: work.finished_at,
    });
  }
  function changed(work) {
    work.revision = ++revision;
    for (const poller of [...pollers]) poller();
  }
  const find = (id, workspace) => {
    const work = works.get(id);
    // Somebody else's work is not there, not forbidden.
    if (!work || workspace !== undefined && work.workspace !== workspace) throw fail('WORK_MISSING', 404);
    return work;
  };

  // ---- time --------------------------------------------------------------
  const ticker = setInterval(tick, tickMs);
  ticker.unref?.();
  function tick() {
    const now = clock(), passed = now - lastTick, step = Math.min(Math.max(0, passed), 2 * tickMs);
    lastTick = now; awake += step;
    for (const live of [...lives.values()]) {
      if (live.releasing) continue;
      // The computer slept or the Host stood still. A runner gets its whole
      // time again before it is judged (ADR 0036).
      if (passed > 5 * tickMs) live.left = live.runner ? leaseMs : hostLeaseMs;
      live.left -= step;
      if (live.left <= 0) void lost(live);
    }
    for (const id of unsaved) { const work = works.get(id); if (work) void keep(work).then(saved => { if (saved) tell(work); }); else unsaved.delete(id); }
    for (const file of held.keys()) void writeHeld(file);
    wake();
  }
  const pause = (code, ms, more = {}) => ({ code, from: clock(), until: clock() + ms, ...more });
  function isDue({ reason }) {
    if (reason.code === 'connection' && seats) return !seats.blocked(reason.connection, reason.model);
    if (reason.code === 'other_work') return !works.has(reason.on) || FINISHED.has(works.get(reason.on).state);
    return reason.until !== undefined && isOver(reason, clock());
  }
  function wake() {
    if (closed) return;
    let some = false;
    for (const work of works.values()) if (work.state === 'waiting' && isDue(work)) { queue(work); some = true; }
    if (some || blocked.size) pump();
  }
  const offSeats = seats?.onChange(() => { wake(); });

  // ---- what may start ----------------------------------------------------
  function queue(work) { work.state = 'queued'; work.reason = null; work.queued_at = clock(); changed(work); void keep(work); }
  const runnerOf = work => kinds.get(work.kind) ? 'host' : claimers.find(claimer => claimer.kinds.includes(work.kind));
  const queuedInOrder = () => [...works.values()].filter(work => work.state === 'queued' && !lives.has(work.id) && !arriving.has(work.id))
    .sort((a, b) => rank(priorityOf(a)) - rank(priorityOf(b)) || a.queued_at - b.queued_at || a.since - b.since);
  const runningOf = name => [...lives.values()].filter(live => priorityOf(live.work) === name).length;
  function pump() {
    if (closed) return;
    const taken = new Map(), before = blocked;
    for (const live of lives.values()) for (const target of live.work.targets) taken.set(target, live.work.id);
    blocked = new Map();
    for (const work of queuedInOrder()) {
      const runner = runnerOf(work), name = priorityOf(work);
      if (!runner) { blocked.set(work.id, { code: 'runner' }); continue; }
      const target = work.targets.find(one => taken.has(one));
      const full = name !== 'now' && runningOf(name) >= slots[name];
      if (target) blocked.set(work.id, { code: 'other_work', on: taken.get(target), target });
      // Whoever comes later must not take what an earlier one waits for.
      for (const one of work.targets) if (!taken.has(one)) taken.set(one, work.id);
      if (!target && !full) grant(work, runner);
    }
    for (const work of works.values()) if (canonical(before.get(work.id)) !== canonical(blocked.get(work.id))) changed(work);
  }
  function grant(work, runner) {
    const claimer = runner === 'host' ? null : runner;
    if (claimer) claimer.taken();
    const live = open(work, nextNumber(), claimer && { name: claimer.name, boot: claimer.boot });
    work.state = 'running'; work.reason = null;
    work.grant = { number: live.number, runner: live.runner };
    changed(work);
    // The number is on disk before anything is written with it.
    save(work).then(() => {
      if (claimer) return claimer.resolve(handout(live));
      return kinds.get(work.kind)(handout(live));
    }).catch(cause => {
      claimer?.resolve(null);
      if (lives.get(work.id) !== live || live.releasing) return;
      live.wait = pause('storage', STORAGE_PAUSE_MS, { message: String(cause.message).slice(0, 300) });
      return release(live);
    }).catch(cause => console.warn('Background work could not be started:', cause.code ?? cause.message));
  }
  function open(work, own, runner) {
    const live = { work, number: own, runner, left: runner ? leaseMs : hostLeaseMs, since: awake, controller: new AbortController(), ended: deferred(),
      draining: false, wait: null, void: false, releasing: false, replanned: false, progress: null, made: 0, writes: new Set(), inflight: new Map(), wakers: new Set() };
    lives.set(work.id, live);
    return live;
  }
  const handout = live => ({ id: live.work.id, key: live.work.key, kind: live.work.kind, number: live.number, workspace: live.work.workspace,
    input: structuredClone(live.work.input), context: structuredClone(live.work.context ?? {}), targets: [...live.work.targets], priority: priorityOf(live.work), ...(live.runner ? { lease_ms: leaseMs } : { signal: live.controller.signal }) });

  // ---- the end of a grant ------------------------------------------------
  /** Work that waits holds nothing. A grant ends in one order only: save, tell,
   * and give back the right to write last (case 20). */
  async function release(live, finish) {
    if (live.releasing) return live.ended.promise;
    const { work } = live;
    live.releasing = true;
    // A write that has begun ends before the next writer begins.
    while (live.writes.size) await Promise.allSettled([...live.writes]);
    for (const step of work.steps) if (step.state === 'running') putBack(step, true);
    let change;
    if (work.state === 'stopping') change = { state: 'stopped', reason: live.void ? { code: 'not_confirmed' } : null };
    else if (finish && !work.next) change = finish;
    else if (live.draining && !Object.keys(work.wanted_by).length) change = { state: 'stopped', reason: null, stopped_by: 'nobody' };
    else if (live.wait) change = { state: 'waiting', reason: live.wait };
    // Whoever gave way goes to the end. What was only broken off keeps its place:
    // others wait for it and may need what it makes.
    else change = { state: 'queued', reason: null, ...(live.yielded ? { queued_at: clock() } : {}) };
    Object.assign(work, change, { grant: null });
    if (FINISHED.has(work.state)) finished(work);
    const saved = await keep(work);
    changed(work);
    if (saved) tell(work);
    if (saved && work.state === 'done') await tidy(work);
    if (lives.get(work.id) === live) lives.delete(work.id);
    if (work.next) { const { next } = work; delete work.next; replaceInput(work, next); void keep(work); }
    live.ended.resolve();
    wake(); pump();
  }
  /** Work that runs every day would otherwise keep the files of every day. */
  async function tidy(work) {
    const steps = new Set(work.steps.map(step => step.key)), files = new Set(['work.json', ...work.steps.map(step => 'step-' + digest(step.key) + '.json')]);
    for (const [key, call] of Object.entries(work.calls)) if (steps.has(call.step)) files.add('answer-' + key + '.json'); else delete work.calls[key];
    await letGo(work.id, files);
    const old = (await readdir(folder(work.id)).catch(() => [])).filter(name => /^(step|answer)-[a-f0-9]{32}\.json$/.test(name) && !files.has(name));
    // A virus scanner holds a new file for a moment. One that stays held does not keep the others.
    const kept = (await Promise.allSettled(old.map(name => rm(join(folder(work.id), name), { force: true, maxRetries: 5, retryDelay: 200 })))).filter(one => one.status === 'rejected');
    if (kept.length) console.warn('Old files of background work are left behind:', work.id, kept.length, kept[0].reason.code);
  }
  function finished(work) {
    work.finished_at = clock(); work.told = false;
    work.missing = work.steps.filter(step => step.state !== 'done').map(({ key, title, failure }) => ({ key, title, ...(failure ? { failure } : {}) }));
    // Work that was only started for this one is not wanted by it any more.
    for (const other of [...works.values()]) if ('work:' + work.id in other.wanted_by) leaveNow(other, 'work:' + work.id);
  }
  function tell(work) {
    if (!listeners.size || work.told !== false || telling.has(work.id)) return;
    telling.add(work.id);
    const told = [...listeners].map(async listener => listener(view(work)));
    Promise.all(told).then(() => { work.told = true; return keep(work); }, cause => console.warn('Nobody took the end notice:', cause.message)).finally(() => telling.delete(work.id));
  }
  /** The runner is gone: its process died, or it gave no sign for too long. */
  function lost(live) {
    live.void = true;
    live.controller.abort(fail('WORK_NUMBER_OLD'));
    unfinishedSteps(live.work);
    for (const waker of [...live.wakers]) waker();
    return release(live);
  }
  /** A step that did not come to its end goes back into the queue. With an
   * effect outside, only the learner knows whether that has happened. */
  const putBack = (step, uncertain) => Object.assign(step, { state: uncertain && step.effect ? 'unclear' : 'queued', starts: 0 });
  /** Steps that were under way when their process ended without a word. */
  function unfinishedSteps(work) {
    // Planned again, because planning finds results that reached the disk
    // when the ledger did not get to say so.
    work.planned = false;
    for (const step of work.steps) if (step.state === 'running') {
      // Sending or running something twice can do harm. The learner decides.
      if (step.effect) step.state = 'unclear';
      // A step that takes the app down each time must not do so at every start.
      else if (step.starts >= crashLimit) { step.state = 'failed'; step.failure = { name: 'WORK_STEP_ENDED_APP', again: 'never', message: 'The app ended ' + step.starts + ' times during this step.' }; }
      else step.state = 'queued';
    }
  }
  const mustEnd = live => closed || live.draining || live.wait !== null || live.void || live.work.state === 'stopping';
  function shouldYield(live) {
    const own = rank(priorityOf(live.work)), name = PRIORITIES[own];
    for (const other of queuedInOrder()) {
      if (blocked.get(other.id)?.code === 'runner') continue;
      if (rank(priorityOf(other)) < own && other.targets.some(target => live.work.targets.includes(target))) return true;
      if (name !== 'now' && priorityOf(other) === name && !blocked.has(other.id) && awake - live.since > sliceMs && runningOf(name) >= slots[name]) return true;
    }
    return false;
  }

  /** The grant that belongs to a number, or a refusal (rule 1). */
  function current(id, own, { ending = false } = {}) {
    const live = lives.get(id);
    if (!live || live.number !== own || live.void || live.releasing) throw fail('WORK_NUMBER_OLD');
    live.left = live.runner ? leaseMs : hostLeaseMs;
    if (!ending && mustEnd(live)) throw fail('WORK_ENDED');
    return live;
  }
  const stepOf = (work, key) => work.steps.find(step => step.key === key) ?? (() => { throw fail('WORK_STEP_MISSING', 404); })();
  /** Hold the grant until this write has ended, whatever happens meanwhile. */
  function during(live, promise) {
    live.writes.add(promise);
    const clear = () => live.writes.delete(promise);
    promise.then(clear, clear);
    return promise;
  }

  // ---- requests ----------------------------------------------------------
  /** The product is gone or cannot be opened. The steps make it again, from the
   * answers that are on disk. What has an effect outside is not done twice. */
  function makeAgain(work) {
    for (const step of work.steps) if (!step.effect) Object.assign(step, { state: 'queued', starts: 0 });
    work.redo = true; work.planned = false;
  }
  /** Put work in the queue again. Finished steps stay, only the rest is done. */
  function begin(work, { input, occurrence, redo = false } = {}) {
    if (input !== undefined) { work.input = input; work.input_digest = digest(input); }
    if (occurrence !== undefined) work.occurrence = occurrence;
    for (const step of work.steps) if (step.state !== 'done') Object.assign(step, { state: 'queued', starts: 0, tries: 0, failure: undefined });
    delete work.redone;
    if (redo) makeAgain(work);
    Object.assign(work, { planned: false, state: 'queued', reason: null, result: null, missing: [], stopped_by: null, finished_at: null, told: true, queued_at: clock(), round: work.round + 1 });
    changed(work);
  }
  /** New content for work that has not ended. What it waits for stays. */
  function replaceInput(work, next) {
    const { state, reason } = work;
    begin(work, next);
    if (state === 'waiting') Object.assign(work, { state, reason });
  }
  function setPriority(work) {
    const priority = priorityOf(work);
    seats?.raise(work.id, priority);
    // Whoever waits for other work lends it the own place in the order.
    for (const other of works.values()) {
      const name = 'work:' + work.id;
      if (name in other.wanted_by && other.wanted_by[name] !== priority) { other.wanted_by[name] = priority; setPriority(other); }
    }
  }
  /** Ask for work. The same key is the same work: a second request joins it.
   * `occurrence` is for schedules: the latest time that has passed. Work runs
   * once for it, however often it is named (case 18). */
  /* `input` is kept as plain text beside the work: names and settings, never a key.
   * `context` is kept too and changes nothing about the result, such as whose model
   * does it. The latest one counts, and a new one is no reason to do work again. */
  async function request({ workspace, key, kind, title = '', input = {}, context = {}, targets = [], priority = 'background', wanted_by, by = 'app', occurrence, gone = false }) {
    if (closed) throw fail('WORK_CLOSING', 503);
    text(workspace, 'WORK_WORKSPACE_REQUIRED'); text(key, 'WORK_KEY_REQUIRED'); text(kind, 'WORK_KIND_REQUIRED', 100); text(wanted_by, 'WORK_REQUESTER_REQUIRED');
    rank(priority);
    if (!['app', 'learner'].includes(by) || typeof title !== 'string' || !input || typeof input !== 'object' || !context || typeof context !== 'object') throw fail('WORK_REQUEST_INVALID', 422);
    if (!Array.isArray(targets) || !targets.every(target => typeof target === 'string' && /^[a-z][a-z-]*:.{1,300}$/.test(target))) throw fail('WORK_TARGET_INVALID', 422);
    // While data is being deleted nobody starts to write it again.
    if (targets.some(target => removing.has(target))) throw fail('WORK_TARGET_REMOVED');
    if (occurrence !== undefined && !Number.isSafeInteger(occurrence)) throw fail('WORK_REQUEST_INVALID', 422);
    const id = workId(workspace, key), input_digest = digest(input);
    // The same request a moment earlier is still being written. Join it then.
    while (arriving.has(id)) await arriving.get(id);
    let work = works.get(id);
    if (work && work.kind !== kind) throw fail('WORK_KEY_TAKEN');
    if (!work) {
      work = { version: 1, id, key, workspace, kind, title: title.slice(0, 300), targets: [...new Set(targets)], input, input_digest, context, occurrence, wanted_by: { [wanted_by]: priority },
        since: nextNumber(), round: 1, steps: [], planned: false, state: 'queued', reason: null, result: null, missing: [], stopped_by: null, grant: null,
        questions: {}, calls: {}, told: true, created_at: clock(), queued_at: clock(), finished_at: null };
      works.set(id, work); changed(work);
      const arrived = deferred(); arriving.set(id, arrived.promise);
      // Nothing starts before it is on disk, so nothing accepted can be lost.
      try { await mkdir(folder(id), { recursive: true }); await save(work); }
      catch (cause) { works.delete(id); throw fail('WORK_NOT_SAVED', 507, cause.message); }
      finally { arriving.delete(id); arrived.resolve(); }
      if (works.get(id) !== work) throw fail('WORK_TARGET_REMOVED');
      pump();
      return view(work);
    }
    if (occurrence !== undefined && work.occurrence !== undefined && occurrence <= work.occurrence) return view(work);
    const newer = occurrence !== undefined, other = input_digest !== work.input_digest, next = { input, ...(newer ? { occurrence } : {}) };
    if (rank(priority) < rank(work.wanted_by[wanted_by] ?? 'background') || !(wanted_by in work.wanted_by)) work.wanted_by[wanted_by] = priority;
    work.targets = [...new Set([...work.targets, ...(lives.has(id) ? [] : targets)])];
    work.context = context;
    setPriority(work);
    const asked = by === 'learner', live = lives.get(id);
    if (undecided(live)) {
      live.draining = false;
      // Never two runs of one work: the new content follows when this one ends,
      // unless the learner is just stopping it.
      if (newer || (work.state === 'stopping' ? asked : other)) work.next = next;
    } else if (work.state === 'queued' || work.state === 'waiting') {
      const { code, again, connection } = work.reason ?? {};
      // "Try again" does not wait for a pause, except for a limit the provider set.
      if (asked && (code === 'storage' || code === 'later' || code === 'connection' && again !== 'later')) { if (code === 'connection') seats?.open(connection); if (work.state === 'waiting') queue(work); }
      if (newer || other) replaceInput(work, next);
    } else if (work.state === 'done') {
      if (newer || other || gone) begin(work, { ...next, redo: gone && !other });
    // What failed or was stopped does not start again behind the learner's back.
    } else if (asked || newer || work.stopped_by === 'nobody' || other && work.state !== 'stopped') begin(work, { ...next, redo: work.reason?.name === 'WORK_RESULT_NOT_OPENED' });
    changed(work);
    await save(work).catch(cause => { throw fail('WORK_NOT_SAVED', 507, cause.message); });
    if (works.get(id) !== work) throw fail('WORK_TARGET_REMOVED');
    pump();
    return view(work);
  }
  /** A grant whose end is not settled yet. What is asked now still counts. */
  const undecided = live => Boolean(live) && (!live.releasing || ['running', 'stopping'].includes(live.work.state));
  function endNow(work, change) {
    Object.assign(work, { state: 'stopped', reason: null, ...change });
    delete work.next;
    finished(work); changed(work);
  }
  function leaveNow(work, requester) {
    if (!(requester in work.wanted_by)) return;
    delete work.wanted_by[requester];
    changed(work);
    if (FINISHED.has(work.state) || Object.keys(work.wanted_by).length) { setPriority(work); void keep(work); return; }
    const live = lives.get(work.id);
    // What was already sent is paid for: its answer is kept, then the work ends (case 8).
    if (undecided(live)) {
      live.draining = true;
      seats?.drop(work.id, fail('WORK_ENDED'));
      for (const waker of [...live.wakers]) waker();
      void keep(work);
    } else { endNow(work, { stopped_by: 'nobody' }); void keep(work).then(saved => { if (saved) tell(work); }); }
  }
  /** A runner that does not answer a stop loses its number. */
  function endWithin(live) {
    live.grace = setTimeout(() => {
      if (lives.get(live.work.id) !== live || live.releasing) return;
      live.void = true;
      void release(live);
    }, stopGraceMs);
    void live.ended.promise.then(() => clearTimeout(live.grace));
  }
  async function stop(id, { by = 'learner', workspace } = {}) {
    const work = find(id, workspace), live = lives.get(id);
    if (FINISHED.has(work.state) || work.state === 'stopping') return view(work);
    work.stopped_by = by;
    if (!undecided(live)) { endNow(work, { stopped_by: by }); if (await keep(work)) tell(work); wake(); pump(); return view(work); }
    work.state = 'stopping'; work.reason = null; delete work.next;
    changed(work);
    live.controller.abort(fail('WORK_ENDED'));
    for (const waker of [...live.wakers]) waker();
    endWithin(live);
    await keep(work);
    return view(work);
  }
  /** The data is being deleted. When this returns, nobody writes it any more. */
  async function remove(target) {
    removing.add(target);
    try {
      // Noted first: the work does not come back if the app ends meanwhile.
      removed[target] = nextNumber();
      await saveLedger();
      let all = true;
      for (const work of [...works.values()]) if (work.targets.includes(target)) {
        await stop(work.id, { by: 'removed' });
        await lives.get(work.id)?.ended.promise;
        all = await drop(work) && all;
      }
      if (all) { delete removed[target]; await saveLedger(); }
    } finally { removing.delete(target); }
    pump();
  }
  /** False when a file is held open. The next start tries again. */
  async function drop(work) {
    const saver = savers.get(work.id);
    works.delete(work.id); savers.delete(work.id); unsaved.delete(work.id); blocked.delete(work.id);
    await saver?.active?.catch(() => {});
    await letGo(work.id);
    for (const poller of [...pollers]) poller();
    return rm(folder(work.id), { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }).then(() => true, cause => { console.warn('Files of ended work are left behind:', work.id, cause.code); return false; });
  }

  // ---- calls of a runner, always with the number of its grant ---------------
  const api = {
    /** The next thing to do: plan, a step, busy, finish or end. */
    async next(id, own) {
      const live = current(id, own, { ending: true }), { work } = live;
      if (mustEnd(live) || (live.yielded = shouldYield(live))) return { do: 'end' };
      if (!work.planned) return { do: 'plan' };
      const state = new Map(work.steps.map(step => [step.key, step.state]));
      for (const step of work.steps) if (step.state === 'queued' && step.needs?.some(key => state.get(key) === 'failed')) {
        Object.assign(step, { state: 'failed', failure: { name: 'WORK_STEP_NEEDS_OTHER', again: 'never', message: 'A step it builds on failed.' } });
        state.set(step.key, 'failed');
      }
      const step = work.steps.find(one => one.state === 'queued' && (one.needs ?? []).every(key => state.get(key) === 'done'));
      if (step) {
        step.state = 'running'; step.starts = (step.starts ?? 0) + 1;
        changed(work);
        await stored(live, save(work)).catch(cause => { putBack(step, false); throw cause; });
        return { do: 'step', priority: priorityOf(work), step: { key: step.key, title: step.title, ...(step.data === undefined ? {} : { data: structuredClone(step.data) }) } };
      }
      if (work.steps.some(one => one.state === 'running')) return { do: 'busy' };
      const unclear = work.steps.find(one => one.state === 'unclear');
      if (unclear) { live.wait = { code: 'unclear', step: unclear.key, title: unclear.title }; return { do: 'end' }; }
      // Finished steps can lead to new ones, as an outline leads to chapters.
      if (!live.replanned) { live.replanned = true; return { do: 'plan' }; }
      return { do: 'finish' };
    },
    /** The steps known so far, the finished ones too. Keys come from the content. */
    async plan(id, own, steps) {
      const live = current(id, own), { work } = live;
      if (!Array.isArray(steps) || new Set(steps.map(step => text(step?.key, 'WORK_STEP_KEY_REQUIRED', 500))).size !== steps.length) throw fail('WORK_PLAN_INVALID', 422);
      const known = new Map(work.steps.map(step => [step.key, step]));
      if (steps.some(step => (step.needs ?? []).some(key => !steps.some(one => one.key === key)))) throw fail('WORK_PLAN_INVALID', 422);
      if (work.redo) { await stored(live, Promise.all(steps.filter(step => !step.effect).map(step => rm(stepFile(id, step.key), { force: true })))); delete work.redo; }
      const planned = await Promise.all(steps.map(async ({ key, title = '', needs, effect, data }) => {
        const old = known.get(key), plain = { key, title: String(title).slice(0, 300), ...(needs?.length ? { needs } : {}), ...(effect ? { effect: true } : {}), ...(data === undefined ? {} : { data }) };
        if (old?.state === 'done' || await stat(stepFile(id, key)).then(() => true, () => false)) return { ...plain, state: 'done' };
        return { ...plain, state: old?.state ?? 'queued', starts: old?.starts ?? 0, tries: old?.tries ?? 0, ...(old?.failure ? { failure: old.failure } : {}) };
      }));
      current(id, own);
      if (planned.some(step => step.state !== 'done' && !known.has(step.key))) live.replanned = false;
      work.steps = planned; work.planned = true;
      changed(work);
      await stored(live, save(work));
    },
    async done(id, own, key, result = null) {
      const live = current(id, own, { ending: true }), step = stepOf(live.work, key);
      await stored(live, writeStateFile(stepFile(id, key), JSON.stringify({ key, result })));
      if (lives.get(id) !== live) throw fail('WORK_NUMBER_OLD');
      Object.assign(step, { state: 'done', starts: 0, tries: 0 }); delete step.failure;
      live.progress = null; live.made++;
      changed(live.work);
      await stored(live, save(live.work));
    },
    /** A step, or without `step` the planning, could not go on. The ledger
     * decides whether it waits, is tried again or has failed. */
    async failed(id, own, { step: key, failure: cause }) {
      const live = current(id, own, { ending: true }), { work } = live, failure = failureOf(cause);
      const step = key === undefined ? null : stepOf(work, key);
      const back = uncertain => { if (step) putBack(step, uncertain); };
      if (cause?.code === 'WORK_WAITS') back(false);
      else if (['WORK_NOT_SAVED', 'WORK_ENDED'].includes(cause?.code) || mustEnd(live) && live.wait === null) back(true);
      else if (failure.again !== 'never' || failure.scope === 'connection') {
        const at = step ?? (work.planning ??= { tries: 0 }), answered = failure.connection && seats ? seats.answered(failure.connection, failure.model) : undefined;
        // While others get answers and this request does not, the fault is its own.
        if (answered === undefined || at.answered !== undefined && answered > at.answered) at.tries = (at.tries ?? 0) + 1;
        at.answered = answered;
        if (at.tries >= (answered === undefined ? LOOSE_FAILURES : OWN_FAILURES)) giveUp(live, step, { ...failure, again: 'never' });
        else {
          back(false);
          const { name, message, connection, model } = failure;
          const still = connection && seats?.blocked(connection, model);
          live.wait ??= still ? { code: 'connection', name: still.name, again: still.again, message: still.message, connection, ...(model ? { model } : {}), from: clock(), ...(still.retry_after_ms === undefined ? {} : { until: clock() + still.retry_after_ms }) }
            : pause('later', failure.retry_after_ms ?? Math.min(300_000, 5_000 * 2 ** Math.min(10, at.tries ?? 0)), { name, message });
        }
      } else giveUp(live, step, failure);
      changed(work);
      await stored(live, save(work));
    },
    /** All work of the runner has settled; the grant goes back. */
    async end(id, own) { await release(current(id, own, { ending: true })); },
    /** Every step has an end. "done" needs all of them and a result that was opened. */
    async finish(id, own, { opened = false, result = null } = {}) {
      const live = current(id, own, { ending: true }), { work } = live;
      if (mustEnd(live)) return release(live);
      if (!work.planned && !opened || work.steps.some(step => !['done', 'failed'].includes(step.state))) throw fail('WORK_STEPS_MISSING');
      const missing = work.steps.filter(step => step.state === 'failed'), first = missing[0]?.failure;
      if (!missing.length && !opened && !work.redone && live.made < work.steps.length) {
        // Steps from an earlier run are there and what they made is not.
        work.redone = true; makeAgain(work);
        return release(live);
      }
      let change;
      if (!missing.length) change = opened ? { state: 'done', reason: null, result }
        : { state: 'failed', reason: { code: 'failure', name: 'WORK_RESULT_NOT_OPENED', message: 'The finished result cannot be opened.' } };
      else change = opened && missing.length < work.steps.length ? { state: 'partial', reason: { code: 'failure', ...first }, result } : { state: 'failed', reason: { code: 'failure', ...first } };
      delete work.planning;
      await release(live, change);
    },
    /** A sign of life. Returns as soon as the runner must end its work. With `stop` it
     * breaks off what it is at; without, a request that is paid for may come to its end. */
    async renew(id, own, { wait_ms = 0 } = {}) {
      const live = current(id, own, { ending: true });
      if (!mustEnd(live) && wait_ms > 0) await new Promise(resolve => {
        const stopWaiting = () => { clearTimeout(timer); live.wakers.delete(stopWaiting); resolve(); };
        const timer = setTimeout(stopWaiting, Math.min(wait_ms, leaseMs / 2));
        live.wakers.add(stopWaiting);
      });
      const over = lives.get(id) !== live;
      return { end: over || mustEnd(live), stop: over || live.void || live.work.state === 'stopping' };
    },
    progress(id, own, { done, total, text: words } = {}) {
      const live = current(id, own, { ending: true });
      live.progress = { done, total, ...(words ? { text: String(words).slice(0, 300) } : {}) };
      changed(live.work);
    },
    /** Write data of the learner. Refused after a stop or with an old number;
     * the next writer waits for a write that has begun. */
    async write(id, own, fn) {
      const live = current(id, own, { ending: true });
      if (live.work.state === 'stopping') throw fail('WORK_ENDED');
      return during(live, Promise.resolve().then(() => fn(own)));
    },
    /** For stores of the Host that get the number together with the data. */
    mayWrite(target, own) {
      return [...lives.values()].some(live => live.number === own && live.work.targets.includes(target) && !live.void && live.work.state !== 'stopping');
    },
    /** Ask a model. The answer is on disk before anyone sees it, and the same
     * step never pays for it again, even when nobody waits any more. */
    async ask(id, own, { step: key, name = '', request: body, connection, model, allow_cut = false, onDelta }) {
      const live = current(id, own, { ending: true }), { work } = live, step = stepOf(work, key);
      const answerKey = digest([key, name, body]), file = answerFile(id, answerKey);
      const whole = answer => {
        if (answer.complete || allow_cut) return answer;
        throw Object.assign(fail('WORK_ANSWER_CUT'), { answer });
      };
      const saved = held.get(file)?.value ?? await readStateFile(file);
      if (saved) return whole(saved.answer);
      current(id, own);
      if (live.inflight.has(answerKey)) return whole(await live.inflight.get(answerKey));
      const asking = (async () => {
        const call = work.calls[answerKey] ??= { step: key, name, asked: 0 };
        for (;;) {
          Object.assign(call, { state: 'asked', asked: call.asked + 1, at: clock() });
          await stored(live, save(work));
          // The stop can have come while this was saved (case 28).
          current(id, own);
          try {
            const answer = await send(body, { signal: live.controller.signal, priority: priorityOf(work), connection, model, what: id,
              onDelta: delta => { live.left = live.runner ? leaseMs : hostLeaseMs; onDelta?.(delta); } });
            Object.assign(call, { state: answer.complete ? 'answered' : 'cut', usage: answer.usage });
            // Cut at the length limit it helps only a runner that writes on from
            // there. Cut by a stop it is no answer.
            if (answer.complete || allow_cut && answer.finish === 'length') await keepAnswer(live, file, answer);
            if (step.state === 'running') step.starts = 1;
            void keep(work);
            return answer;
          } catch (cause) {
            // The learner needed the local model. Wait for a seat again.
            if (cause?.name === SEAT_NEEDED && !live.controller.signal.aborted) { current(id, own); continue; }
            call.state = 'failed'; void keep(work);
            if (live.controller.signal.aborted) throw fail('WORK_ENDED');
            const failure = failureOf(cause);
            throw toldFailure(cause) ? Object.assign(new Error(failure.message), failure, { connection, model }) : cause;
          }
        }
      })();
      live.inflight.set(answerKey, asking);
      const clear = () => { live.inflight.delete(answerKey); changed(work); };
      asking.then(clear, clear);
      return whole(await asking);
    },
    /** Another work has to be finished first. Its result, or this one waits without holding anything. */
    async need(id, own, spec) {
      const live = current(id, own), { work } = live, childId = workId(work.workspace, spec.key);
      for (let on = childId, seen = new Set(); on && !seen.has(on); on = works.get(on)?.reason?.on) {
        if (on === id) throw fail('WORK_CYCLE', 422);
        seen.add(on);
      }
      const child = await request({ ...spec, workspace: work.workspace, wanted_by: 'work:' + id, priority: priorityOf(work) });
      if (lives.get(id) !== live || live.releasing) { leaveNow(works.get(childId), 'work:' + id); throw fail('WORK_NUMBER_OLD'); }
      if (FINISHED.has(child.state)) return child;
      live.wait ??= { code: 'other_work', on: childId };
      throw fail('WORK_WAITS');
    },
    /** The learner's answer, or the work waits for it. That is not a failure (case 19). */
    question(id, own, name, question) {
      const live = current(id, own), { questions } = live.work;
      // An answer belongs to the question it was given to.
      if (canonical(questions[name]?.question) !== canonical(question)) questions[name] = { question };
      const asked = questions[name];
      if ('answer' in asked) return structuredClone(asked.answer);
      live.wait ??= { code: 'question', name, question };
      throw fail('WORK_WAITS');
    },
    /** Refuses a runner whose number is old. */
    holds(id, own) { current(id, own, { ending: true }); },
    async result(id, key) { return (await readStateFile(stepFile(id, key)))?.result ?? null; },
  };
  /** A result that cannot be written is not lost work: it waits for the disk. */
  async function stored(live, promise) {
    try { await during(live, promise); }
    catch (cause) {
      live.wait ??= pause('storage', STORAGE_PAUSE_MS, { message: String(cause.message).slice(0, 300) });
      throw fail('WORK_NOT_SAVED', 507, cause.message);
    }
  }
  async function keepAnswer(live, file, answer) {
    // Paid and in memory until the disk takes it; the clock tries again.
    held.set(file, { value: { answer } });
    await during(live, writeHeld(file)).catch(() => {});
  }
  /** One write at a time. A second one could end after the work has gone on, and bring an old file back. */
  function writeHeld(file) {
    const one = held.get(file);
    return one.writing ??= writeStateFile(file, JSON.stringify(one.value))
      .then(() => { if (held.get(file) === one) held.delete(file); }, () => {}).finally(() => { one.writing = undefined; });
  }
  /** Nobody asks for these answers of a work any more. When this returns, nothing writes them. */
  async function letGo(id, wanted = new Set()) {
    const old = [...held].filter(([file]) => dirname(file) === folder(id) && !wanted.has(basename(file)));
    for (const [file] of old) held.delete(file);
    await Promise.all(old.map(([, one]) => one.writing));
  }
  function giveUp(live, step, failure) {
    if (step) Object.assign(step, { state: 'failed', failure });
    else Object.assign(live.work, { steps: [...live.work.steps.filter(one => one.key !== '(plan)'), { key: '(plan)', title: '', state: 'failed', failure }], planned: true });
    // Without the model every other step would fail the same way (case 27).
    if (failure.scope === 'model' || !step) for (const other of live.work.steps) if (other.state === 'queued') Object.assign(other, { state: 'failed', failure });
  }

  // ---- start -------------------------------------------------------------
  await mkdir(directory, { recursive: true });
  const ledger = await readStateFile(join(directory, 'ledger.json'));
  number = Number.isSafeInteger(ledger?.number) ? ledger.number : 0;
  removed = ledger?.removed && typeof ledger.removed === 'object' ? ledger.removed : {};
  for (const id of (await readdir(directory)).filter(name => WORK_ID.test(name))) {
    let work;
    // One work that cannot be read must not keep the Host from starting.
    try {
      work = await readStateFile(join(folder(id), 'work.json'));
      // Only its paid answers are left. They help if the same work is asked for again.
      if (!work && clock() - (await stat(folder(id))).mtimeMs > keepMs) await rm(folder(id), { recursive: true, force: true });
    } catch (cause) { console.warn('Background work could not be read:', id, cause.code); }
    if (!work) continue;
    if (work.version !== 1 || work.id !== id || !STATES.has(work.state) || !Array.isArray(work.steps) || !Array.isArray(work.targets)) { console.warn('Background work of an unknown shape is left alone:', id); continue; }
    number = Math.max(number, work.since, work.grant?.number ?? 0);
    works.set(id, work);
  }
  const stillRemoved = {};
  for (const work of [...works.values()]) {
    // Deleted data does not come back because the app ended in between (case 21).
    const gone = work.targets.filter(target => work.since <= (removed[target] ?? 0));
    if (gone.length || FINISHED.has(work.state) && work.occurrence === undefined && clock() - work.finished_at > keepMs) {
      if (!await drop(work)) for (const target of gone) stillRemoved[target] = removed[target];
      continue;
    }
    if (FINISHED.has(work.state)) continue;
    if (work.grant?.runner && ['running', 'stopping'].includes(work.state)) {
      // Only the Host ended. The runner in the other process goes on with its number.
      const live = open(work, work.grant.number, work.grant.runner);
      if (work.state === 'stopping') endWithin(live);
      continue;
    }
    unfinishedSteps(work);
    work.grant = null;
    if (work.state === 'stopping') { work.state = 'stopped'; finished(work); }
    else if (work.state === 'running') Object.assign(work, { state: 'queued', reason: null });
    else if (work.state === 'waiting' && work.reason?.code === 'connection' && seats && !isOver(work.reason, clock())) seats.restore(work.reason.connection, work.reason.model, work.reason, work.reason.until);
    void keep(work);
  }
  removed = stillRemoved;
  await saveLedger();

  return Object.assign(api, {
    request, stop, remove,
    /** Who does this kind of work inside the Host. */
    define(kind, start) { kinds.set(kind, start); pump(); },
    get: (id, options = {}) => view(find(id, options.workspace)),
    list({ workspace, wanted_by } = {}) {
      return [...works.values()].filter(work => (workspace === undefined || work.workspace === workspace) && (wanted_by === undefined || wanted_by in work.wanted_by))
        .sort((a, b) => a.since - b.since).map(work => view(work, { steps: false }));
    },
    /** What is ready so far, only whole steps (case 9). */
    async completed(id, { workspace } = {}) {
      return Promise.all(find(id, workspace).steps.filter(step => step.state === 'done').map(async ({ key, title }) => ({ key, title, result: await api.result(id, key) })));
    },
    /** Wait until something changed after `after`, for a screen that shows the list. */
    async changes({ after = 0, wait_ms = 0, signal } = {}) {
      if (revision <= after && wait_ms > 0 && !closed) await new Promise(resolve => {
        // One look for what changes together, not one for each page of a scan.
        const soon = () => { pollers.delete(soon); setTimeout(end, closed ? 0 : gatherMs); };
        const end = () => { clearTimeout(timer); pollers.delete(soon); signal?.removeEventListener('abort', end); resolve(); };
        const timer = setTimeout(end, wait_ms);
        pollers.add(soon); signal?.addEventListener('abort', end, { once: true });
      });
      return revision;
    },
    /** One requester does not wait any more. Others still get their result (case 10). */
    async leave(id, { wanted_by, workspace } = {}) { const work = find(id, workspace); leaveNow(work, wanted_by); pump(); return view(work); },
    /** The draft, goal or conversation that asked is deleted. */
    async forget(wanted_by, { workspace } = {}) {
      for (const work of [...works.values()]) if (workspace === undefined || work.workspace === workspace) leaveNow(work, wanted_by);
      await Promise.all([...savers.values()].map(saver => saver.next ?? saver.active)).catch(() => {});
      pump();
    },
    /** The learner's answer to a question of the work, or to an unclear step (`done` or `again`). */
    async answer(id, { name, answer, workspace }) {
      const work = find(id, workspace);
      if (work.state !== 'waiting' || !['question', 'unclear'].includes(work.reason.code)) throw fail('WORK_ASKS_NOTHING');
      if (work.reason.code === 'unclear') {
        if (name !== work.reason.step || !['done', 'again'].includes(answer)) throw fail('WORK_ANSWER_INVALID', 422);
        const step = stepOf(work, name);
        if (answer === 'done') await writeStateFile(stepFile(id, name), JSON.stringify({ key: name, result: null }));
        Object.assign(step, { state: answer === 'done' ? 'done' : 'queued', starts: 0 });
      } else {
        if (name !== work.reason.name || answer === undefined) throw fail('WORK_ANSWER_INVALID', 422);
        work.questions[name].answer = answer;
      }
      Object.assign(work, { state: 'queued', reason: null, queued_at: clock() });
      changed(work);
      await save(work);
      pump();
      return view(work);
    },
    /** Resolves when no grant is out for this work. */
    settled: async id => { await lives.get(id)?.ended.promise; },
    /** Called once for each end, after it was saved; ends nobody took are told again after a start. */
    onFinished(listener) {
      listeners.add(listener);
      for (const work of works.values()) if (FINISHED.has(work.state) && work.told === false && !lives.has(work.id)) tell(work);
      return () => listeners.delete(listener);
    },
    /** A runner of another process asks for work. A new `boot` of the same
     * runner says that its last process is gone, together with its grants. */
    async claim({ runner: name, boot, kinds: wanted, wait_ms = 0, signal }) {
      text(name, 'WORK_RUNNER_REQUIRED', 100); text(boot, 'WORK_RUNNER_REQUIRED', 100);
      if (!Array.isArray(wanted) || !wanted.length) throw fail('WORK_KIND_REQUIRED', 422);
      if (closed) throw fail('WORK_CLOSING', 503);
      await Promise.all([...lives.values()].filter(live => live.runner?.name === name && live.runner.boot !== boot).map(lost));
      return new Promise(resolve => {
        const taken = () => { const at = claimers.indexOf(claimer); if (at >= 0) claimers.splice(at, 1); clearTimeout(timer); signal?.removeEventListener('abort', away); };
        const away = () => { taken(); resolve(null); };
        const claimer = { name, boot, kinds: wanted, taken, resolve };
        const timer = setTimeout(away, wait_ms);
        signal?.addEventListener('abort', away, { once: true });
        claimers.push(claimer);
        pump();
      });
    },
    /** The app closes: nothing new starts, and what runs can go on later. */
    async close() {
      if (closed) return;
      closed = true;
      clearInterval(ticker); offSeats?.();
      for (const claimer of [...claimers]) { claimer.taken(); claimer.resolve(null); }
      for (const poller of [...pollers]) poller();
      const own = [...lives.values()].filter(live => !live.runner);
      for (const live of lives.values()) { if (!live.runner) live.controller.abort(fail('WORK_ENDED')); for (const waker of [...live.wakers]) waker(); }
      let timer;
      await Promise.race([Promise.all(own.map(live => live.ended.promise)), new Promise(resolve => { timer = setTimeout(resolve, closeMs); })]);
      clearTimeout(timer);
      for (const live of [...lives.values()]) {
        // It did not answer in time, or works in another process, which ends as
        // well. The end was orderly, so it is no crash.
        clearTimeout(live.grace); live.void = true;
        for (const step of live.work.steps) if (step.state === 'running') putBack(step, true);
        Object.assign(live.work, live.work.state === 'stopping' ? { state: 'stopped', grant: null } : { state: 'queued', grant: null });
        void keep(live.work);
      }
      await Promise.allSettled([...savers.values()].map(saver => saver.next ?? saver.active));
      await saveLedger().catch(() => {});
    },
  });
}
