/** Keep the official direct DNS-pinned HTTP backend; refuse uncheckable proxy DNS. */
import { HttpFetchProvider } from '@deepseek-ai/dsh-web-fetch-http';
import { proxyRouteFor } from '@deepseek-ai/dsh-http-proxy';
import { WebError } from '@deepseek-ai/dsh-web';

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
  async readBody(response, finalUrl, signal) {
    const contentType = response.headers.get('content-type') ?? '';
    if (response.body === null || !TEXT.test(contentType)) return super.readBody(response, finalUrl, signal);
    const { bytes, truncatedByBytes } = await this.readCapped(response, signal);
    const type = `${contentType.split(';')[0].trim()}; charset=${pageEncoding(bytes, contentType)}`;
    const page = await super.readBody(
      new Response(bytes, { status: response.status, headers: { 'content-type': type } }), finalUrl, signal);
    return { ...page, truncated: page.truncated || truncatedByBytes };
  }

  // The pinned official implementation calls this method for every redirect
  // hop. Its direct branch resolves and validates every IP and pins transport.
  // A remote-DNS proxy cannot offer that guarantee, so reject it before any
  // request is sent. Never change the global proxy used by model services.
  async requestOnce(url, signal) {
    if (proxyRouteFor(url).proxied) {
      throw new WebError('This webpage route uses a remote-DNS proxy whose public destination cannot be verified. '
        + 'The webpage request was blocked before network access. Use a direct webpage connection; the model proxy remains unchanged.',
      'WEB_PROXY_DESTINATION_UNVERIFIABLE');
    }
    return super.requestOnce(url, signal);
  }
}

export const name = 'deepsteam-public-pinned-web-fetch';
export const inject = ['web'];
export function apply(ctx) {
  ctx.web.registerFetchProvider(new PublicPinnedHttpFetch({ userAgent: 'DeepSteam/official-harness',
    maxResponseBytes: 5_000_000, maxBodyChars: 100_000, timeoutMs: 30_000, maxRedirects: 5 }));
}
