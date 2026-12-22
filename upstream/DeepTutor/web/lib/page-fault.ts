import { browserStorage } from "@/shared/storage";
import { isMissingScript, serviceReady } from "@/lib/script-loading";

/**
 * A part of a page that failed while it was drawn (ADR 0066).
 *
 * The learner sees one calm line in its place. What went wrong is kept for
 * the problem report, which is the only place that shows the technical text.
 */

const KEPT = 20;
const kept: string[] = [];
const listeners = new Set<(fault: string) => void>();

export function reportFault(part: string, error: unknown): void {
  const fault = `${part}: ${error instanceof Error ? error.message : String(error)}`;
  // An answer that is still being written fails again with every new word.
  if (kept.includes(fault)) return;
  kept.push(fault);
  if (kept.length > KEPT) kept.shift();
  for (const listener of listeners) listener(fault);
}

/** Hands over the faults so far, then each new one. */
export function subscribeFaults(listener: (fault: string) => void): () => void {
  for (const fault of kept) listener(fault);
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

const RELOADED_AT = "deepsteam:page-reloaded-at";
const RELOAD_GAP_MS = 60_000;

/**
 * Loads the page again once its service answers. Nothing happens while it does
 * not, because the window would then show an error of its own.
 */
export async function reloadPage(): Promise<boolean> {
  if (!(await serviceReady())) return false;
  window.location.reload();
  return true;
}

/** The same without being asked: at most once a minute, so it cannot loop. */
export async function reloadByItself(): Promise<boolean> {
  const last = Number(browserStorage.readRaw("session", RELOADED_AT));
  if (Date.now() - last < RELOAD_GAP_MS) return false;
  // Without the mark there would be nothing to stop a second round.
  if (!browserStorage.writeRaw("session", RELOADED_AT, String(Date.now()))) return false;
  return reloadPage();
}

const RETRY_GAP_MS = 30_000;
let retried = { address: "", at: 0 };

/**
 * What "Try again" does for a whole page: draw it again, and load it again if
 * that did not help a moment ago or if a script of it is missing.
 */
export async function retryPage(error: unknown, drawAgain: () => void): Promise<void> {
  const address = window.location.pathname;
  const again = retried.address === address && Date.now() - retried.at < RETRY_GAP_MS;
  retried = { address, at: Date.now() };
  if (!again && !isMissingScript(error)) drawAgain();
  else await reloadPage();
}
