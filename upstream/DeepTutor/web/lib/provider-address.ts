/** The address of a model service, the way people type it: "api.example.com/v1"
 * or "localhost:11434". A missing scheme is filled in: plain HTTP on this
 * computer and the local network, HTTPS everywhere else. Null when it cannot be
 * an address. */
export function providerAddress(text: string): string | null {
  const typed = text.trim();
  if (!typed || /\s/.test(typed)) return null;
  const complete = /^[a-z][a-z\d+.-]*:\/\//i.test(typed) ? typed : `${isLocal(typed) ? "http" : "https"}://${typed}`;
  try {
    const url = new URL(complete);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return null;
    // One bare word is a name somebody has not finished typing, not an address.
    if (complete !== typed && !isLocal(typed) && !url.hostname.includes(".")) return null;
    return complete;
  } catch {
    return null;
  }
}

function isLocal(address: string): boolean {
  const host = address.split("/")[0].replace(/:\d+$/, "").toLowerCase();
  return (
    host === "localhost" ||
    host === "[::1]" ||
    host === "host.docker.internal" ||
    host.endsWith(".local") ||
    /^(127|10)\.\d+\.\d+\.\d+$/.test(host) ||
    /^192\.168\.\d+\.\d+$/.test(host) ||
    /^172\.(1[6-9]|2\d|3[01])\.\d+\.\d+$/.test(host) ||
    // "my-server:8000": a port on a name without a domain is a computer nearby.
    /^[a-z\d-]+:\d+(\/|$)/i.test(address)
  );
}

/** What to call a connection nobody named: the computer it points to. */
export function addressName(address: string): string {
  try {
    return new URL(address).hostname.replace(/^(www|api)\./, "");
  } catch {
    return "";
  }
}
