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
import { rootCertificates } from 'node:tls';
import { Agent, ProxyAgent, fetch, setGlobalDispatcher } from 'undici';
import { awake, brokenBySleep } from './awake.mjs';
import { ProviderError } from './model_failures.mjs';

const CONNECT_MS = 15_000;
/** For every connection of the Host, also those of its libraries. Node gives each address of a service 250 ms, breaks
 * the attempt off and takes the next one. Only the last has more time, and that is mostly an IPv6 address, which many
 * networks do not reach: where a connection takes longer, every question failed (nodejs/node issue 54359). Two seconds
 * are enough for a far service, and for a first packet that got lost. IPv4 goes first, so that nobody waits as long for
 * an IPv6 that leads nowhere. */
const ATTEMPT_MS = 2_000;
setDefaultAutoSelectFamilyAttemptTimeout(ATTEMPT_MS);
setDefaultResultOrder('ipv4first');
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
    const tls = { rejectUnauthorized: verify, ...(ca_file ? { ca: [...rootCertificates, readFileSync(ca_file, 'utf8')] } : {}) };
    // undici speaks TLS to a SOCKS proxy as soon as it is given settings for that, and no such proxy understands it.
    const toProxy = proxy?.startsWith('socks') ? {} : { proxyTls: tls };
    const way = proxy
      ? new ProxyAgent({ ...limits, uri: proxy.replace(/^socks5h:/, 'socks5:'), requestTls: { ...tls, timeout: CONNECT_MS }, ...toProxy, connectTimeout: CONNECT_MS })
      : new Agent({ ...limits, connect: { ...tls, timeout: CONNECT_MS } });
    ways.set(key, way.compose(dispatch => (options, handler) => {
      const again = () => { if (options.signal?.aborted) handler.onResponseError?.(null, options.signal.reason); else wayOut({ proxy, verify, ca_file }, limits).dispatch(options, handler); };
      // A proxy changes the options that it is given, so each try gets its own.
      return dispatch({ ...options }, onThisComputer(options.origin) ? handler : new Listener(handler, again));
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
    if (response.ok) return response;
  } catch (cause) {
    if (signal?.aborted) throw signal.reason;
    // `fetch failed` hides the reason one level down.
    throw new ProviderError(cause.cause?.message || cause.message, { network: true, cause: cause.cause ?? cause });
  }
  throw new ProviderError(await response.text().catch(() => '') || response.statusText, { status: response.status, headers: response.headers });
}
