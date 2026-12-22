"use client";

import { Minus, Plus } from "lucide-react";
import { useTranslation } from "react-i18next";
import { FIT_WIDTH, nextPdfZoom, PDF_ZOOM_STEPS } from "@/lib/pdf-zoom";
import Tooltip from "@/shared/ui/Tooltip";
import { PreferenceButton } from "./ReaderDisplayControls";

/** Lies over the page instead of taking a row from it, so it stays faint until it is used. */
export function PdfZoomControls({
  zoom,
  onChange,
}: {
  zoom: number;
  onChange: (zoom: number) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="absolute bottom-4 left-1/2 z-10 flex -translate-x-1/2 items-center rounded-full border border-[var(--border)] bg-[var(--card)] px-1 text-[var(--foreground)] opacity-70 shadow-md transition-opacity focus-within:opacity-100 hover:opacity-100">
      <PreferenceButton
        label={t("Zoom out")}
        icon={Minus}
        disabled={zoom === PDF_ZOOM_STEPS[0]}
        onClick={() => onChange(nextPdfZoom(zoom, -1))}
      />
      <Tooltip label={t("Fit the page to the width")}>
        <button
          type="button"
          onClick={() => onChange(FIT_WIDTH)}
          className="min-w-12 rounded-lg px-1 py-1 text-center text-[11.5px] tabular-nums hover:bg-[var(--muted)]"
        >
          {Math.round(zoom * 100)}%
        </button>
      </Tooltip>
      <PreferenceButton
        label={t("Zoom in")}
        icon={Plus}
        disabled={zoom === PDF_ZOOM_STEPS.at(-1)}
        onClick={() => onChange(nextPdfZoom(zoom, 1))}
      />
    </div>
  );
}
