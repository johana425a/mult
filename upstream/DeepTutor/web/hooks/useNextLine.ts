import { useEffect, useMemo, useState } from "react";
import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import { buildVisiblePath } from "@/lib/message-branches";
import { fetchSessionAskHint } from "@/lib/session-api";

/**
 * A line the learner might type next, written by the task model against the
 * conversation's own tail, or "". General prediction, not a question to ask,
 * unlike the hints of the course and reading composers.
 *
 * It belongs to the saved reply at the end of the visible branch (ADR 0070):
 * another conversation or branch never shows this one's guess. An empty
 * conversation has StarterSuggestions instead.
 */
export function useNextLine({
  sessionId,
  messages,
  selectedBranches,
  isStreaming,
}: {
  sessionId: string | null;
  messages: MessageItem[];
  selectedBranches: Record<string, number> | undefined;
  isStreaming: boolean;
}): string {
  const [line, setLine] = useState<{ text: string; session: string; leaf: string } | null>(null);
  const [leaf, size] = useMemo(() => {
    if (isStreaming || !messages.length || !sessionId) return [null, 0];
    const path = buildVisiblePath(messages, selectedBranches).messages;
    const last = path[path.length - 1];
    return last?.role === "assistant" && last.id != null && last.id > 0
      ? [String(last.id), last.content.length] : [null, 0];
  }, [isStreaming, messages, selectedBranches, sessionId]);

  useEffect(() => {
    if (!leaf || !sessionId) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      void fetchSessionAskHint(sessionId, {
        headers: { "X-DeepSteam-Hint-Leaf": leaf },
      }).then((text) => {
        if (!cancelled) setLine({ text, session: sessionId, leaf });
      });
    }, 280);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // `size`: a correction put below the answer (ADR 0098) can make the line
    // wrong. For an answer the server has not changed it repeats its last line.
  }, [leaf, size, sessionId, messages.length]);

  return leaf && line?.session === sessionId && line.leaf === leaf ? line.text : "";
}
