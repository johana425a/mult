/**
 * What a block of a book says to the reader.
 *
 * The planner writes a brief for whoever writes or draws a block ("Explain why the
 * reverse reaction can be left out, then …"). The brief stays with the block, and the
 * page printed it: as a line above a section, in the outline and below the figures.
 */

type Fields = Record<string, unknown> | undefined;

const text = (value: unknown) => (typeof value === "string" ? value.trim() : "");

/** The words below a figure. A book from before there were captions only has the brief. */
export function captionOf(payload: Fields): string {
  if (!payload) return "";
  return text("caption" in payload ? payload.caption : payload.description);
}

/** Up to here a brief is a name ("Km and Vmax") and not yet an instruction. */
const NAME_LENGTH = 24;

/** The name of a block that got none: a short brief, or the first heading in it. */
export function nameFromContent(params: Fields, payload: Fields): string {
  const brief = text(params?.focus);
  if (brief && [...brief].length <= NAME_LENGTH) return brief;
  // A callout carries the heading that the page shows above it.
  const label = text(payload?.label);
  if (label) return label;
  const parts = Array.isArray(payload?.subsections) ? payload.subsections : [];
  return parts.map((part) => text((part as Fields)?.heading)).find(Boolean) ?? "";
}
