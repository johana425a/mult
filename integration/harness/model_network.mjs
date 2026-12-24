/** The way out to a model provider: the learner's proxy, certificates and patience (ADR 0100).
 *
 * The proxy belongs to one connection and never becomes the global one: reading
 * a web page has rules of its own (public_web_fetch.mjs). Node's own limit of 300
 * seconds is shorter than the thinking of a model at a high strength, so
 * model_answers.mjs keeps the time.
 */
import { setDefaultResultOrder } from 'node:dns';
import { readFileSync } from 'node:fs';
import { setDefaultAutoSelectFamilyAttemptTimeout } from 'node:net';
import tls from 'node:tls';
import { Agent, ProxyAgent, fetch, setGlobalDispatcher } from 'undici';
import { awake, brokenBySleep } from './awake.mjs';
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

// Nobody asks on a connection from before a sleep.
awake.onWake(() => { for (const way of ways.values()) way.close().catch(() => {}); ways.clear(); });
/** After a sleep, a request that found no way out tries again until the network is back. */
const NETWORK_AGAIN_MS = 1_000;

/** A model on this computer slept as well, and goes on. */
const onThisComputer = origin => /^(?:localhost|127\..*|\[::1\])$/.test(new URL(origin).hostname);

/** One request to another computer. It goes out `again` when a sleep has kept it from the network. */
class Listener {
  constructor(handler, again) { this.handler = handler; this.again = again; }
  onRequestStart(controller, context) { this.line = awake.connection(() => controller.abort(brokenBySleep())); return this.handler.onRequestStart?.(controller, context); }
  onRequestUpgrade(...args) { this.line.done(); return this.handler.onRequestUpgrade?.(...args); }
  onBodySent(...args) { return this.handler.onBodySent?.(...args); }
  onRequestSent(...args) { return this.handler.onRequestSent?.(...args); }
  onResponseStarted(...args) { return this.handler.onResponseStarted?.(...args); }
  onResponseStart(...args) { this.line.heard(); return this.handler.onResponseStart?.(...args); }
  onResponseData(...args) { this.line.heard(); return this.handler.onResponseData?.(...args); }
  onResponseEnd(...args) { this.line.done(); return this.handler.onResponseEnd?.(...args); }
  onResponseError(...args) {
    this.line?.done();
    if (!this.line && awake.justWoke()) setTimeout(this.again, NETWORK_AGAIN_MS);  // Nothing was sent yet.
    else return this.handler.onResponseError?.(...args);
  }
}

export function wayOut({ proxy = null, verify = true, ca_file = null }, limits = { headersTimeout: 0, bodyTimeout: 0 }) {
  awake.now();  // The first request after a sleep notices it here, and gets a new connection.
  const key = JSON.stringify([proxy, verify, ca_file, limits]);
  if (!ways.has(key)) {
    const secure = { rejectUnauthorized: verify, keepAliveInitialDelay: QUIET_MS,
      ...(ca_file ? { ca: [...tls.getCACertificates('default'), readFileSync(ca_file, 'utf8')] } : {}) };
    const uri = proxy && proxyAddress(proxy);
    const way = proxy
      // To a SOCKS proxy the library speaks TLS as soon as it gets `proxyTls`, and there it forgets the limits.
      ? new ProxyAgent({ ...limits, uri, requestTls: { ...secure, timeout: CONNECT_MS }, connectTimeout: CONNECT_MS, ...(uri.startsWith('socks') ? {} : { proxyTls: secure }) })
      : new Agent({ ...limits, connect: { ...secure, timeout: CONNECT_MS } });
    ways.set(key, way.compose(dispatch => (options, handler) => {
      const again = () => { if (options.signal?.aborted) handler.onResponseError?.(null, options.signal.reason); else wayOut({ proxy, verify, ca_file }, limits).dispatch(options, handler); };
      // A proxy changes the options that it is given, so each try gets its own.
      return dispatch({ ...limits, ...options }, onThisComputer(options.origin) ? handler : new Listener(handler, again));
    }));
  }
  return ways.get(key);
}

/** The Host's libraries ask with Node's own `fetch`: the connection of a DeepSeek account or key, its sign-in, web search.
 * A sleep breaks these requests as well. They have no proxy here, and keep Node's limits. */
setGlobalDispatcher(new Agent().compose(() => (options, handler) => wayOut({}, {}).dispatch(options, handler)));

/** A question to another part of the app. The one who asks keeps the time: Node hangs up after five minutes without a
 * word, and a tool that makes a video or reads a whole book needs longer. */
export const askApp = (url, options) => fetch(url, { ...options, dispatcher: wayOut({}) });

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
