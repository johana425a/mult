"use client";

import { useEffect, useRef } from "react";
import { useSearchParams } from "next/navigation";
import { useTranslation } from "react-i18next";
import { consumePendingPrompt } from "@/lib/pending-prompt";
import {
  MASTERY_OPENING_SCOPE,
  masteryNextStepScope,
  masteryOpeningMessage,
  type MasteryMode,
} from "@/lib/mastery-mode";

/**
 * Keep the opening pending until the route's session can accept a turn.
 *
 * `openingMode` is the mode that the page was opened in to begin something new.
 * Only that one is opened with a sentence said for the learner. A mode chosen
 * above the transcript sends nothing: the page offers ways to begin.
 */
export function useMasteryOpening({
  pathId,
  topicReady,
  hasMessages,
  sessionLoading,
  sessionError,
  sessionMode,
  openingMode,
  isStreaming,
  submit,
  sessionKey,
  hasMaterials,
}: {
  pathId: string;
  topicReady: boolean;
  hasMessages: boolean;
  sessionLoading: boolean;
  sessionError: string | null;
  sessionMode: MasteryMode;
  openingMode: MasteryMode | null;
  isStreaming: boolean;
  submit: (content: string) => boolean;
  sessionKey?: string;
  hasMaterials?: boolean;
}) {
  const { t } = useTranslation();
  const searchParams = useSearchParams();
  const routeObjective = (searchParams.get("objective_name") || "").trim();
  const openingSentRef = useRef("");
  const openingKey = sessionKey || pathId;
  useEffect(() => {
    if (!topicReady || sessionLoading || sessionError || isStreaming) return;
    if (hasMessages) {
      // "Start the chapter test" used to open the old conversation and stop
      // there. The step the learner pressed is said for them, once.
      const step = consumePendingPrompt(masteryNextStepScope(openingKey)).trim();
      if (step) submit(step);
      return;
    }
    if (openingSentRef.current === openingKey) return;
    const opening =
      consumePendingPrompt(MASTERY_OPENING_SCOPE).trim() ||
      (openingMode === sessionMode
        ? masteryOpeningMessage(sessionMode, t, { hasMaterials, objective: routeObjective })
        : "");
    // Study mode has no automatic opening. Latch only after submitting.
    if (opening && submit(opening)) openingSentRef.current = openingKey;
  }, [
    hasMaterials,
    hasMessages,
    pathId,
    openingKey,
    sessionError,
    sessionLoading,
    sessionMode,
    openingMode,
    isStreaming,
    submit,
    t,
    topicReady,
    routeObjective,
  ]);
}
