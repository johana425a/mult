/**
 * What the reader says about a file: why it could not be added, what its text
 * view leaves out, and why an action on a page stopped. The codes come from the backend
 * (deeptutor/reading/models.py `ReadingError.reason` and
 * deeptutor/reading/office_layout.py `READING_NOTES`, and
 * deeptutor/api/routers/reading_extensions.py for actions); every sentence is a
 * translation key.
 */
import i18n from "i18next";
import { LearnerFacingError } from "@/lib/learner-failure";
import { modelFailureReason } from "@/lib/service-message";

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

/** Why a file cannot be used, as a translation key; undefined for anything that is not about the file. */
export function fileProblem(reason: string): string | undefined {
  return Object.hasOwn(IMPORT_REASONS, reason) ? IMPORT_REASONS[reason] : undefined;
}

/** The file itself is the problem: sending it again cannot help. */
export class ReadingImportError extends LearnerFacingError {
  readonly reason: string;

  constructor(reason: string) {
    super(String(i18n.t(IMPORT_REASONS[reason])));
    this.reason = reason;
  }
}

const ACTION_PROBLEMS: Readonly<Record<string, string>> = {
  reading_page_without_text:
    "This page has no text to work with. It may be a picture or a scan.",
  reading_action_busy: "This is still working on your last request. Wait for it to finish.",
  reading_action_timed_out: "The model took too long to answer. Please try again.",
  reading_action_model:
    "The model did not answer. Check it in Settings, or try again in a moment.",
  reading_action_failed: "The model's reply could not be used here. Please try again.",
};

/** The error for a reading action that stopped, or null for anything else. */
export function readingActionError(detail: unknown): LearnerFacingError | null {
  if (typeof detail !== "object" || detail === null) return null;
  const { code, message } = detail as { code?: unknown; message?: unknown };
  if (typeof code !== "string" || !Object.hasOwn(ACTION_PROBLEMS, code)) return null;
  // An empty account or a refused key has its own sentence, with what to do.
  const reason = code === "reading_action_model" ? modelFailureReason(message) : "";
  return new LearnerFacingError(reason || String(i18n.t(ACTION_PROBLEMS[code])));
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
