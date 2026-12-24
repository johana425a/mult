/**
 * DeepSteam runs this service on the learner's own computer, without a sign-in. Only the
 * classroom's server asks here, never a page; a browser on that computer, however, hands over
 * the requests of any website (ADR 0017). It names the page that asks (Origin), or the name of
 * the website that points here (Host).
 */
export function asksFromAWebsite(headers: Headers): boolean {
  const calledAs = (headers.get('host') ?? '').split(':')[0];
  return headers.has('origin') || !['127.0.0.1', 'localhost'].includes(calledAs);
}
