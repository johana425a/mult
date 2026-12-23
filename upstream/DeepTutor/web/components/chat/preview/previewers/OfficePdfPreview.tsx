"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import PdfPreview from "./PdfPreview";
import { requestPreview } from "./requestPreview";

type PreviewState =
  | { kind: "loading"; sourceUrl: string }
  | { kind: "ready"; sourceUrl: string; pdfUrl: string }
  | { kind: "fallback"; sourceUrl: string };

/**
 * Use the server's Office layout engine for real page/slide boundaries. The
 * original-format renderer remains available if conversion fails.
 */
export default function OfficePdfPreview({
  url,
  filename,
  page,
  fallback,
}: {
  url: string;
  filename: string;
  /** A slide: each becomes one page. */
  page?: number;
  fallback: ReactNode;
}) {
  const { t } = useTranslation();
  const [state, setState] = useState<PreviewState>({
    kind: "loading",
    sourceUrl: url,
  });

  useEffect(() => {
    const controller = new AbortController();
    let pdfUrl: string | null = null;
    setState({ kind: "loading", sourceUrl: url });

    (async () => {
      try {
        const response = await requestPreview("pdf", url, filename, controller.signal);
        if (!response.ok || !response.headers.get("content-type")?.includes("application/pdf")) {
          throw new Error("Office conversion unavailable");
        }
        const pdf = await response.blob();
        if (!pdf.size) throw new Error("Office conversion returned an empty PDF");
        if (controller.signal.aborted) return;
        pdfUrl = URL.createObjectURL(pdf);
        setState({ kind: "ready", sourceUrl: url, pdfUrl });
      } catch {
        if (!controller.signal.aborted) {
          setState({ kind: "fallback", sourceUrl: url });
        }
      }
    })();

    return () => {
      controller.abort();
      if (pdfUrl) URL.revokeObjectURL(pdfUrl);
    };
  }, [filename, url]);

  const current = state.sourceUrl === url ? state : { kind: "loading" as const };
  if (current.kind === "ready") {
    return (
      <PdfPreview key={current.pdfUrl} url={current.pdfUrl} filename={filename} page={page} />
    );
  }
  if (current.kind === "fallback") return <>{fallback}</>;
  return (
    <div className="flex h-full items-center justify-center gap-2 bg-[var(--muted)]/30 text-[12px] text-[var(--muted-foreground)]">
      <Loader2 size={14} className="animate-spin" />
      <span>{t("Loading preview…")}</span>
    </div>
  );
}
