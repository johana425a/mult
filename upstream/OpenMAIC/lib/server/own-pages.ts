/**
 * DeepSteam runs this server on the learner's own computer, without a sign-in, and a browser
 * there hands it the requests of any website that asks. Only the app's own pages are answered,
 * and the app's programs, which name no page (ADR 0017). `integration/own_pages.py` holds the
 * same rule for the backend.
 */
const NAMES = ['127.0.0.1', 'localhost'];
const PAGES = NAMES.flatMap((name) => [3791, 3792, 3793].map((port) => `http://${name}:${port}`));

/** Whether a website asks: by its own name (Origin), or by a name that points here (Host). */
export function asksFromAWebsite(headers: Headers): boolean {
  const page = headers.get('origin');
  const calledAs = (headers.get('host') ?? '').split(':')[0];
  return (page !== null && !PAGES.includes(page)) || !NAMES.includes(calledAs);
}
