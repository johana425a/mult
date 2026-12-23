/** One owner for how many requests a model connection gets at once (ADR 0104).
 *
 * A seat is held for one request to the provider, not for a whole turn. What
 * the learner does now never waits here for work behind the screens. Everything
 * else keeps one seat free for it, and stops asking while the provider or the
 * network says no. Only where the provider has shown how many requests it takes
 * at once do two questions of the learner take turns. */

/** Name of the reason a request behind the screens gives its place to the learner. It is not a failure. */
export const SEAT_NEEDED = 'SEAT_NEEDED';
/** Best first: what the learner does now, what an open screen waits for, the rest. */
export const PRIORITIES = ['now', 'next', 'background'];
export const rank = priority => {
  const place = PRIORITIES.indexOf(priority);
  if (place < 0) throw Object.assign(new Error('WORK_PRIORITY_INVALID'), { code: 'WORK_PRIORITY_INVALID', status: 422 });
  return place;
};
/** Whether a pause is over. A clock that was put back must not make it longer. */
export const isOver = ({ from, until }, now) => now >= until || now < from;

const FIRST_PAUSE_MS = { soon: 5_000, later: 10_000 };
const LONGEST_PAUSE_MS = { soon: 60_000, later: 300_000 };
const DEFAULT_LIMIT = 4;
/** After a request was cut off, the provider may count it for a moment longer. */
const STILL_COUNTED_MS = 2_000;
/** Accounts are upgraded, and other programs use the same key: what a refusal has shown is looked at again. */
const LEARNED_MS = 3_600_000;
/** As long as the longest thinking of a model. Then the question is sent all the same, and the provider decides. */
const LONGEST_TURN_MS = 660_000;

