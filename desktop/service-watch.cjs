'use strict';

// Starts a local service again when its process ends while the window is open
// (ADR 0025). The window owns this check: it outlives every service, it knows
// when the learner is quitting, and its `ensure-owned` action starts only what
// is missing and records it for the later stop.
const CHECK_MS = 3000;
// One refused connection can be a service that is just being replaced.
const REFUSALS = 2;
// Windows repeats a refused loopback connection for about two seconds before
// it reports it, so a shorter limit would call a dead service unknown.
const PROBE_MS = 5000;
const PAUSES_MS = [5000, 15000, 30000, 60000, 300000];
// A service that ends again this soon after a restart counts as a failed one.
const STEADY_MS = 300000;

/** 'up', 'down' (nothing listens), or 'unknown' (busy, asleep, no answer). */
function probe(tcp, port, limit = PROBE_MS) {
  return new Promise((resolve) => {
    const socket = tcp.connect({ host: '127.0.0.1', port });
    const done = (state) => { socket.destroy(); resolve(state); };
    socket.setTimeout(limit);
    socket.once('connect', () => done('up'));
    socket.once('error', (error) => done(error?.code === 'ECONNREFUSED' ? 'down' : 'unknown'));
    socket.once('timeout', () => done('unknown'));
  });
}

/**
 * `check(port)` resolves to a state of `probe`, `restart()` starts what is
 * missing and rejects when it could not, `report(event, services)` records it.
 * Pauses are counted in elapsed time: Windows may put the clock right meanwhile.
 */
function createServiceWatch({ ports, check, restart, report = () => {}, now = () => performance.now(), checkMs = CHECK_MS }) {
  let timer = null;
  let running = null;
  let refused = {};
  let failures = 0;
  let notBefore = 0;
  let restartedAt = null; // of the last restart that worked
  let failed = false;

  async function tick() {
    const states = await Promise.all(Object.entries(ports).map(async ([name, port]) => [name, await check(port)]));
    for (const [name, state] of states) {
      if (state === 'down') refused[name] = (refused[name] || 0) + 1;
      else if (state === 'up') refused[name] = 0;
    }
    const lost = Object.keys(ports).filter((name) => refused[name] >= REFUSALS);
    if (!lost.length || now() < notBefore) return;
    const ranWell = !failed && (restartedAt === null || now() - restartedAt >= STEADY_MS);
    failures = ranWell ? 0 : failures + 1;
    report('service_lost', lost);
    try {
      await restart();
      failed = false;
      restartedAt = now();
      report('service_restarted', lost);
    } catch (error) {
      failed = true;
      report('service_restart_failed', lost, error);
    }
    refused = {};
    notBefore = now() + PAUSES_MS[Math.min(failures, PAUSES_MS.length - 1)];
  }

  function run() {
    // A slow restart must not start a second one beside it.
    running ??= tick().catch(() => {}).finally(() => { running = null; });
    return running;
  }

  return {
    start() {
      if (timer !== null) return;
      refused = {};
      timer = setInterval(() => { void run(); }, checkMs);
      timer.unref(); // the open window keeps the app alive, not this check
    },
    /** Resolves when no restart is under way, so a quit can stop what it began. */
    stop() {
      if (timer !== null) clearInterval(timer);
      timer = null;
      return running || Promise.resolve();
    },
    run,
  };
}

module.exports = { createServiceWatch, probe, PAUSES_MS, PROBE_MS, REFUSALS, STEADY_MS };
