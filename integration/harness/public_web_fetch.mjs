/** Web pages for the model: only from public addresses, also behind a proxy (ADR 0100).
 *
 * The model chooses the address, so a page may never come from this computer or
 * its network. The official provider looks a name up once, refuses it when one
 * address is not public, and connects to the addresses it has checked. That
 * check stays the only one here. What a proxy program changes is who knows the
 * addresses, so then a name service is asked for them over HTTPS, and the proxy
 * is handed the checked address, never the name.
 */
import { lookup } from 'node:dns/promises';
import { HttpFetchProvider } from '@deepseek-ai/dsh-web-fetch-http';
import { WebError } from '@deepseek-ai/dsh-web';
import { fetch, ProxyAgent } from 'undici';
import { proxyAddress, proxyOf, wayOut } from './model_network.mjs';

/** Clash, sing-box and others that take the whole computer (TUN) answer every name with an address of this range, which
 * belongs to nobody (RFC 2544), and look up the real one themselves. */
const STAND_IN = /^198\.1[89]\./;
/** Services that answer under an address of their own, so that nobody has to look up theirs. The last one is in China. */
const NAME_SERVICES = ['https://1.1.1.1/dns-query', 'https://8.8.8.8/resolve', 'https://223.5.5.5/resolve'];
const NAME_MS = 4_000;
/** Where the direct way leads nowhere, half of the 30 seconds of a page stay for the way through the proxy. */
const DIRECT_MS = 10_000;

const TEXT = /^\s*(?:text\/|application\/(?:json|xml|[\w.-]+\+(?:json|xml))\s*(?:;|$))/i;
// The encoding that a page names in its own first lines.
const DECLARED = /<(?:meta|\?xml)[^>]{0,200}?(?:charset|encoding)\s*=\s*["']?\s*([\w.:-]{2,40})/i;

/**
 * The encoding of a page. Few pages in an older one say so in the header of the
 * answer, most of them in their first lines, some say nothing, and some say
 * UTF-8 by mistake. Read as UTF-8 a Chinese page is nothing but replacement signs.
 */
export function pageEncoding(bytes, contentType = '') {
  const reads = (label) => {
    try {
      // The end may have been cut inside a character: that is no fault.
      new TextDecoder(label, { fatal: true }).decode(bytes, { stream: true });
      return true;
    } catch { return false; }
  };
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return 'utf-16le';
  if (bytes[0] === 0xfe && bytes[1] === 0xff) return 'utf-16be';
  // Two old encodings hold no byte that UTF-8 refuses: they show by these two.
  const plain = reads('utf-8');
  if (plain && !bytes.includes(0) && !bytes.includes(0x1b)) return 'utf-8';
  const inHeader = /;\s*charset\s*=\s*"?([^";]+)"?/i.exec(contentType)?.[1];
  const inPage = DECLARED.exec(new TextDecoder('latin1').decode(bytes.subarray(0, 4096)))?.[1];
  for (const name of [inHeader, inPage]) {
    try {
      const { encoding } = new TextDecoder(name?.trim() || 'utf-8');
      if (!encoding.startsWith('utf-8')) return encoding;
    } catch { /* no encoding has this name */ }
  }
  return !plain && reads('gb18030') ? 'gb18030' : 'utf-8';
}

export class PublicPinnedHttpFetch extends HttpFetchProvider {
  #checked; #names; #env;
  /** Hosts that were reached through the proxy only. */
  #behind = new Set();

