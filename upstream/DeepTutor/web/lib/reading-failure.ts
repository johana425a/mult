import i18n, { type TFunction } from "i18next";
import { calmActionNotice } from "@/lib/learner-copy";
import { fileProblem } from "@/lib/reading-notes";

/** What a material needs before it can be prepared, by the code of its failure, as translation keys. */
const REASONS: Readonly<Record<string, string>> = {
  stt_not_configured:
    "Audio and video need a speech-to-text model. Choose one in Settings → Voice, then retry.",
  media_source_missing: "The stored file is gone. Upload it again.",
  import_interrupted: "The app was closed before this was ready. Try again.",
  // An address that gave nothing to read (deeptutor/reading/ingestion.py).
  web_page_gone: "There is no page at this address any more, or it was mistyped.",
  web_page_refused:
    "This website does not let programs read this page. Save the page as a PDF in your browser and upload that file here.",
  web_page_busy: "The website is having trouble right now. Try again later.",
  web_page_unreachable:
    "The website could not be reached. Check the address and your network, then try again.",
  web_page_private: "Only public web pages can be imported, not addresses in your own network.",
  web_page_without_text:
    "This page shows its text only in a browser. Save the page as a PDF in your browser and upload that file here.",
  web_page_is_a_file:
    "This address leads to an audio or video file. Download it in your browser and upload it here.",
  web_file_too_large:
    "The file at this address is too large to fetch. Download it in your browser and upload it here.",
};

/**
 * What to tell the user about a material that could not be prepared.
 *
 * The server's `error_detail` is English prose written for a log, so a known
 * `error_code` is translated instead — and the codes worth translating are the
 * ones the user can act on. Two codes have the reason in `error_detail`: why a
 * document cannot be read, and why a speech service refused a recording (a
 * sentence of services/voice/failure.py, which has a translation).
 * Anything unrecognised gets the calm "didn't load" line from the
 * learner-failure owner (ADR 0016); the detail stays in the log.
 */
export function readingFailureMessage(
  material: { error_code?: string; error_detail?: string },
  t: TFunction,
): string {
  const { error_code: code = "", error_detail: detail = "" } = material;
  const reason =
    code === "reading_import_failed"
      ? fileProblem(detail)
      : Object.hasOwn(REASONS, code)
        ? REASONS[code]
        : code === "media_transcription_failed" && i18n?.exists?.(detail)
          ? detail
          : undefined;
  if (reason) return t(reason);
  return code || detail ? calmActionNotice("load") : "";
}
