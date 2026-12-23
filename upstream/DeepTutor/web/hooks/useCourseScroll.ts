"use client";

import {
  type KeyboardEvent,
  type PointerEvent,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
} from "react";

const GAP = 12;
/** How long a verdict stays in view after the reply that follows it has ended. */
const READ_VERDICT_MS = 1600;
/**
 * Formulas, pictures and the bar above the input still change the height after
 * the text is there. A long lesson opened at a place that was right too early.
 */
const SETTLE_MS = 250;
const SETTLE_STEPS = 16;

const MESSAGE = "[data-chat-message-role]";
const VERDICT = '[data-mastery-grade-card="true"]';

interface CourseScrollOptions {
  sessionId: string | null;
  /** False while the transcript is not on the page yet. */
  ready: boolean;
  isStreaming: boolean;
  messageCount: number;
  lastMessageContent?: string;
  lastEventCount?: number;
}

function lastMessage(container: HTMLElement): HTMLElement | null {
  const messages = container.querySelectorAll<HTMLElement>(MESSAGE);
  return messages[messages.length - 1] ?? null;
}

/** Verdicts on earlier messages; one inside the running reply is read with it. */
function verdicts(container: HTMLElement): HTMLElement[] {
  const reply = lastMessage(container);
  return Array.from(container.querySelectorAll<HTMLElement>(VERDICT)).filter(
    (card) => !reply?.contains(card),
  );
}

function topOf(container: HTMLElement, element: HTMLElement): number {
  return (
    element.getBoundingClientRect().top -
    container.getBoundingClientRect().top +
    container.scrollTop -
    GAP
  );
}

/**
 * Where a course puts its transcript. The cards never scroll (ADR 0004).
 *
 *  - A session opens at the start of its newest reply.
 *  - A turn starts at what the learner sent. The view then moves down with the
 *    reply until its first line is at the top, and stays there to be read.
 *  - The verdict on the answer just given is shown while the reply is written.
 *
 * As soon as the learner scrolls, the rest of the turn leaves the view alone.
 * A click or a key in the transcript ends the settling: what it unfolds must not
 * move.
 */
export function useCourseScroll({
  sessionId,
  ready,
  isStreaming,
  messageCount,
  lastMessageContent,
  lastEventCount,
}: CourseScrollOptions) {
  const containerRef = useRef<HTMLDivElement>(null);
  const movedRef = useRef(false);
  const verdictShownRef = useRef(false);
  const knownVerdictsRef = useRef(0);
  const placedRef = useRef<{ sessionId: string | null; count: number; streaming: boolean } | null>(null);
  const timerRef = useRef(0);

  const showReply = useCallback(() => {
    const container = containerRef.current;
    const message = container && lastMessage(container);
    if (!container || !message || movedRef.current) return;
    container.scrollTop =
      message.dataset.chatMessageRole === "assistant"
        ? Math.max(0, topOf(container, message))
        : container.scrollHeight;
  }, []);

  const settle = useCallback(
    (delay: number) => {
      let left = SETTLE_STEPS;
      const step = () => {
        showReply();
        left -= 1;
        if (left > 0 && !movedRef.current) {
          timerRef.current = window.setTimeout(step, SETTLE_MS);
        }
      };
      timerRef.current = window.setTimeout(step, delay);
    },
    [showReply],
  );

  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!ready || !container || !messageCount) {
      placedRef.current = null;
      return;
    }
    const placed = placedRef.current;
    placedRef.current = { sessionId, count: messageCount, streaming: isStreaming };
    const began = isStreaming && !placed?.streaming;
    const ended = !isStreaming && Boolean(placed?.streaming);
    const opened = placed === null || (placed.sessionId !== sessionId && !isStreaming);
    if (!isStreaming && !ended && !opened && placed.count === messageCount) return;

    window.clearTimeout(timerRef.current);
    if (began || opened) {
      movedRef.current = false;
      verdictShownRef.current = false;
      knownVerdictsRef.current = verdicts(container).length;
    }
    if (isStreaming) {
      if (verdictShownRef.current || movedRef.current) return;
      const cards = verdicts(container);
      if (cards.length > knownVerdictsRef.current) {
        verdictShownRef.current = true;
        const card = cards[cards.length - 1];
        const top = topOf(container, card);
        // The verdict is the last thing on its card.
        const end = top + card.offsetHeight + 2 * GAP - container.clientHeight;
        container.scrollTop = Math.max(0, top, end);
        return;
      }
      showReply();
      return;
    }
    if (!verdictShownRef.current) showReply();
    settle(verdictShownRef.current ? READ_VERDICT_MS : SETTLE_MS);
    verdictShownRef.current = false;
  }, [
    isStreaming,
    lastEventCount,
    lastMessageContent,
    messageCount,
    ready,
    sessionId,
    settle,
    showReply,
  ]);

  useEffect(() => () => window.clearTimeout(timerRef.current), []);

  /** The learner chose the position, by hand or with a button. */
  const release = useCallback(() => {
    movedRef.current = true;
  }, []);

  const scrollToEnd = useCallback(() => {
    release();
    const container = containerRef.current;
    if (container) container.scrollTop = container.scrollHeight;
  }, [release]);

  const scrollHandlers = useMemo(
    () => ({
      onWheel: release,
      onTouchMove: release,
      onKeyDown: (event: KeyboardEvent<HTMLElement>) => {
        window.clearTimeout(timerRef.current);
        const field = (event.target as HTMLElement).closest("input, textarea, [contenteditable]");
        if (!field && /^(Arrow(Up|Down)|Page(Up|Down)|Home|End| )$/.test(event.key)) release();
      },
      // Only the scrollbar belongs to the container itself.
      onPointerDown: (event: PointerEvent<HTMLElement>) => {
        window.clearTimeout(timerRef.current);
        if (event.target === event.currentTarget) release();
      },
    }),
    [release],
  );

  return { containerRef, release, scrollToEnd, scrollHandlers };
}
