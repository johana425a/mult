export interface MasteryDraftRouteGuard {
  routeKey: string;
  previousSessionId: string | null;
}

/**
 * A draft route starts while UnifiedChatContext may still expose the session
 * that was visible on the previous page. Only promote the URL after the
 * backend has bound a different session to this draft.
 */
export function isMasteryDraftSessionReady({
  guard,
  routeKey,
  sessionId,
  masteryPathId,
  pathId,
}: {
  guard: MasteryDraftRouteGuard | null;
  routeKey: string;
  sessionId: string | null;
  masteryPathId: string | null;
  pathId: string;
}): boolean {
  return Boolean(
    guard &&
    guard.routeKey === routeKey &&
    sessionId &&
    sessionId !== guard.previousSessionId &&
    masteryPathId === pathId,
  );
}

/**
 * Sending the first turn requires a committed local draft, not a server ID.
 *
 * The mode is not compared with the one the page was opened in: that one only
 * starts the draft, and the learner may change it before the first message. As
 * long as the two had to agree, the page waited for ever for a conversation
 * that nobody was opening.
 */
export function isMasteryDraftSendReady(input: {
  binding: { routeKey: string; draftKey: string } | null;
  routeKey: string;
  sessionKey: string;
  workspaceMode: string | null;
  masteryPathId: string | null;
  pathId: string;
  masterySessionMode: string | null;
}): boolean {
  return Boolean(
    input.binding &&
    input.binding.routeKey === input.routeKey &&
    input.binding.draftKey === input.sessionKey &&
    input.workspaceMode === "mastery_path" &&
    input.masteryPathId === input.pathId &&
    input.masterySessionMode,
  );
}
