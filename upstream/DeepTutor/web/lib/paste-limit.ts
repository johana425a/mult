/**
 * How many characters of a paste a text box has to leave out, or 0.
 *
 * The browser cuts a paste at `maxLength` without telling anyone. The person
 * then goes on with half a text, so every box says when that happens. A box
 * that keeps the whole text another way calls `preventDefault` first.
 */
export function charactersCutByPaste(event: ClipboardEvent): number {
  if (event.defaultPrevented) return 0;
  const field = event.target;
  if (
    !(field instanceof HTMLTextAreaElement || field instanceof HTMLInputElement)
  ) {
    return 0;
  }
  if (field.readOnly || field.disabled || field.maxLength < 0) return 0;
  const pasted = event.clipboardData?.getData("text/plain") ?? "";
  // A one-line box drops line breaks before it counts.
  const text =
    field instanceof HTMLInputElement ? pasted.replace(/[\r\n]+/g, "") : pasted.replace(/\r\n/g, "\n");
  const selected = Math.abs(
    (field.selectionEnd ?? 0) - (field.selectionStart ?? 0),
  );
  const room = Math.max(0, field.maxLength - field.value.length + selected);
  return Math.max(0, text.length - room);
}
