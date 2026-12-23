import { apiFetch } from "@/lib/api";
import { PRODUCT_MARK } from "@/lib/product-brand";

/**
 * Scripts of a page that arrive late (ADR 0066).
 *
 * The parts of a page are fetched when they are needed. In the seconds in
 * which a local service starts again (ADR 0025) such a request is refused,
 * and the part would stay broken until the page is opened again. A refused
 * script is therefore asked for once more, as soon as the service answers.
 */

const PAUSES_MS = [0, 1_000, 2_000, 4_000, 8_000, 15_000];

/** Resolves to false when the service has not answered for half a minute. */
export async function serviceReady(pauses: readonly number[] = PAUSES_MS): Promise<boolean> {
  for (const pause of pauses) {
    if (pause) await new Promise(resolve => setTimeout(resolve, pause));
    try {
      const answer = await apiFetch(PRODUCT_MARK, {
        method: "HEAD",
        cache: "no-store",
        skipAuthRedirect: true,
      });
      if (answer.ok) return true;
    } catch {
      // Not reachable yet.
    }
  }
  return false;
}

export function patientLoader<Id, Result>(
  load: (id: Id) => Promise<Result>,
  ready: () => Promise<boolean> = serviceReady,
): (id: Id) => Promise<Result> {
  return async id => {
    try {
      return await load(id);
    } catch (error) {
      if (!(await ready())) throw error;
      return load(id);
    }
  };
}

/** What the bundler raises for a script or a style sheet that did not arrive. */
export function isMissingScript(error: unknown): boolean {
  return error instanceof Error && error.name === "ChunkLoadError";
}
