/** Carry a finished model request of the backend to its provider (ADR 0100).
 *
 * DeepTutor's features (books, quizzes, translation, Claude, sign-in accounts)
 * build their requests with the provider classes that know each model's rules.
 * The way out is the Host's: one proxy, one set of certificates, and one place
 * that knows which calls are open. Nothing here changes the request or the
 * answer, and only what Ollama would cut without a word is read and refused
 * (ollama_window.mjs). The caller repeats what may be repeated.
 *
 * An answer carries `x-deepsteam-relay`. Without it the caller knows that the
 * provider was never asked. The envelope holds keys and stays in memory.
 */
import { pipeline } from 'node:stream/promises';
import { request } from 'undici';
import { followProxy, wayOut } from './model_network.mjs';
import { isCertificateCode, ProviderError } from './model_failures.mjs';
import { connectionName, SEAT_NEEDED, takeSeat, tellAsked, workOf } from './model_seats.mjs';
import { mayBeCut, refuseWhatIsCut, showsOllama } from './ollama_window.mjs';

export const RELAY_HEADER = 'x-deepsteam-relay', ENVELOPE_HEADER = 'x-deepsteam-envelope';
const HOP = new Set(['connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'proxy-connection', 'te', 'trailer', 'transfer-encoding', 'upgrade', 'host', 'expect']);
const own = headers => Object.fromEntries(Object.entries(headers).filter(([name]) => !HOP.has(name.toLowerCase())));

function envelopeOf(req) {
  try {
    const value = JSON.parse(Buffer.from(req.headers[ENVELOPE_HEADER] ?? '', 'base64').toString('utf8'));
    const { protocol } = new URL(value.url);
    return ['http:', 'https:'].includes(protocol) && /^[A-Z]+$/.test(value.method) && Array.isArray(value.headers) ? value : null;
  } catch { return null; }
}

/** The kind of a failure to reach the provider. The address stays out of the text. */
function unreachable(error) {
  const codes = []; for (let item = error; item && codes.length < 6; item = item.cause) if (item.code) codes.push(String(item.code));
  const code = codes.at(-1) ?? error?.name ?? 'unknown';
  // The proxy is there, but does not reach the provider either.
  if (/HTTP Tunneling/i.test(`${error?.message} ${error?.cause?.message}`)) return { code, kind: 'connect' };
  return { code, kind: codes.some(isCertificateCode) ? 'certificate' : /CONNECT_TIMEOUT|ETIMEDOUT/.test(codes.join(' ')) ? 'timeout'
    : /ECONNREFUSED|ENOTFOUND|EAI_AGAIN|ENETUNREACH|EHOSTUNREACH/.test(codes.join(' ')) ? 'connect' : 'interrupted' };
}

const CREDENTIALS = ['authorization', 'x-api-key', 'api-key', 'x-goog-api-key'];
/** Enough of a refusal to name it. */
const REFUSAL_BYTES = 4000;

async function wholeBody(req) { const parts = []; for await (const part of req) parts.push(part); return Buffer.concat(parts); }

const requestIn = body => { try { return JSON.parse(body.toString('utf8')) ?? {}; } catch { return {}; } };
const modelIn = body => { const { model } = requestIn(body); return typeof model === 'string' ? model : undefined; };

/** Work behind the screens does not ask while the provider refuses others. It gets the
 * answer that it would have got, which its library already understands. */
function notAsked(res, { name, again, status, retry_after_ms: wait }) {
  if (again === 'soon') { res.writeHead(502, { 'Content-Type': 'application/json', [RELAY_HEADER]: 'failed' }); res.end(JSON.stringify({ code: name, kind: 'interrupted' })); return; }
  res.writeHead(status === 503 ? 503 : 429, { 'Content-Type': 'application/json', [RELAY_HEADER]: 'answered', ...(wait ? { 'Retry-After': String(Math.ceil(wait / 1000)) } : {}) });
  // In the words of a provider: our own name for it says "quota", which reads as an empty account.
  res.end(JSON.stringify({ error: status === 503 ? { code: 'overloaded', message: 'The server is overloaded.' } : { code: 'rate_limit_exceeded', message: 'Rate limit reached.' } }));
}

/** In the words of a provider, for the caller's library. */
function refused(res, { status, text }) {
  res.writeHead(status, { 'Content-Type': 'application/json', [RELAY_HEADER]: 'answered' });
  res.end(JSON.stringify({ error: { code: 'context_length_exceeded', type: 'invalid_request_error', message: text } }));
}

export async function relayModelRequest(req, res, signal, seats) {
  const envelope = envelopeOf(req);
  if (!envelope) { res.writeHead(422, { 'Content-Type': 'application/json' }); res.end('{"error":{"code":"INVALID_REQUEST"}}'); return; }
  followProxy(envelope.network?.computer);
  const headers = {};
  for (const [name, value] of envelope.headers) {
    const key = name.toLowerCase();
    if (!HOP.has(key)) headers[key] = key in headers ? [headers[key], value].flat() : value;
  }
  const work = workOf(envelope.work), name = connectionName(envelope.url, [headers[CREDENTIALS.find(key => headers[key])]].flat()[0]);
  const hasBody = !['GET', 'HEAD'].includes(envelope.method);
  let answer, seat;
  try {
    // Only what may be sent a second time, or has to be measured, is held in memory.
    const later = work.priority !== 'now', measured = hasBody && mayBeCut(envelope.url), body = !hasBody ? null : later || measured ? await wholeBody(req) : req;
    const model = later && hasBody ? modelIn(body) : undefined;
    if (later) tellAsked(res, name, model);
    do {
      try { seat = await takeSeat(seats, name, { ...work, model, signal }); }
      catch (failure) { if (signal.aborted) throw failure; notAsked(res, failure); return; }
      // The learner's own request may cut this one off, but not once it is being answered.
      const cut = new AbortController(), giveWay = () => cut.abort(seat.signal.reason);
      seat.signal.addEventListener('abort', giveWay, { once: true });
      // The caller keeps the time: a model may think longer than any limit here.
      try {
        if (measured) await refuseWhatIsCut(envelope.url, requestIn(body), { network: envelope.network, signal: AbortSignal.any([signal, cut.signal]),
          headers: headers.authorization ? { Authorization: headers.authorization } : {} });
        answer = await request(envelope.url, { method: envelope.method, headers, body, signal: AbortSignal.any([signal, cut.signal]),
          dispatcher: wayOut(envelope.network ?? {}), headersTimeout: 0, bodyTimeout: 0 });
      } catch (error) {
        if (error instanceof ProviderError) { seat.release(error); refused(res, error); return; }
        seat.release(new ProviderError(error.message, { network: true, cause: error }));
        if (cut.signal.reason?.name !== SEAT_NEEDED || signal.aborted) throw error;
      } finally { seat.signal.removeEventListener('abort', giveWay); }
    } while (!answer);
  } catch (error) {
    if (signal.aborted || res.destroyed) { res.destroy(); return; }
    const failure = unreachable(error);
    console.warn(`Model provider not reached kind=${failure.kind} code=${failure.code}`);
    res.writeHead(502, { 'Content-Type': 'application/json', [RELAY_HEADER]: 'failed', Connection: 'close' });
    res.end(JSON.stringify(failure));
    return;
  }
  res.writeHead(answer.statusCode, { ...own(answer.headers), [RELAY_HEADER]: 'answered' });
  res.flushHeaders();
  const refusal = [];
  let size = 0;
  if (answer.statusCode >= 400) answer.body.on('data', part => { if (size < REFUSAL_BYTES) refusal.push(part); size += part.length; });
  else answer.body.once('data', part => showsOllama(envelope.url, /"system_fingerprint"\s*:\s*"([^"]*)"/.exec(part)?.[1]));
  // An answer that breaks off must break off for the caller too, never end quietly.
  let broken = null;
  const cutNow = () => { if (seat.signal.reason.midway) answer.body.destroy(seat.signal.reason); };
  if (seat.signal.aborted) cutNow(); else seat.signal.addEventListener('abort', cutNow, { once: true });
  await pipeline(answer.body, res).catch(error => { broken = error; answer.body.destroy(); res.destroy(); });
  if (answer.statusCode >= 400) seat.release(new ProviderError(Buffer.concat(refusal).toString('utf8'), { status: answer.statusCode, headers: new Headers(answer.headers['retry-after'] ? { 'retry-after': String(answer.headers['retry-after']) } : {}) }));
  else if (!broken) seat.release('answered');
  else seat.release(signal.aborted ? undefined : new ProviderError(broken.message, { network: true, cause: broken }));
}