export function createSeats({ describe = () => ({}), clock = Date.now, quietMs = 5_000, turnMs = LONGEST_TURN_MS } = {}) {
  const connections = new Map(), listeners = new Set();
  const get = name => {
    if (typeof name !== 'string' || !name) throw Object.assign(new Error('SEAT_CONNECTION_REQUIRED'), { code: 'SEAT_CONNECTION_REQUIRED' });
    if (!connections.has(name)) connections.set(name, { name, holders: new Set(), queue: [], gates: new Map(), quiet: null, timer: null, learned: null, cut: null });
    return connections.get(name);
  };
  /** What is known about a connection (model `''`) or about one of its models:
   * one model can be overloaded while the others answer. */
  const gate = (connection, model = '') => {
    if (!connection.gates.has(model)) connection.gates.set(model, { pause: null, failures: 0, round: 0, answered: 0 });
    return connection.gates.get(model);
  };
  const gates = (connection, model) => model ? [gate(connection), gate(connection, model)] : [gate(connection)];
  const settings = connection => {
    const { limit, local = false } = describe(connection.name) ?? {};
    const planned = Number.isSafeInteger(limit) && limit > 0 ? limit : local ? 1 : DEFAULT_LIMIT;
    const most = connection.learned && !isOver(connection.learned, clock()) ? connection.learned.most : Infinity;
    return { limit: Math.min(planned, most), local, alone: local || most === 1, learned: most < Infinity };
  };
  const changed = connection => { for (const listener of listeners) listener(connection.name); };
  const isQuiet = connection => connection.quiet !== null && !isOver(connection.quiet, clock());
  const usedNow = connection => [...connection.holders].filter(seat => seat.priority === 'now').length;

  /** Places for everything that is not "now". */
  function places(connection) {
    const { limit, alone } = settings(connection), now = usedNow(connection);
    // Where one request is answered after another, the place must not go to a long
    // request between two steps of a chat: the next step would cut it again.
    if (alone && (now || isQuiet(connection))) return 0;
    const free = now ? Math.min(limit - 1, limit - now) : Math.max(1, limit - 1);
    // After a refusal one request tries first, not all that have waited.
    return Math.max(0, gate(connection).failures ? Math.min(1, free) : free);
  }
  /** Why nothing but "now" may be sent, or null. */
  function blocked(name, model) {
    const pauses = gates(get(name), model).map(one => one.pause).filter(pause => pause && !isOver(pause, clock()));
    if (!pauses.length) return null;
    const { failure, until } = pauses.reduce((longest, pause) => pause.until > longest.until ? pause : longest);
    return { ...failure, connection: name, ...(model ? { model } : {}), ...(Number.isFinite(until) ? { retry_after_ms: Math.max(0, until - clock()) } : { retry_after_ms: undefined }) };
  }
  /** Whether another question of the learner has to end first: the provider would only refuse this one. */
  const mustTakeTurns = connection => { const { limit, learned } = settings(connection); return learned && usedNow(connection) >= limit; };
  function drain(connection) {
    while (connection.queue[0]?.priority === 'now' && !mustTakeTurns(connection)) { const entry = connection.queue.shift(); entry.done(take(connection, entry)); }
    const others = [...connection.holders].filter(seat => seat.priority !== 'now').length;
    for (let free = places(connection) - others; free > 0 && connection.queue.length; free--) {
      const entry = connection.queue.shift();
      entry.done(take(connection, entry));
    }
    if (connection.queue.length && isQuiet(connection) && !connection.timer) {
      connection.timer = setTimeout(() => { connection.timer = null; drain(connection); }, connection.quiet.until - clock() + 1);
      connection.timer.unref?.();
    }
  }
  function pauseFor(connection, own, failure, until) {
    own.pause = { failure, from: clock(), until };
    // Waiting requests hold a grant of the ledger. They go back with the reason.
    for (const entry of connection.queue.filter(one => one.priority !== 'now')) {
      const no = blocked(connection.name, entry.model);
      if (!no) continue;
      connection.queue.splice(connection.queue.indexOf(entry), 1);
      entry.refuse(asError(no));
    }
  }
  const underWay = connection => [...connection.holders].filter(seat => !seat.controller.signal.aborted);
  /** Work behind the screens gives `count` places to the learner: first what nobody waits for, then what began last. */
  function giveWay(connection, count) {
    if (count <= 0) return;
    const { local } = settings(connection), behind = underWay(connection).filter(seat => seat.priority !== 'now').reverse();
    behind.sort((a, b) => rank(b.priority) - rank(a.priority));
    // A local model lets the learner wait in line until an answer that has begun
    // is written. A provider refuses the learner that long, so this one is cut too.
    for (const seat of behind.slice(0, count)) {
      connection.cut = { from: clock(), until: clock() + STILL_COUNTED_MS };
      seat.controller.abort(Object.assign(new Error(SEAT_NEEDED), { name: SEAT_NEEDED, again: 'soon', midway: !local }));
    }
  }
  /** The provider takes only so many requests at once: as many as it was answering
   * when it refused this one. Says whether the next request has a place now. */
  function full(connection, seat) {
    if (connection.cut && !isOver(connection.cut, clock())) return true;
    const others = underWay(connection).length, { limit, learned } = settings(connection);
    if (!others) return false; // Other programs use this account as well.
    const most = learned ? Math.min(limit, others) : others;
    connection.learned = { most, from: clock(), until: clock() + LEARNED_MS };
    if (seat.priority === 'now') giveWay(connection, 1);
    return !learned || most < limit;
  }
  /** Whether the request can stand in line at once, because only the number of requests was refused. */
  function refused(connection, seat, failure) {
    const { again, scope } = failure;
    // Then nobody has to wait for a time to pass.
    if (failure.full && full(connection, seat)) return true;
    // A missing model is told to each work that asks for it. It pauses nobody.
    if (scope === 'request' || scope === 'model' && (again === 'never' || !seat.model)) return false;
    const own = gate(connection, scope === 'model' ? seat.model : ''), round = seat.rounds.get(own);
    if (again === 'never') { own.round++; pauseFor(connection, own, failure, Infinity); return false; }
    // Three requests refused together are one refusal, not three. Nor is it one more
    // when the learner asks again during the pause: only who has waited can tell.
    if (round === own.round) { own.round++; if (!own.pause || isOver(own.pause, clock())) own.failures++; }
    const grown = Math.min(LONGEST_PAUSE_MS[again] ?? LONGEST_PAUSE_MS.later, (FIRST_PAUSE_MS[again] ?? FIRST_PAUSE_MS.later) * 2 ** (Math.max(1, own.failures) - 1));
    // Some say "one second" every time, for a limit of a minute. Refused again after that, it takes longer.
    const asked = failure.retry_after_ms;
    const until = clock() + (asked > 0 ? Math.max(asked, Math.min(grown, asked * 4 ** (own.failures - 1))) : grown);
    const current = own.pause && !isOver(own.pause, clock()) ? own.pause.until : 0;
    pauseFor(connection, own, failure, Math.max(until, current));
    return false;
  }
  function proved(connection, seat) {
    for (const own of gates(connection, seat.model)) {
      own.answered++;
      // An answer that was already under way says nothing about a later refusal.
      if (seat.rounds.get(own) !== own.round) continue;
      // A chat that gets through does not mean the limit for the rest is over.
      if (own.pause?.failure.again === 'later' && seat.priority === 'now') continue;
      own.pause = null; own.failures = 0;
    }
  }
  function take(connection, { priority, what, model }) {
    const controller = new AbortController();
    const seat = { priority, what, model, since: clock(), rounds: new Map(gates(connection, model).map(own => [own, own.round])), controller };
    connection.holders.add(seat);
    return {
      signal: controller.signal,
      /** `'answered'`, the failure, or nothing when the request was cut on purpose.
       * Says after a failure whether the request only has to stand in line. */
      release(outcome) {
        if (!connection.holders.delete(seat)) return false;
        let inLine = false;
        if (outcome === 'answered') proved(connection, seat);
        else if (outcome && outcome.name !== SEAT_NEEDED) { const failure = toldFailure(outcome); if (failure) inLine = refused(connection, seat, failure); }
        if (priority === 'now') connection.quiet = settings(connection).alone ? { from: clock(), until: clock() + quietMs } : null;
        drain(connection); changed(connection);
        return inLine;
      },
    };
  }

  return {
    /** Resolves to `{ signal, release }`. `signal` aborts when a request behind
     * the screens must give its place to the learner. Rejects with the failure
     * of the connection while it is paused, unless the learner asks now. That
     * waits only for other questions of the learner, at a limit the provider has shown. */
    acquire(name, { priority = 'now', what, model, signal } = {}) {
      const connection = get(name);
      return new Promise((resolve, reject) => {
        if (signal?.aborted) return reject(signal.reason);
        const asked = rank(priority) === 0;
        if (asked && !mustTakeTurns(connection)) {
          const seat = take(connection, { priority, what, model });
          const { limit, local, learned } = settings(connection);
          if (local) giveWay(connection, Infinity);
          else if (learned) giveWay(connection, underWay(connection).length - limit);
          changed(connection);
          return resolve(seat);
        }
        // Nothing may ask a model unseen (ADR 0041): who asks is on record.
        if (!asked && (typeof what !== 'string' || !what)) return reject(Object.assign(new Error('SEAT_UNNAMED'), { code: 'SEAT_UNNAMED' }));
        const no = !asked && blocked(name, model);
        if (no) return reject(asError(no));
        const out = () => { const at = connection.queue.indexOf(entry); if (at >= 0) connection.queue.splice(at, 1); };
        const leave = () => { out(); clearTimeout(longest); reject(signal.reason); changed(connection); };
        const settle = fn => value => { clearTimeout(longest); signal?.removeEventListener('abort', leave); fn(value); };
        const longest = asked ? setTimeout(() => { out(); entry.done(take(connection, entry)); changed(connection); }, turnMs) : undefined;
        const entry = { priority, what, model, done: settle(resolve), refuse: settle(reject) };
        signal?.addEventListener('abort', leave, { once: true });
        const after = connection.queue.findIndex(other => rank(other.priority) > rank(priority));
        connection.queue.splice(after < 0 ? connection.queue.length : after, 0, entry);
        drain(connection); changed(connection);
      });
    },
    blocked,
    /** How many requests this connection, or one of its models, has answered since the start. */
    answered: (name, model) => gate(get(name), model).answered,
    /** Key, balance or address were changed: ask again. */
    open(name) {
      const connection = get(name);
      for (const own of connection.gates.values()) { own.pause = null; own.failures = 0; own.round++; }
      connection.learned = null;
      drain(connection); changed(connection);
    },
    /** A limit the provider set is still in force after a restart. */
    restore(name, model, failure, until) {
      const connection = get(name), own = gate(connection, model), told = toldFailure(failure);
      if (told && Number.isFinite(until) && until > clock() && until > (own.pause?.until ?? 0)) pauseFor(connection, own, told, until);
    },
    /** Nobody waits for it any more: what was not sent yet is not sent. */
    drop(what, reason) {
      for (const connection of connections.values()) {
        const mine = connection.queue.filter(entry => entry.what === what);
        connection.queue = connection.queue.filter(entry => entry.what !== what);
        for (const entry of mine) entry.refuse(reason);
        if (mine.length) changed(connection);
      }
    },
    /** Someone at a screen now waits for work that was in the background. */
    raise(what, priority) {
      for (const connection of connections.values()) {
        for (const entry of connection.queue) if (entry.what === what) entry.priority = priority;
        connection.queue.sort((a, b) => rank(a.priority) - rank(b.priority));
      }
    },
    /** Every request under way or waiting, for the screen and for tests. */
    list: () => [...connections.values()].flatMap(connection => [
      ...[...connection.holders].map(seat => ({ connection: connection.name, priority: seat.priority, what: seat.what, since: seat.since, waiting: false })),
      ...connection.queue.map(entry => ({ connection: connection.name, priority: entry.priority, what: entry.what, waiting: true }))]),
    onChange(listener) { listeners.add(listener); return () => listeners.delete(listener); },
  };
}

/** What a model call says about its failure (ADR 0101), or null for any other error. A ModelFailure of
 * model_failures.mjs carries it in `details`, where the name is called `code`; so does what goes over HTTP. */
export function toldFailure(cause) {
  const told = typeof cause?.again === 'string' ? cause : cause?.details;
  if (typeof told?.again !== 'string') return null;
  const { again, scope, retry_after_ms, message, status, full } = told;
  return { name: String(told.code ?? told.name), again, scope: scope ?? (again === 'never' ? 'request' : 'connection'),
    ...(retry_after_ms > 0 ? { retry_after_ms } : {}), ...(status ? { status } : {}), ...(full ? { full } : {}), message };
}
const asError = failure => Object.assign(new Error(failure.message || failure.name), failure);
