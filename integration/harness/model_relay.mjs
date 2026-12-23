/** Carry a finished model request of the backend to its provider (ADR 0100).
 *
 * DeepTutor's features (books, quizzes, translation, Claude, sign-in accounts)
 * build their requests with the provider classes that know each model's rules.
 * The way out is the Host's: one proxy, one set of certificates, and one place
 * that knows which calls are open. Nothing here reads or changes the request or
 * the answer. The caller repeats what may be repeated.
 *
 * An answer carries `x-deepsteam-relay`. Without it the caller knows that the
 * provider was never asked. The envelope holds keys and stays in memory.
 */
import { pipeline } from 'node:stream/promises';
import { request } from 'undici';
import { wayOut } from './model_network.mjs';
import { isCertificateCode } from './model_failures.mjs';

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
  return { code, kind: codes.some(isCertificateCode) ? 'certificate' : /CONNECT_TIMEOUT|ETIMEDOUT/.test(codes.join(' ')) ? 'timeout'
    : /ECONNREFUSED|ENOTFOUND|EAI_AGAIN|ENETUNREACH|EHOSTUNREACH/.test(codes.join(' ')) ? 'connect' : 'interrupted' };
}

export async function relayModelRequest(req, res, signal) {
  const envelope = envelopeOf(req);
  if (!envelope) { res.writeHead(422, { 'Content-Type': 'application/json' }); res.end('{"error":{"code":"INVALID_REQUEST"}}'); return; }
  const headers = {};
  for (const [name, value] of envelope.headers) {
    const key = name.toLowerCase();
    if (!HOP.has(key)) headers[key] = key in headers ? [headers[key], value].flat() : value;
  }
  let answer;
  try {
    const hasBody = !['GET', 'HEAD'].includes(envelope.method);
    // The caller keeps the time: a model may think longer than any limit here.
    answer = await request(envelope.url, { method: envelope.method, headers, body: hasBody ? req : null, signal,
      dispatcher: wayOut(envelope.network ?? {}), headersTimeout: 0, bodyTimeout: 0 });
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
  // An answer that breaks off must break off for the caller too, never end quietly.
  await pipeline(answer.body, res).catch(() => { answer.body.destroy(); res.destroy(); });
}
