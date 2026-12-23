/** Time in which this program could do something (ADR 0036).
 *
 * Windows counts a closed lid in every clock that a program reads. When it was
 * opened again every limit had run out at once: that of an answer on its way,
 * and that of a card which waited for the learner. The clock here stands still
 * while the computer sleeps. It also knows what a sleep does to a connection.
 */

/** A program that is busy stands still for a moment, a closed lid for longer. */
const LOOK_MS = 5_000, STOOD_STILL_MS = 20_000;
/** Hardly a connection outlives a closed lid, and often nobody says so: a proxy on this computer keeps its own side open.
 * One that says nothing for so long after a sleep is dead. After a short sleep a model can still be thinking. After a
 * longer one its answer would be there by now. */
const LONG_SLEEP_MS = 300_000, SILENT_MS = 30_000, SILENT_AFTER_LONG_SLEEP_MS = 5_000;
/** What is read right after a sleep can be older than it: the network went on for a moment when the programs already stood still. */
const OLD_NEWS_MS = 2_000;
/** The network comes back some seconds after the programs. */
const NETWORK_BACK_MS = 60_000;

export function createAwakeClock({ read = () => performance.now(), lookMs = LOOK_MS, stoodStillMs = STOOD_STILL_MS } = {}) {
  let seen = read(), away = 0, woke = -Infinity;
  const listeners = new Set(), connections = new Set();
  /** Milliseconds awake. Whoever asks first after a sleep notices it. */
  function now() {
    const at = read(), passed = at - seen;
    seen = at;
    if (passed > stoodStillMs) { away += passed; woke = at - away; wokeAfter(passed); }
    return at - away;
  }
  function wokeAfter(slept) {
    const news = woke + OLD_NEWS_MS, old = [...connections];
    for (const listener of listeners) listener();
    if (old.length) after(slept > LONG_SLEEP_MS ? SILENT_AFTER_LONG_SLEEP_MS : SILENT_MS, () => {
      for (const one of old) if (one.heard < news && connections.delete(one)) one.cut();
    });
  }
  const ticker = setInterval(now, lookMs);
  ticker.unref?.();
  /** Run something after so many milliseconds awake. Returns what calls it off. */
  function after(ms, run) {
    const until = now() + ms;
    const check = () => {
      const left = until - now();
      if (left > 1) timer = setTimeout(check, left); else run();
    };
    let timer = setTimeout(check, ms);
    return () => clearTimeout(timer);
  }
  return {
    now, after,
    /** Like AbortSignal.timeout. `done` ends the watch when the work ended first. */
    limit(ms) {
      const controller = new AbortController();
      const done = after(ms, () => controller.abort(new DOMException('The operation was aborted due to timeout', 'TimeoutError')));
      return { signal: controller.signal, done };
    },
    /** Watch a connection to another computer. `cut` runs when it turns out to be dead after a sleep. Say each time that something was `heard`, and when it is `done`. */
    connection(cut) {
      const one = { cut, heard: now() };
      connections.add(one);
      return { heard() { one.heard = now(); }, done() { connections.delete(one); } };
    },
    /** Whether the network may still be on its way back. */
    justWoke() { return now() - woke < NETWORK_BACK_MS; },
    /** Tell `listener` each time the computer woke up. Returns what ends that. */
    onWake(listener) { listeners.add(listener); return () => listeners.delete(listener); },
    stop() { clearInterval(ticker); },
  };
}

/** The one clock of this program. */
export const awake = createAwakeClock();
/** What a connection ends with that a sleep has broken. */
export const brokenBySleep = () => Object.assign(new Error('silent since the computer slept'), { code: 'SILENT_AFTER_SLEEP' });
