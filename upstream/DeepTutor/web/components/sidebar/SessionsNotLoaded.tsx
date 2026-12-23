"use client";

import { useEffect } from "react";
import { useTranslation } from "react-i18next";

const RETRY_MS = 5000;

/** Stands in for the conversations while they cannot be read. The service may
 *  still be starting, so the list keeps trying on its own. */
export function SessionsNotLoaded({ onReload }: { onReload?: () => Promise<void> }) {
  const { t } = useTranslation();
  useEffect(() => {
    if (!onReload) return;
    const timer = setInterval(() => void onReload(), RETRY_MS);
    return () => clearInterval(timer);
  }, [onReload]);
  return (
    <div role="status" className="px-3 py-4 text-center text-[11px] leading-relaxed text-[var(--muted-foreground)]">
      <p>{t("Your conversations have not loaded yet. Trying again automatically.")}</p>
      {onReload ? (
        <button
          type="button"
          onClick={() => void onReload()}
          className="mt-1.5 rounded-md px-2 py-1 font-medium text-[var(--primary)] hover:bg-[var(--primary)]/10"
        >
          {t("Retry")}
        </button>
      ) : null}
    </div>
  );
}
