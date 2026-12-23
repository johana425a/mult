"use client";

import { useCallback } from "react";

import {
  type MessageRequestSnapshot,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import type { OutlineItem } from "@/lib/research-types";

/**
 * Resume Deep Research after its editable outline, on any chat surface.
 *
 * The report is written with everything the first message came with, so its
 * whole request is sent again. Only the topic and the outline are new.
 */
export function useResearchOutlineContinuation() {
  const { sendMessage } = useChatStateAdapter();
  return useCallback(
    (
      outline: OutlineItem[],
      topic: string,
      originalConfig?: Record<string, unknown> | null,
      originalSnapshot?: MessageRequestSnapshot | null,
    ) => {
      const config = { ...originalConfig, confirmed_outline: outline };
      return sendMessage(topic, [], config, undefined, undefined, {
        displayUserMessage: false,
        persistUserMessage: false,
        requestSnapshotOverride: originalSnapshot
          ? { ...originalSnapshot, content: topic, capability: "deep_research", config }
          : undefined,
      });
    },
    [sendMessage],
  );
}
