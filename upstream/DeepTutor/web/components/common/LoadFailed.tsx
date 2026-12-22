"use client";

import { useTranslation } from "react-i18next";
import { calmActionNotice } from "@/lib/learner-copy";

/** Stands where a list belongs that could not be read, which is not an empty list. */
export default function LoadFailed({ onRetry }: { onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center gap-3 rounded-xl border border-[var(--border)] bg-[var(--card)]/40 px-4 py-4 text-[12.5px] text-[var(--muted-foreground)]"
    >
      <span className="min-w-0 flex-1">{calmActionNotice("load")}</span>
      <button
        type="button"
        onClick={onRetry}
        className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]/50"
      >
        {t("Try again")}
      </button>
    </div>
  );
}
