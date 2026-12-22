import type { NotebookSavePayload } from "@/components/notebook/SaveToNotebookModal";
import type { LearningCapture } from "@/lib/book-types";

/** A highlight of a book chapter as a notebook record that says where it is from. */
export function learningCaptureNote(
  capture: LearningCapture,
  t: (key: string, values?: Record<string, string>) => string,
): NotebookSavePayload {
  const quote = capture.source_text
    .split("\n")
    .map((line) => `> ${line}`.trimEnd())
    .join("\n");
  const source = t("From {{book}}, {{chapter}}", {
    book: capture.book_title || t("Untitled book"),
    chapter: capture.chapter_title || t("Unknown chapter"),
  });
  const first = capture.source_text.split("\n", 1)[0];
  return {
    recordType: "reading",
    title: first.length > 60 ? `${first.slice(0, 60)}…` : first,
    userQuery: "",
    // Without the blank line Markdown runs the source into the quote.
    output: [quote, capture.user_note.trim(), source]
      .filter(Boolean)
      .join("\n\n"),
    metadata: {
      book_id: capture.book_id,
      page_id: capture.page_id,
      block_id: capture.block_id,
      source_locator: capture.source_locator,
    },
  };
}
