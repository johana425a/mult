import { useEffect, useRef } from "react";

import { sessionRoute } from "@/lib/mastery-session";
import { getSession } from "@/lib/session-api";

/**
 * Sends a conversation that was opened in Chat to the page it belongs to.
 *
 * The question bank, notebooks and memory link to a conversation by its id
 * alone. One that was held in a course, the reader or the video page has its
 * outline, document and answer cards there, and a message sent from Chat
 * leaves that mode. Asked once, when the page opens the conversation, so
 * nothing moves while the learner is writing.
 */
export function useOwnSurface({
  sessionId,
  loaded,
  ownsSurface,
  replace,
}: {
  sessionId: string | null | undefined;
  loaded: boolean;
  ownsSurface: boolean;
  replace: (route: string, options: { scroll: boolean }) => void;
}): void {
  const opened = useRef<string | null>(null);
  useEffect(() => {
    if (!sessionId || !loaded || opened.current === sessionId) return;
    opened.current = sessionId;
    if (!ownsSurface) return;
    getSession(sessionId)
      .then((session) => {
        const route = sessionRoute(session);
        if (opened.current === sessionId && !route.startsWith("/chat/")) {
          replace(route, { scroll: false });
        }
      })
      .catch(() => undefined); // The conversation stays readable in Chat.
  }, [sessionId, loaded, ownsSurface, replace]);
  // A late answer must not pull the learner back to a page they left.
  useEffect(
    () => () => {
      opened.current = null;
    },
    [],
  );
}
