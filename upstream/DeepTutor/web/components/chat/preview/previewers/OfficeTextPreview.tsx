"use client";

import { Info, Loader2 } from "lucide-react";
import { useCallback, useLayoutEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import FallbackPreview from "./FallbackPreview";
import { requestPreview } from "./requestPreview";
import { useTextSource } from "./useTextSource";

/** The service's mark on a text that a message keeps only in part. */
const CUT = /\.\.\. ?\(truncated, \d+ chars total(; \w+ quota hit)?\)/;

/** Where the chapter named *heading* begins. The list of contents names it before that. */
function startOf(text: string, heading?: string): number {
  return heading ? Math.max(`\n${text}\n`.lastIndexOf(`\n${heading}\n`), 0) : 0;
}

/**
 * The text of a book, and of PowerPoint and legacy Office files when PDF
 * conversion is unavailable. It also reveals what the assistant read. Without
 * the whole text beside the file, the service takes it out of the file.
 */
export default function OfficeTextPreview({
  filename,
  extractedText,
  extractedTextUrl,
  url,
  heading,
}: {
  filename: string;
  extractedText: string | undefined;
  extractedTextUrl?: string | null;
  url: string | null;
  /** The chapter to open it at. */
  heading?: string;
}) {
  const { t } = useTranslation();
  const textOfFile = useCallback(
    (file: string, signal: AbortSignal) => requestPreview("text", file, filename, signal),
    [filename],
  );
  const whole = extractedText && !(url && CUT.test(extractedText)) ? extractedText : undefined;
  const state = useTextSource(
    whole ? null : extractedTextUrl || url,
    filename,
    whole,
    extractedTextUrl ? undefined : textOfFile,
  );

  const text = state.kind === "ready" ? state.text : extractedText;
  const start = startOf(text ?? "", heading);
  const chapter = useRef<HTMLSpanElement>(null);
  // Before the first paint, or the book shows its first page and then jumps.
  useLayoutEffect(() => {
    if (start) chapter.current?.scrollIntoView({ block: "start" });
  }, [start, state.kind]);

  if (state.kind === "loading") {
    return (
      <div className="flex h-full items-center justify-center gap-2 text-[12px] text-[var(--muted-foreground)]">
        <Loader2 size={14} className="animate-spin" />
        <span>{t("Loading preview…")}</span>
      </div>
    );
  }

  if (!text) {
    return <FallbackPreview filename={filename} url={url} />;
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-start gap-2 border-b border-[var(--border)] bg-[var(--muted)]/40 px-5 py-2.5 text-[11px] text-[var(--muted-foreground)]">
        <Info size={13} strokeWidth={1.6} className="mt-px shrink-0" />
        <p>
          {t(
            "Showing extracted text — the same content the assistant reads. Download the original to see full formatting.",
          )}
        </p>
      </div>
      <div className="flex-1 overflow-y-auto px-6 py-5">
        <pre className="whitespace-pre-wrap break-words font-sans text-[13px] leading-relaxed text-[var(--foreground)]">
          {text.slice(0, start)}
          <span ref={chapter}>{text.slice(start)}</span>
        </pre>
      </div>
    </div>
  );
}
