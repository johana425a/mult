import i18n, { type TFunction } from "i18next";
import { calmActionNotice } from "@/lib/learner-copy";

/**
 * What to tell the user about a material that could not be prepared.
 *
 * The server's `error_detail` is English prose written for a log, so a known
 * `error_code` is translated instead — and the codes worth translating are the
 * ones the user can act on. Why a speech service refused a recording is one of
 * the sentences of services/voice/failure.py, which have a translation.
 * Anything unrecognised gets the calm "didn't load" line from the
 * learner-failure owner (ADR 0016); the detail stays in the log.
 */
export function readingFailureMessage(
  material: { error_code?: string; error_detail?: string },
  t: TFunction,
): string {
  if (material.error_code === "stt_not_configured") {
    return t(
      "Audio and video need a speech-to-text model. Choose one in Settings → Voice, then retry.",
    );
  }
  if (material.error_code === "media_source_missing") {
    return t("The stored file is gone. Upload it again.");
  }
  if (material.error_code === "import_interrupted") {
    return t("The app was closed before this was ready. Try again.");
  }
  const reason = material.error_code === "media_transcription_failed" && material.error_detail;
  if (reason && i18n?.exists?.(reason)) return t(reason);
  return material.error_code || material.error_detail ? calmActionNotice("load") : "";
}
