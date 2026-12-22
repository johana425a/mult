/**
 * What the reader says about a file: why it could not be added, and what its
 * text view leaves out. The codes come from the backend
 * (deeptutor/reading/models.py `ReadingError.reason` and
 * deeptutor/reading/office_layout.py `READING_NOTES`); every sentence is a
 * translation key.
 */
import i18n from "i18next";
import { LearnerFacingError } from "@/lib/learner-failure";

const IMPORT_REASONS: Readonly<Record<string, string>> = {
  old_office:
    "This is an old Office format. Save it as .docx, .xlsx or .pptx and add it again.",
  unsupported: "This kind of file cannot be read here.",
  locked: "This file is protected with a password. Save a copy without it and add that.",
  damaged:
    "This file is damaged, or it is not the kind its name says. Open it in its own app, save a new copy and add that.",
  no_text: "This file has no text to read.",
  too_large: "This file is too large to read here.",
};

const VIEW_NOTES: Readonly<Record<string, string>> = {
  slides_text: "Slides are shown as text, tables and pictures, not in their original layout.",
  sheet_values: "Cells show their values and formulas as text. Nothing is recalculated.",
  objects_left_out: "Some formulas, charts or embedded objects may be incomplete here.",
  pictures_left_out: "Some pictures of this file are not shown here.",
};

/** The file itself is the problem: sending it again cannot help. */
export class ReadingImportError extends LearnerFacingError {
  readonly reason: string;

  constructor(reason: string) {
    super(String(i18n.t(IMPORT_REASONS[reason])));
    this.reason = reason;
  }
}

/** The error for a refused file, or null when *detail* is about something else. */
export function readingImportError(detail: unknown): ReadingImportError | null {
  if (typeof detail !== "object" || detail === null) return null;
  const { code, reason } = detail as { code?: unknown; reason?: unknown };
  if (code !== "reading_import_failed" || typeof reason !== "string") return null;
  return Object.hasOwn(IMPORT_REASONS, reason) ? new ReadingImportError(reason) : null;
}

/** Translation keys for the notes of a material; unknown codes are skipped. */
export function readingViewNotes(codes: readonly string[] | undefined): string[] {
  return (codes ?? [])
    .filter((code) => Object.hasOwn(VIEW_NOTES, code))
    .map((code) => VIEW_NOTES[code]);
}
