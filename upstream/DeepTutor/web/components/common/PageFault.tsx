"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { reloadByItself, reportFault, retryPage } from "@/lib/page-fault";
import { isMissingScript } from "@/lib/script-loading";

/**
 * Takes the place of a page that cannot be drawn (ADR 0066). It stands inside
 * the layout of its route group, so the sidebar stays and leads elsewhere.
 */
export default function PageFault({ error, reset }: { error: Error; reset: () => void }) {
  const { t } = useTranslation();
  // A missing script needs no question: the page is simply loaded again.
  const [reloading, setReloading] = useState(() => isMissingScript(error));

  useEffect(() => {
    reportFault("page", error);
    if (!isMissingScript(error)) return;
    void reloadByItself().then(started => {
      if (!started) setReloading(false);
    });
  }, [error]);

  if (reloading) {
    return (
      <Page>
        <p role="status" className="text-sm text-[var(--muted-foreground)]">
          {t("Loading the page again…")}
        </p>
      </Page>
    );
  }
  return (
    <Page>
      <h1 className="font-serif text-2xl text-[var(--foreground)]">
        {t("This page could not be shown.")}
      </h1>
      <p className="max-w-md text-sm text-[var(--muted-foreground)]">
        {t("Your chats and learning records are not affected.")}
      </p>
      <div className="flex flex-wrap justify-center gap-3">
        <button
          type="button"
          onClick={() => void retryPage(error, reset)}
          className="rounded-lg bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)]"
        >
          {t("Try again")}
        </button>
        {/* A full load, so that nothing of the broken page is carried over. */}
        <button
          type="button"
          onClick={() => window.location.assign("/chat")}
          className="rounded-lg border border-[var(--border)] px-4 py-2 text-sm text-[var(--foreground)] hover:bg-[var(--muted)]/50"
        >
          {t("Back to home")}
        </button>
      </div>
    </Page>
  );
}

function Page({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-full min-h-[60vh] flex-col items-center justify-center gap-4 px-6 text-center">
      {children}
    </div>
  );
}
