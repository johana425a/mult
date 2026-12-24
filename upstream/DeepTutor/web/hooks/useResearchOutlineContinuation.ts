"use client";

import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import {
  type MessageRequestSnapshot,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { notify } from "@/lib/notifications";
import type { OutlineItem } from "@/lib/research-types";

/**
 * Resume Deep Research after its editable outline, on any chat surface.
 *
 * The report is written with everything the first message came with, so its
 * whole request is sent again. Only the topic and the outline are new.
 *
 * Resolves to false when the report was not started.
 */
export function useResearchOutlineContinuation() {
  const { t } = useTranslation();
  const { sendMessage, state } = useChatStateAdapter();
  const answering = state.isStreaming;
  return useCallback(
    async (
      outline: OutlineItem[],
      topic: string,
      originalConfig?: Record<string, unknown> | null,
      originalSnapshot?: MessageRequestSnapshot | null,
    ): Promise<boolean> => {
      if (answering) {
        // The page holds one answer that is being written. A second one would
        // take its place, and the first would be gone until a reload.
        notify(t("An answer is still being written. Wait for it or press Stop, then start the research. Your outline is kept."));
        return false;
      }
      const config = { ...originalConfig, confirmed_outline: outline };
      const sent = await sendMessage(topic, [], config, undefined, undefined, {
        displayUserMessage: false,
        persistUserMessage: false,
        requestSnapshotOverride: originalSnapshot
          ? { ...originalSnapshot, content: topic, capability: "deep_research", config }
          : undefined,
      });
      return sent !== false;
    },
    [answering, sendMessage, t],
  );
}