  constructor(limits, { look = lookup, names = NAME_SERVICES, env = process.env } = {}) {
    super(limits);
    this.#checked = this.resolveAddresses;
    this.#names = names;
    this.#env = env;
    this.resolveAddresses = (name, signal) => this.#checked(name, signal, async (host, options) => {
      const found = await look(host, options);
      return found.some(({ address }) => STAND_IN.test(address)) ? await this.#realAddresses(host, signal) : found;
    });
  }

  async #realAddresses(name, signal, dispatcher = wayOut({})) {
    for (const service of this.#names) {
      try {
        const response = await fetch(`${service}?name=${encodeURIComponent(name)}&type=A`, { dispatcher,
          headers: { accept: 'application/dns-json' }, signal: AbortSignal.any([signal, AbortSignal.timeout(NAME_MS)]) });
        const { Answer = [] } = await response.json();
        return Answer.filter(({ type }) => type === 1).map(({ data }) => ({ address: data, family: 4 }));
      } catch { signal.throwIfAborted(); }
    }
    throw new WebError(`the public address of "${name}" could not be looked up`, 'WEB_PROVIDER_ERROR');
  }

  async readBody(response, finalUrl, signal) {
    const contentType = response.headers.get('content-type') ?? '';
    if (response.body === null || !TEXT.test(contentType)) return super.readBody(response, finalUrl, signal);
    const { bytes, truncatedByBytes } = await this.readCapped(response, signal);
    const type = `${contentType.split(';')[0].trim()}; charset=${pageEncoding(bytes, contentType)}`;
    const page = await super.readBody(
      new Response(bytes, { status: response.status, headers: { 'content-type': type } }), finalUrl, signal);
    return { ...page, truncated: page.truncated || truncatedByBytes };
  }

  /** One hop. The direct way comes first; many pages need no proxy, and it may be off. A page that cannot be reached that
   * way is asked for through the proxy that the computer uses, as the learner's browser does. */
  async requestOnce(url, signal) {
    const proxy = proxyOf(url, this.#env);
    if (!proxy) return super.requestOnce(url, signal);
    if (this.#behind.has(url.host)) {
      try { return await this.#through(proxy, url, signal); }
      catch { this.#behind.delete(url.host); return super.requestOnce(url, signal); }
    }
    const late = new AbortController(), timer = setTimeout(() => late.abort(), DIRECT_MS);
    try { return await super.requestOnce(url, AbortSignal.any([signal, late.signal])); }
    catch (error) {
      if (signal.aborted || error.code === 'WEB_BLOCKED_URL') throw error;
      try {
        const page = await this.#through(proxy, url, signal);
        this.#behind.add(url.host);
        return page;
      } catch (second) {
        if (second.code === 'WEB_BLOCKED_URL') throw second;
        throw new WebError(`"${url.host}" could not be reached, neither directly (${late.signal.aborted ? 'no answer' : error.message}) `
          + `nor through the proxy of this computer (${second.cause?.message ?? second.message})`, 'WEB_PROVIDER_ERROR');
      }
    } finally { clearTimeout(timer); }
  }

  async #through(proxy, url, signal) {
    const [{ address, family }] = await this.#checked(url.hostname, signal, name => this.#realAddresses(name, signal, wayOut({ proxy })));
    const checked = new URL(url);
    checked.hostname = family === 6 ? `[${address}]` : address;
    // Only the connection goes to the address. The certificate and the page still belong to the name.
    const dispatcher = new ProxyAgent({ uri: proxyAddress(proxy), proxyTunnel: true, connectTimeout: DIRECT_MS,
      requestTls: checked.hostname === url.hostname ? {} : { servername: url.hostname } });
    const pinned = dispatcher.compose(send => (options, handler) =>
      send({ ...options, origin: checked.origin, headers: { ...options.headers, host: url.host } }, handler));
    try {
      const response = await fetch(url, { redirect: 'manual', signal, dispatcher: pinned,
        headers: { 'user-agent': this.limits.userAgent, accept: 'text/html,application/xhtml+xml,text/*;q=0.9,application/json;q=0.8' } });
      return { response, close: () => dispatcher.close() };
    } catch (error) { await dispatcher.close(); throw error; }
  }
}

export const name = 'deepsteam-public-pinned-web-fetch';
export const inject = ['web'];
export function apply(ctx) {
  ctx.web.registerFetchProvider(new PublicPinnedHttpFetch({ userAgent: 'DeepSteam/official-harness',
    maxResponseBytes: 5_000_000, maxBodyChars: 100_000, timeoutMs: 30_000, maxRedirects: 5 }));
}
