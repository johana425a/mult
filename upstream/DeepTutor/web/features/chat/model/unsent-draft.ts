/**
 * What goes back into the message box when a message will not be sent.
 *
 * A question that was too long, or meant for another model, can then be
 * reworked instead of typed again. Text typed in the meantime is never
 * replaced.
 */
export function draftFromUnsent(
  unsent: { role: string; content: string } | undefined,
  typed: string | undefined,
): string {
  if (typed?.trim() || unsent?.role !== "user") return "";
  return unsent.content;
}
