/** Every request to a model provider takes a seat first (ADR 0104).
 *
 * The chat, the features of the backend and the work behind the screens use the
 * same connections. What the learner does now never waits for work behind the
 * screens. That keeps a place free for it, and does not ask while a provider
 * refuses, so that it cannot use up the limit that the next question needs.
 *
 * A request that does not say what it is for counts as "now": a feature that
 * forgets to name itself behaves as before and is never held back.
 */
import { createHash } from 'node:crypto';
import { createSeats, PRIORITIES, SEAT_NEEDED } from './background_seats.mjs';
import { failureDetails, isFull, libraryFailure, ModelFailure } from './model_failures.mjs';

export const WORK_HEADER = 'x-deepsteam-work';
/** Tells whoever asked which connection it was, so that its work can wait for this one. */
const ASKED_HEADER = 'x-deepsteam-asked';
export const tellAsked = (res, connection, model) => res.setHeader(ASKED_HEADER, encodeURIComponent(JSON.stringify({ connection, model })));
/** Programs that answer one request after another. Another port can be a relay to a
 * service in the cloud, where cutting a request off would only cost money. */
const ONE_AT_A_TIME = new Set(['11434', '1234']);

/** The name of a connection: the place and the account behind it, never the key itself. */
export function connectionName(url, credential = '') {
  const { origin } = new URL(url);
  return isLocal(origin) || !credential ? origin : `${origin}#${createHash('sha256').update(credential.replace(/^Bearer /i, '')).digest('hex').slice(0, 16)}`;
}
function isLocal(name) {
  const { hostname, port } = new URL(name);
  return ONE_AT_A_TIME.has(port) && /^(?:localhost|\[::1\]|127\.|10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)/.test(hostname);
}
export const modelSeats = options => createSeats({ describe: name => ({ local: isLocal(name) }), ...options });

/** What a request is for: `{ priority, what }` from a header or an envelope, "now" when it does not say. */
export function workOf(value) {
  let work = value;
  if (typeof value === 'string') try { work = JSON.parse(value); } catch { work = null; }
  return PRIORITIES.includes(work?.priority) && typeof work.what === 'string' && work.what ? { priority: work.priority, what: work.what.slice(0, 200) } : { priority: 'now' };
}

/** A seat, with a release that takes any outcome: `'answered'`, an error, or nothing after a stop. */
export async function takeSeat(seats, name, { model, signal, ...work }) {
  // An empty account or a wrong key is not a matter of time. The learner may just
  // have put it right, and asking costs nothing, so one request finds out.
  if (work.priority !== 'now' && seats.blocked(name, model)?.again === 'never') work.priority = 'now';
  const seat = await seats.acquire(name, { ...work, model, signal });
  return { signal: seat.signal, release(outcome) {
    const cut = signal?.aborted || seat.signal.aborted;
    return seat.release(outcome instanceof Error ? cut ? undefined : new ModelFailure({ ...failureDetails(outcome), full: isFull(outcome) }, outcome) : outcome);
  } };
}

/** The stream of the Host's own DeepSeek library in a seat. `begin` starts the request. */
export async function* seatedStream(seats, name, { model, signal, ...work }, begin) {
  let seat, outcome;
  try { seat = await takeSeat(seats, name, { ...work, model, signal }); }
  catch (error) {
    if (signal?.aborted) throw signal.reason;
    // Refused without asking: the reason that the connection gave to others.
    yield { type: 'finish', reason: { kind: 'error', failure: { code: error.again === 'soon' ? 'TRANSPORT' : 'RATE_LIMIT', status: error.status ?? 429, message: error.message,
      ...(error.retry_after_ms ? { retryAfterMs: error.retry_after_ms } : {}) } } };
    return;
  }
  try {
    for await (const chunk of begin()) {
      if (chunk.type === 'finish') {
        const { kind, failure } = chunk.reason;
        outcome = kind === 'error' ? signal?.aborted ? undefined : new ModelFailure(libraryFailure(failure), failure) : kind === 'aborted' ? undefined : 'answered';
      }
      yield chunk;
    }
  } catch (error) { outcome = error; throw error; }
  finally { seat.release(outcome); }
}

export { SEAT_NEEDED };
