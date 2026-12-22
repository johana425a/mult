import type { ComponentType } from "react";

/**
 * Fetches a part that its page can do without. Use it inside `dynamic()`.
 *
 * A script that does not arrive raises its error while the page is rendered,
 * and takes the whole page down with it. An optional part is asked for once
 * more after a moment, and is then left out: the message box around it keeps
 * working (ADR 0023).
 */
export async function optionalPart<Props extends object>(
  load: () => Promise<ComponentType<Props>>,
  retryAfterMs = 1_000,
): Promise<ComponentType<Props>> {
  try {
    return await load();
  } catch {
    await new Promise((resolve) => setTimeout(resolve, retryAfterMs));
  }
  try {
    return await load();
  } catch {
    return () => null;
  }
}
