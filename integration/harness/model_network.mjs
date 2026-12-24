/** The way out to a model provider: the learner's proxy, certificates and patience (ADR 0100).
 *
 * The proxy belongs to one connection and never becomes the global one: reading
 * a web page refuses to run behind a proxy that it cannot check
 * (public_web_fetch.mjs). Node's own limit of 300 seconds is shorter than the
 * thinking of a model at a high strength, so model_answers.mjs keeps the time.
 */
import { setDefaultResultOrder } from 'node:dns';
import { readFileSync } from 'node:fs';
import { setDefaultAutoSelectFamilyAttemptTimeout } from 'node:net';
import tls from 'node:tls';
import { Agent, ProxyAgent, fetch } from 'undici';
import { ProviderError, WRONG_ADDRESS } from './model_failures.mjs';

const CONNECT_MS = 15_000;
/** For every connection of the Host, also those of its libraries. Node gives each address of a service 250 ms, breaks
 * the attempt off and takes the next one. Only the last has more time, and that is mostly an IPv6 address, which many
 * networks do not reach: where a connection takes longer, every question failed (nodejs/node issue 54359). Two seconds
 * are enough for a far service, and for a first packet that got lost. IPv4 goes first, so that nobody waits as long for
 * an IPv6 that leads nowhere. */
const ATTEMPT_MS = 2_000;
setDefaultAutoSelectFamilyAttemptTimeout(ATTEMPT_MS);
setDefaultResultOrder('ipv4first');
/** A quiet connection is asked for a sign of life after this time, and counts as gone after ten seconds without one. When the
 * learner changes the Wi-Fi or a VPN in the middle of an answer, nobody says that the old connection is dead: with the
 * library's own minute the answer stood still for 70 seconds before it was asked for again. */
const QUIET_MS = 15_000;
/** Security software that inspects encrypted traffic, and some school and company networks, sign every answer with a
 * certificate of their own. Windows and the browsers trust it, but Node knows only its bundled list, so every question
 * failed. What the computer trusts is added to that list, for the libraries too. Every connection is still verified.
 * One damaged entry in the computer's list fails the whole call (nodejs/node issue 61636): then the bundled list stays. */
export function trustThisComputer() {
  try { tls.setDefaultCACertificates([...new Set([...tls.getCACertificates('default'), ...tls.getCACertificates('system')])]); }
  catch (error) { console.warn(`The certificates of this computer could not be read: ${error.code ?? error.name}`); }
}
trustThisComputer();
/** Windows says only "socks", which some programs take for SOCKS4. The proxies of today answer SOCKS5 there, and the library speaks nothing else. */
export const proxyAddress = proxy => (proxy.includes('://') ? proxy : `http://${proxy}`).replace(/^socks(?:4a?|5h)?:/, 'socks5:');
let computer;
/** The proxy in the Windows settings, which a proxy program switches on and off while the Host runs. The learning service
 * reads it for every question (integration/model_connection.py); the copy in the environment is from the start. */
export function followProxy(now) {
  if (!now) return;
  computer = {};
  for (const scheme of ['http', 'https', 'all']) {
    const name = `${scheme.toUpperCase()}_PROXY`, route = now[scheme] ?? '';
    computer[name] = route;
    // The programs that the model starts read it here, and most of them know no SOCKS.
    if ((process.env[name] ?? '') !== route) process.env[name] = route.startsWith('http') ? route : '';
  }
}
/** The proxy for this address: the setting of this computer, or what the learner's own environment names. */
export function proxyOf({ protocol, hostname, port }, env = process.env) {
  const read = name => env[name.toLowerCase()]?.trim() || env[name]?.trim();
  const open = (read('NO_PROXY') ?? '').split(/[\s,]+/).filter(Boolean).some(entry => {
    const [, host, only] = /^(?:\*?\.)?(\*|\[.*\]|[^:]*)(?::(\d+))?$/.exec(entry.toLowerCase()) ?? [];
    return host && (!only || only === (port || (protocol === 'https:' ? '443' : '80'))) && (host === '*' || hostname === host || hostname.endsWith(`.${host}`));
  });
  const route = name => computer && env === process.env ? computer[name] : read(name);
  return open ? null : route(protocol === 'https:' ? 'HTTPS_PROXY' : 'HTTP_PROXY') || route('ALL_PROXY') || null;
}
const ways = new Map();

export function wayOut({ proxy = null, verify = true, ca_file = null }) {
  const key = JSON.stringify([proxy, verify, ca_file]);
  if (!ways.has(key)) {
    const secure = { rejectUnauthorized: verify, keepAliveInitialDelay: QUIET_MS,
      ...(ca_file ? { ca: [...tls.getCACertificates('default'), readFileSync(ca_file, 'utf8')] } : {}) };
    const limits = { headersTimeout: 0, bodyTimeout: 0 };
    const uri = proxy && proxyAddress(proxy);
    ways.set(key, proxy
      // To a SOCKS proxy the library speaks TLS as soon as it gets `proxyTls`, and there it forgets the limits.
      ? new ProxyAgent({ ...limits, uri, requestTls: { ...secure, timeout: CONNECT_MS }, connectTimeout: CONNECT_MS, ...(uri.startsWith('socks') ? {} : { proxyTls: secure }) })
        .compose(send => (options, handler) => send({ ...limits, ...options }, handler))
      : new Agent({ ...limits, connect: { ...secure, timeout: CONNECT_MS } }));
  }
  return ways.get(key);
}

/** Some services refuse a text with a NUL, which PDF files and commands leave in it, and with it every later question of the
 * conversation. Nobody can see one, so nothing is lost. */
const withoutNul = (_key, value) => typeof value === 'string' && value.includes('\0') ? value.replaceAll('\0', '') : value;

/** The provider's answer once it has begun. A refusal throws a ProviderError with its text. */
export async function postJson(url, { headers, body, network, signal }) {
  let response;
  try {
    response = await fetch(url, { method: 'POST', body: JSON.stringify(body, withoutNul), signal, dispatcher: wayOut(network ?? {}),
      headers: { 'User-Agent': 'DeepSteam', Accept: 'application/json', ...headers, 'Content-Type': 'application/json' } });
    if (response.ok && !/^\s*text\/html/i.test(response.headers.get('content-type') ?? '')) return response;
  } catch (cause) {
    if (signal?.aborted) throw signal.reason;
    // A key with a letter that no header can hold: nothing was sent, and nothing will be.
    if (/ByteString|invalid header|header value/i.test(cause.message)) throw new ProviderError('The API key holds characters that are not allowed: authentication required', { status: 401, cause });
    // `fetch failed` hides the reason one level down.
    throw new ProviderError(cause.cause?.message || cause.message, { network: true, cause: cause.cause ?? cause });
  }
  if (response.ok) { await response.body?.cancel(); throw new ProviderError(WRONG_ADDRESS, { status: 404 }); }
  throw new ProviderError(await response.text().catch(() => '') || response.statusText, { status: response.status, headers: response.headers });
}
