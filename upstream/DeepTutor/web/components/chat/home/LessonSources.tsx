"use client";

import { useTranslation } from "react-i18next";

/**
 * Where the lesson on a mastery card comes from, as the program wrote it.
 *
 * Passages are listed one per "- " line and stay folded away. A note that names
 * none says that the lesson is general knowledge, which must be read without
 * opening anything.
 */
export function LessonSources({ note, className = "" }: { note: string; className?: string }) {
  const { t } = useTranslation();
  const lines = note
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line && line !== "---");
  const count = lines.filter((line) => line.startsWith("- ")).length;
  const text = `text-[11.5px] leading-relaxed text-[var(--muted-foreground)] ${className}`;
  if (!lines.length) return null;
  if (!count) {
    return (
      <p data-lesson-sources="none" className={text}>
        {lines.join(" ")}
      </p>
    );
  }
  return (
    <details data-lesson-sources="listed" className={text}>
      <summary className="cursor-pointer select-none">
        {t("Source notes ({{count}})", { count })}
      </summary>
      <div className="mt-1 whitespace-pre-line">{lines.join("\n")}</div>
    </details>
  );
}
