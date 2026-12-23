import { useLayoutEffect } from "react";
import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import { hasPendingAskUser, hasPendingUserCard } from "@/lib/ask-user-state";
import { buildVisiblePath } from "@/lib/message-branches";

/**
 * A conversation that left its course goes on as an ordinary chat (ADR 0070).
 *
 * The server still names the study mode of its last turn, so the next message
 * sent from the chat page would run as a lesson again. Nothing changes while a
 * turn runs or while the visible branch still has a card to answer. One that
 * still has a course opens on its own page (`useOwnSurface`).
 */
export function useReturnToChat({
  opened,
  studying,
  isStreaming,
  messages,
  selectedBranches,
  returnToChat,
}: {
  /** The conversation of this page is loaded. */
  opened: boolean;
  studying: boolean;
  isStreaming: boolean;
  messages: MessageItem[];
  selectedBranches: Record<string, number> | undefined;
  returnToChat: () => void;
}): void {
  useLayoutEffect(() => {
    if (!opened || !studying || isStreaming) return;
    const settled = (events?: Array<{ type?: string }>) =>
      Boolean(events?.some((event) => event.type === "done"));
    const waiting = (events: MessageItem["events"]) =>
      hasPendingUserCard(events) || hasPendingAskUser(events);
    const path = buildVisiblePath(messages, selectedBranches).messages;
    const leaf = path[path.length - 1];
    const newest = messages[messages.length - 1];
    // A card on the newest message blocks this unless that message finished on
    // a branch other than the visible one.
    const cardIsElsewhere =
      newest?.id != null &&
      leaf?.id != null &&
      newest.id !== leaf.id &&
      newest.role === "assistant" &&
      settled(newest.events);
    if (waiting(newest?.events) && !cardIsElsewhere) return;
    if (
      leaf &&
      (leaf.role !== "assistant" ||
        waiting(leaf.events) ||
        (leaf.trace?.turn_id && !leaf.trace.ended_at && !settled(leaf.events)))
    )
      return;
    returnToChat();
  }, [isStreaming, messages, opened, returnToChat, selectedBranches, studying]);
}
