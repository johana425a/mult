/**
 * Lines that the document import writes into a unit for the model.
 *
 * Text cut out of a Word, PowerPoint or Excel file carries where it came from,
 * what could not be read and which tool looks at a picture. The model needs
 * those lines; to a learner they are noise in a foreign language. The reader
 * therefore keeps them in the DOM, collapsed, because every saved highlight is
 * resolved against the unit's exact text, and says what matters in words of
 * its own next to the page.
 */

const NOTES_START = "[Document reading notes]";
const SPEAKER_NOTES = "[Speaker notes]";
const LOCATOR_LINE = /^(?:--- (?:Page|Slide) \d+ ---|\[Source location: [^\]]*\])$/;
const PICTURE_STAND_IN = /^\[Source image pending: .*\]$/;

export type ServiceLine = "hidden" | "speaker-notes";

/** Which lines of a unit are not the document's own text, by line index. */
export function readerServiceLines(text: string): Map<number, ServiceLine> {
  const found = new Map<number, ServiceLine>();
  const lines = text.split("\n");
  let inNotes = false;
  lines.forEach((line, index) => {
    const value = line.trim();
    if (inNotes && value.startsWith("- ")) {
      found.set(index, "hidden");
      return;
    }
    inNotes = value === NOTES_START;
    if (inNotes || LOCATOR_LINE.test(value) || PICTURE_STAND_IN.test(value)) {
      found.set(index, "hidden");
    } else if (value === SPEAKER_NOTES) {
      found.set(index, "speaker-notes");
    }
  });
  return found;
}

/** Whether the import could not turn everything in the file into text. */
export function hasReadingNotes(text: string): boolean {
  return text.split("\n").some((line) => line.trim() === NOTES_START);
}

/** The document's own text: what is read aloud, quoted or used as a label. */
export function withoutServiceLines(text: string): string {
  const service = readerServiceLines(text);
  if (!service.size) return text;
  return text
    .split("\n")
    .filter((_, index) => !service.has(index))
    .join("\n")
    .trim();
}

type Translate = (key: string, values?: Record<string, unknown>) => string;

/** A unit's place in the material: "Slide 3", in the learner's language. */
export function unitPlace(t: Translate, unit: string, n: number): string {
  if (unit === "slide") return t("Slide {{n}}", { n });
  if (unit === "chapter") return t("Chapter {{n}}", { n });
  if (unit === "page") return t("Page {{page}}", { page: n });
  return t("Section {{n}}", { n });
}

/** An outline row's own words, or its place when the file gives it none. */
export function outlineTitle(
  t: Translate,
  unit: string,
  row: { title: string; locator: number },
): string {
  return withoutServiceLines(row.title).trim() || unitPlace(t, unit, row.locator);
}
