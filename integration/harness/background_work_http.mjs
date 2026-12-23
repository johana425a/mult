/** Routes of the work ledger (ADR 0104), for screens and for runners outside the Host.
 *
 * A runner in another process claims work, asks `next` what to do and reports
 * with the number of its grant. The long calls (`claim`, `renew`, `ask`,
 * `changes`) return after `wait_ms` at the latest and are simply repeated:
 * the ledger joins a repeated `ask` with the request that is under way. */
import { fail } from './background_work.mjs';

const LONGEST_WAIT_MS = 25_000;
const fields = (body, allowed) => {
  if (!body || typeof body !== 'object' || Array.isArray(body) || Object.keys(body).some(key => !allowed.includes(key))) throw fail('INVALID_FIELDS', 400);
  return body;
};
const name = value => typeof value === 'string' && value && value.length <= 300 ? value : (() => { throw fail('INVALID_FIELDS', 400); })();
const wait = value => {
  const ms = Number(value ?? 0);
  if (!Number.isFinite(ms) || ms < 0) throw fail('INVALID_FIELDS', 400);
  return Math.min(ms, LONGEST_WAIT_MS);
};

/** `{ value }`, or null when the path is not one of these. */
export async function backgroundWorkRequest(ledger, method, path, query, body, signal) {
  if (path !== '/background-work' && !path.startsWith('/background-work/')) return null;
  const value = await answer(ledger, method, path, query, body, signal);
  return { value: value ?? { ok: true } };
}

async function answer(ledger, method, path, query, body, signal) {
  if (path === '/background-work' && method === 'GET') {
    const revision = await ledger.changes({ after: Number(query.get('after') ?? 0), wait_ms: wait(query.get('wait_ms')), signal });
    return { revision, work: ledger.list({ workspace: name(query.get('workspace')), wanted_by: query.get('wanted_by') ?? undefined }) };
  }
  if (path === '/background-work' && method === 'POST') {
    return { work: await ledger.request(fields(body, ['workspace', 'key', 'kind', 'title', 'input', 'context', 'targets', 'priority', 'wanted_by', 'by', 'occurrence', 'gone'])) };
  }
  if (path === '/background-work/claim' && method === 'POST') {
    const { runner, boot, kinds, wait_ms } = fields(body, ['runner', 'boot', 'kinds', 'wait_ms']);
    return { grant: await ledger.claim({ runner, boot, kinds, wait_ms: wait(wait_ms), signal }) };
  }
  if (path === '/background-work/forget' && method === 'POST') {
    const { workspace, wanted_by } = fields(body, ['workspace', 'wanted_by']);
    return ledger.forget(name(wanted_by), { workspace: name(workspace) });
  }
  if (path === '/background-work/remove' && method === 'POST') return ledger.remove(name(fields(body, ['target']).target));
  const match = /^\/background-work\/(work-[a-f0-9]{32})(?:\/([a-z]+))?$/.exec(path);
  if (!match) throw fail('WORK_MISSING', 404);
  const [, id, action] = match;
  if (method === 'GET') {
    const workspace = name(query.get('workspace'));
    if (!action) return { work: ledger.get(id, { workspace }) };
    if (action === 'completed') return { steps: await ledger.completed(id, { workspace }) };
    throw fail('WORK_MISSING', 404);
  }
  if (method !== 'POST') throw fail('WORK_METHOD_INVALID', 405);
  switch (action) {
    // From a screen: the work is named together with its workspace.
    case 'leave': { const { workspace, wanted_by } = fields(body, ['workspace', 'wanted_by']); return { work: await ledger.leave(id, { workspace: name(workspace), wanted_by: name(wanted_by) }) }; }
    case 'stop': return { work: await ledger.stop(id, { workspace: name(fields(body, ['workspace']).workspace) }) };
    case 'answer': { const { workspace, name: asked, answer: given } = fields(body, ['workspace', 'name', 'answer']); return { work: await ledger.answer(id, { workspace: name(workspace), name: asked, answer: given }) }; }
    // From a runner: the number of the grant decides.
    case 'next': return ledger.next(id, fields(body, ['number']).number);
    case 'plan': { const { number, steps } = fields(body, ['number', 'steps']); return ledger.plan(id, number, steps); }
    case 'done': { const { number, step, result } = fields(body, ['number', 'step', 'result']); return ledger.done(id, number, step, result); }
    case 'failed': { const { number, step, failure } = fields(body, ['number', 'step', 'failure']); return ledger.failed(id, number, { step, failure }); }
    case 'progress': { const { number, ...state } = fields(body, ['number', 'done', 'total', 'text']); return ledger.progress(id, number, state); }
    case 'renew': { const { number, wait_ms } = fields(body, ['number', 'wait_ms']); return ledger.renew(id, number, { wait_ms: wait(wait_ms) }); }
    case 'end': return ledger.end(id, fields(body, ['number']).number);
    case 'finish': { const { number, opened, result } = fields(body, ['number', 'opened', 'result']); return ledger.finish(id, number, { opened: opened === true, result }); }
    case 'result': { const { number, step } = fields(body, ['number', 'step']); ledger.holds(id, number); return { result: await ledger.result(id, step) }; }
    case 'need': { const { number, work } = fields(body, ['number', 'work']); return { work: await ledger.need(id, number, fields(work, ['key', 'kind', 'title', 'input', 'targets'])) }; }
    case 'question': { const { number, name: asked, question } = fields(body, ['number', 'name', 'question']); return { answer: ledger.question(id, number, name(asked), question) }; }
    case 'ask': {
      const { number, wait_ms, ...asked } = fields(body, ['number', 'wait_ms', 'step', 'name', 'request', 'connection', 'model', 'allow_cut']);
      return patiently(ledger.ask(id, number, asked), wait(wait_ms ?? LONGEST_WAIT_MS));
    }
    default: throw fail('WORK_MISSING', 404);
  }
}

/** A model can think for longer than an HTTP request may last. */
async function patiently(answering, ms) {
  let timer;
  const later = new Promise(resolve => { timer = setTimeout(() => resolve({ pending: true }), ms); });
  answering.catch(() => {});
  try { return await Promise.race([answering.then(value => ({ answer: value })), later]); }
  finally { clearTimeout(timer); }
}
