"use client";

import { useEffect, useState } from "react";

import { fetchReadingAskHint } from "@/lib/reading-workspace-api";

/** How long a page has to stay open before a question about it is written. */
export const HINT_PAUSE_MS = 2000;

/**
 * One question the learner could ask here, written by the task model against
 * this material, this page and the last exchange. Every failure is an empty
 * string, so nothing on screen ever waits for it.
 *
 * Each one is a paid request. It is asked for once the reader has stayed on a
 * page, not for the pages leafed through, and not while the model writes the
 * answer it would compete with.
 */
export function useReadingAskHint({
  workspaceId, materialId, sessionId, locator, quote, messageCount, paused,
}: {
  workspaceId: string;
  materialId: string;
  sessionId: string;
  locator: number;
  /** The passage the learner has marked. */
  quote: string;
  /** The conversation moved on: another question becomes worth offering. */
  messageCount: number;
  paused: boolean;
}): string {
  const place = JSON.stringify([workspaceId, materialId, sessionId, locator, quote, messageCount]);
  const [offered, setOffered] = useState({ place: "", text: "" });
  useEffect(() => {
    if (paused) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void fetchReadingAskHint(
        workspaceId,
        { sessionId, locator, selection: quote },
        { signal: controller.signal },
      ).then((text) => {
        if (!controller.signal.aborted) setOffered({ place, text });
      });
    }, HINT_PAUSE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [locator, paused, place, quote, sessionId, workspaceId]);
  // A question about another page or another document is not offered here.
  return offered.place === place ? offered.text : "";
}
