/** Stand-ins for the tests of the work ledger (ADR 0104): a model provider that
 * counts and can refuse, a clock that can sleep, and work without content. */
import { mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createSeats } from '../../background_seats.mjs';
import { createBackgroundWork } from '../../background_work.mjs';
import { defineWork } from '../../background_runner.mjs';

export const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
export async function until(fn, label = 'condition', ms = 8000) {
  for (const end = Date.now() + ms; Date.now() < end;) { const value = await fn(); if (value) return value; await delay(5); }
  throw new Error('test_timeout: ' + label);
}
export const folder = () => mkdtemp(join(process.env.DEEPSTEAM_HARNESS_TEST_ROOT || tmpdir(), 'background-work-'));
export const failure = (name, again, more = {}) => Object.assign(new Error(name), { name, again, ...more });
export const rateLimit = ms => failure('RATE_LIMIT', 'later', { scope: 'connection', retry_after_ms: ms, status: 429 });
export const network = () => failure('NETWORK', 'soon', { scope: 'connection' });
export const noBalance = () => failure('BALANCE', 'never', { scope: 'connection', status: 402 });

/** The model function of ADR 0100 without a provider. It takes the seat itself,
 * as the real one does. `reply(request, call)` decides what the provider says. */
export function createModel(seats, { ms = 5, reply = () => {} } = {}) {
  const model = { ms, reply, sent: [], answered: [], cut: 0, most: 0, open: 0 };
  model.send = async (request, { signal, priority, connection = 'cloud', model: name, what, onDelta }) => {
    const seat = await seats.acquire(connection, { priority, what, model: name, signal });
    const call = { request, priority, connection, what, at: Date.now() };
    const both = AbortSignal.any([seat.signal, ...(signal ? [signal] : [])]);
    model.sent.push(call); model.open++; model.most = Math.max(model.most, model.open);
    let outcome;
    try {
      const said = await Promise.race([
        (async () => {
          const early = await model.reply(request, call);
          if (early instanceof Error) throw early;
          await delay(early?.ms ?? model.ms);
          onDelta?.('…');
          return { complete: true, text: 'answer to ' + JSON.stringify(request), usage: { tokens: 1 }, finish: 'stop', ...early };
        })(),
        new Promise((resolve, reject) => { if (both.aborted) reject(both.reason); both.addEventListener('abort', () => reject(both.reason), { once: true }); }),
      ]);
      outcome = 'answered'; model.answered.push(call);
      return said;
    } catch (cause) {
      if (both.aborted) model.cut++; else outcome = cause;
      throw cause;
    } finally { model.open--; seat.release(outcome); }
  };
  return model;
}

/** A clock the test can move: a sleep passes on the wall, not in the Host. */
export function movableClock() {
  let ahead = 0;
  const clock = () => Date.now() + ahead;
  clock.move = ms => { ahead += ms; };
  return clock;
}

/** One Host: its seats, its model function and its ledger on a folder. */
export async function host({ directory, describe, model = {}, quietMs = 20, clock, ...options } = {}) {
  directory ??= await folder();
  const seats = createSeats({ describe, quietMs, ...(clock ? { clock } : {}) });
  const provider = createModel(seats, model);
  const ledger = await createBackgroundWork({ directory, seats, send: (...args) => provider.send(...args), tickMs: 20, stopGraceMs: 200, closeMs: 300, ...(clock ? { clock } : {}), ...options });
  return { directory, seats, model: provider, ledger, state: id => ledger.get(id).state,
    reaches: (id, state, ms) => until(() => { const work = ledger.get(id); return (Array.isArray(state) ? state : [state]).includes(work.state) && work; }, `${state}, is ${JSON.stringify([ledger.get(id).state, ledger.get(id).reason])}`, ms) };
}

/** Work without content: `count` steps, one model answer each, one product. */
export function defineBook(ledger, { kind = 'book', count = 3, store = new Map(), step, parallel, each = async () => {} } = {}) {
  defineWork(ledger, kind, {
    parallel,
    steps: ({ input }) => Array.from({ length: input.count ?? count }, (_, n) => ({ key: `${input.book}/${input.text ?? ''}/chapter-${n + 1}`, title: `Chapter ${n + 1}` })),
    run: step ?? (async (one, context) => {
      await each(one, context);
      const { text } = await context.ask('write', { chapter: one.key }, { connection: 'cloud' });
      await context.write(number => { const book = store.get(context.input.book) ?? {}; store.set(context.input.book, { ...book, [one.key]: text, number }); });
      return text;
    }),
    product: ({ input }) => { const book = store.get(input.book); return book && Object.keys(book).length > (input.count ?? count) ? { chapters: Object.keys(book).length - 1 } : null; },
  });
  return store;
}
export const book = (name, more = {}) => ({ workspace: 'home', key: 'book:' + name, kind: 'book', title: name, input: { book: name, ...more.input }, targets: ['book:' + name], wanted_by: 'shelf', ...more, ...(more.input ? { input: { book: name, ...more.input } } : {}) });

/** Reading of a document: one step for each page, the text of a page as its result. */
export function defineReading(ledger, { page = async () => {}, kind = 'read', parallel } = {}) {
  const reads = [];
  defineWork(ledger, kind, {
    parallel,
    steps: ({ input }) => Array.from({ length: input.pages }, (_, n) => ({ key: `${input.hash}/page-${n + 1}` })),
    run: async (one, context) => { reads.push(one.key); await page(one, context); return 'text of ' + one.key; },
    product: ({ input, result }) => result(`${input.hash}/page-${input.pages}`),
  });
  return reads;
}
export const reading = (hash, pages, more = {}) => ({ workspace: 'home', key: 'text:' + hash, kind: 'read', input: { hash, pages }, targets: ['document-text:' + hash], wanted_by: 'library', ...more });
