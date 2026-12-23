"use client";

import { useEffect } from "react";
import { readStoredLanguage } from "@/context/app-shell-storage";
import { reloadByItself, reportFault } from "@/lib/page-fault";
import { isMissingScript } from "@/lib/script-loading";
import { initializeTheme } from "@/lib/theme";
import "./globals.css";
import "./deepsteam-theme.css";

// The translations load inside the layout that has just failed, so the last
// page brings its own words.
const WORDS = {
  en: {
    title: "DeepSteam could not be shown.",
    detail: "Your chats and learning records are not affected.",
    reload: "Load the page again",
  },
  zh: {
    title: "DeepSteam 没能显示出来。",
    detail: "你的对话和学习记录不受影响。",
    reload: "重新载入",
  },
};

/** Stands in for the whole window when the outermost layout fails (ADR 0066). */
export default function GlobalError({ error }: { error: Error }) {
  const language = readStoredLanguage() === "zh" ? "zh" : "en";
  const words = WORDS[language];

  useEffect(() => {
    initializeTheme();
    reportFault("window", error);
    if (isMissingScript(error)) void reloadByItself();
  }, [error]);

  return (
    <html lang={language}>
      <body className="bg-[var(--background)] font-sans text-[var(--foreground)]">
        <main className="flex min-h-dvh flex-col items-center justify-center gap-4 px-6 text-center">
          <h1 className="font-serif text-2xl">{words.title}</h1>
          <p className="max-w-md text-sm text-[var(--muted-foreground)]">{words.detail}</p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="rounded-lg bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)]"
          >
            {words.reload}
          </button>
        </main>
      </body>
    </html>
  );
}
