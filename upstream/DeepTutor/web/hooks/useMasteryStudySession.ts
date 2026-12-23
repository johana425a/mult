"use client";

import { masterySessionRoute as existingMasterySessionRoute } from "@/lib/learning-routes";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { LearnerFacingError, learnerErrorText } from "@/lib/learner-failure";

import {
  useChatStateAdapter,
  type SessionConfiguration,
} from "@/features/chat/ChatStateAdapter";
import { MASTERY_CAPABILITY_VALUE } from "@/features/capabilities/presentation";
import { useMasteryPathActivity } from "@/hooks/useMasteryPathActivity";
import {
  fetchMasteryTopic,
  fetchMasteryTopicSessions,
  type MasteryTopic,
} from "@/lib/learning-api";
import {
  isMasteryDraftSessionReady,
  isMasteryDraftSendReady,
  type MasteryDraftRouteGuard,
} from "@/lib/mastery-study-route";
import { courseSessionConfiguration } from "@/lib/course-session-scope";
import { sessionRoute } from "@/lib/mastery-session";
import type { MasteryMode } from "@/lib/mastery-mode";
import { MASTERY_WORKSPACE_MODE } from "@/lib/workspace-mode";
import { activeWorkspaceId } from "@/lib/workspace-scope";

/** How long to wait before reading the map again after a failed read. */
const TOPIC_RETRY_DELAYS_MS = [600, 2000, 6000];

/**
 * Resolves which topic and which chat session a study route is showing.
 *
 * Route → session is a small state machine: a bare `/sessions` route opens a
 * draft and rewrites the URL once the session exists, while a route that
 * names a session must first prove that session belongs to this topic. Both
 * paths key their bookkeeping on the route so a fast topic switch can never
 * apply a stale answer to the wrong screen.
 */
export function useMasteryStudySession(
  pathId: string,
  routeSessionId?: string,
  courseId = "",
  /**
   * What a conversation opened on this route is for. Only meaningful for a
   * new one: an existing conversation's kind was decided when it was opened
   * and is read back from the server, because letting a URL restate it would
   * let a link hand a session tools its kind withholds.
   */
  requestedMode: MasteryMode = "study",
) {
  const router = useRouter();
  const { t, i18n } = useTranslation();
  const {
    state,
    newSession,
    configureSession,
    loadSession,
    showCachedSession,
  } = useChatStateAdapter();

  const [topic, setTopic] = useState<MasteryTopic | null>(null);
  const controlMode: "study" | "review" =
    ((state.masterySessionMode as MasteryMode | null) || requestedMode) === "review"
      ? "review"
      : "study";
  const [topicError, setTopicError] = useState<string | null>(null);
  const currentRouteKey = `${pathId}:${routeSessionId || "new"}`;
  const [sessionResolution, setSessionResolution] = useState<{
    routeKey: string;
    error: string | null;
  } | null>(null);
  const [draftBinding, setDraftBinding] = useState<{
    routeKey: string;
    draftKey: string;
    previousSessionId: string | null;
  } | null>(null);
  const initializedRouteRef = useRef("");
  const sessionLoadRef = useRef<AbortController | null>(null);
  const draftRouteGuardRef = useRef<MasteryDraftRouteGuard | null>(null);
  const activity = useMasteryPathActivity(pathId || null);

  useEffect(() => {
    let active = true;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reset the route-owned request state before fetching.
    setTopicError(null);
    const topicMode = controlMode;
    let retry: ReturnType<typeof setTimeout> | undefined;
    const load = (attempt: number) => {
      void fetchMasteryTopic(pathId, { cache: "no-store" }, topicMode)
        .then((result) => {
          if (!active) return;
          setTopic(result);
          setTopicError(null);
        })
        .catch(() => {
          if (!active) return;
          // Never show the transport's text (HTTP details, English logs).
          setTopicError(t("The learning map could not be loaded"));
          // An open course keeps the map it has, and nothing else asks for
          // this revision again: one failed read would leave the learner in
          // front of a chapter that is already over.
          const delay = TOPIC_RETRY_DELAYS_MS[attempt];
          if (delay === undefined) return;
          retry = setTimeout(() => load(attempt + 1), delay);
        });
    };
    load(0);
    return () => {
      active = false;
      clearTimeout(retry);
    };
  }, [activity.revision, controlMode, pathId, t]);

  // A turn that just ended is the moment the map is most likely to have moved:
  // grading an answer and recording an assessment both happen inside one. The
  // socket normally says so first — but it is the only thing that does, and it
  // is the part most likely to be missing, since a reverse proxy that will not
  // upgrade WebSockets fails silently. Without this the rail then sits frozen
  // until the learner happens to switch windows and come back, which is the
  // one thing someone working through a question never does.
  const wasStreamingRef = useRef(false);
  const refreshActivity = activity.refresh;
  useEffect(() => {
    const streaming = state.isStreaming;
    if (wasStreamingRef.current && !streaming) refreshActivity();
    wasStreamingRef.current = streaming;
  }, [refreshActivity, state.isStreaming]);

  const knowledgeBases = useMemo(
    () =>
      topic?.sources
        .filter(
          (source) =>
            source.kind === "knowledge_base" &&
            source.available &&
            source.source_id,
        )
        .map((source) => source.source_id) ?? [],
    [topic],
  );
  const sessionConfiguration = useMemo<SessionConfiguration>(
    () => ({
      workspaceMode: MASTERY_WORKSPACE_MODE,
      // Sent only when opening a new conversation; a route that names an
      // existing one leaves the stored kind alone (see the parameter's note).
      ...(routeSessionId ? {} : { masterySessionMode: requestedMode }),
      // The study screen runs one action: the tutor loop. Stated here, at the
      // session's source of truth, rather than only asserted by the composer —
      // otherwise every configuration pass would reset it to chat and the
      // composer would set it back, once per render.
      capability: MASTERY_CAPABILITY_VALUE,
      masteryPathId: pathId,
      knowledgeBases,
    }),
    [knowledgeBases, pathId, requestedMode, routeSessionId],
  );

  // Only leaving the route cancels its load. A refreshed learning map must
  // not reload the conversation while a turn is streaming (#1392).
  useEffect(
    () => () => {
      sessionLoadRef.current?.abort();
      initializedRouteRef.current = "";
    },
    [currentRouteKey],
  );

  useEffect(() => {
    if (topic?.path_id !== pathId) return;
    const routeKey = currentRouteKey;
    if (initializedRouteRef.current === routeKey) return;
    initializedRouteRef.current = routeKey;

    if (!routeSessionId) {
      draftRouteGuardRef.current = {
        routeKey,
        previousSessionId: state.sessionId,
      };
      const draftKey = newSession(
        courseSessionConfiguration(sessionConfiguration, courseId),
      );
      // eslint-disable-next-line react-hooks/set-state-in-effect -- record the draft created for this route.
      setDraftBinding({
        routeKey,
        draftKey,
        previousSessionId: state.sessionId,
      });
      return;
    }

    draftRouteGuardRef.current = null;
    const controller = new AbortController();
    sessionLoadRef.current = controller;

    const workspaceId =
      new URLSearchParams(window.location.search).get("dt_workspace") ||
      undefined;
    void fetchMasteryTopicSessions(pathId, { cache: "no-store" }, workspaceId)
      .then((topicSessions) => {
        if (controller.signal.aborted) return;
        if (
          !topicSessions.some(
            (candidate) => candidate.session_id === routeSessionId,
          )
        ) {
          throw new LearnerFacingError(
            t(
              "This session belongs to a different topic. Open a session from this topic instead.",
            ),
          );
        }
        const cached = showCachedSession(routeSessionId);
        if (cached) {
          configureSession(
            courseSessionConfiguration(sessionConfiguration, courseId),
            routeSessionId,
          );
        }
        return loadSession(routeSessionId, {
          signal: controller.signal,
          revalidate: Boolean(cached),
        });
      })
      .then(() => {
        if (controller.signal.aborted) return;
        configureSession(
          courseSessionConfiguration(sessionConfiguration, courseId),
          routeSessionId,
        );
        setSessionResolution({ routeKey, error: null });
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        setSessionResolution({
          routeKey,
          error: learnerErrorText(reason, "session_open", i18n?.language),
        });
      });
  }, [
    courseId,
    configureSession,
    currentRouteKey,
    loadSession,
    newSession,
    pathId,
    routeSessionId,
    sessionConfiguration,
    showCachedSession,
    state.sessionId,
    t,
    topic,
  ]);

  // When the first turn binds, the adapter moves the selected draft to its
  // server ID (BIND_SERVER_SESSION): same conversation, new key. Follow that
  // one move so the route below still recognises the draft it created; a
  // key that was never this unbound draft is not followed.
  const draftFollowRef = useRef<{ draftKey: string; key: string } | null>(null);
  const lastSelectionRef = useRef<{ key: string; sessionId: string | null } | null>(null);
  const draftKey = draftBinding?.draftKey ?? null;
  useEffect(() => {
    const previous = lastSelectionRef.current;
    lastSelectionRef.current = { key: state.sessionKey, sessionId: state.sessionId };
    if (!draftKey) {
      draftFollowRef.current = null;
      return;
    }
    if (state.sessionKey === draftKey) {
      draftFollowRef.current = { draftKey, key: draftKey };
      return;
    }
    const followed = draftFollowRef.current;
    if (
      followed?.draftKey === draftKey &&
      previous?.key === followed.key &&
      !previous.sessionId &&
      state.sessionId &&
      state.sessionKey === state.sessionId
    ) {
      draftFollowRef.current = { draftKey, key: state.sessionKey };
    }
  }, [draftKey, state.sessionId, state.sessionKey]);

  useEffect(() => {
    const newSessionId = state.sessionId;
    const followed = draftFollowRef.current;
    if (
      routeSessionId ||
      !newSessionId ||
      !draftBinding ||
      draftBinding.routeKey !== currentRouteKey ||
      followed?.draftKey !== draftBinding.draftKey ||
      state.sessionKey !== followed.key ||
      !isMasteryDraftSessionReady({
        guard: draftRouteGuardRef.current,
        routeKey: currentRouteKey,
        sessionId: newSessionId,
        masteryPathId: state.masteryPathId,
        pathId,
      })
    )
      return;
    const destination = new URL(existingMasterySessionRoute(pathId, newSessionId), window.location.href);
    if (courseId) destination.searchParams.set("course", courseId);
    router.replace(
      `${destination.pathname}${destination.search}`,
      { scroll: false },
    );
  }, [
    currentRouteKey,
    courseId,
    draftBinding,
    pathId,
    routeSessionId,
    router,
    state.masteryPathId,
    state.sessionId,
    state.sessionKey,
  ]);

  // The learner asked, in the conversation, for another course or for none, and
  // the tutor moved the conversation (``mastery_switch``, ``mastery_leave``).
  // This page belongs to the old course, so it follows once the turn is over.
  const opened = sessionResolution?.routeKey === currentRouteKey && !sessionResolution.error;
  useEffect(() => {
    const sessionId = state.sessionId;
    const movedTo = state.masteryPathId;
    if (
      !opened ||
      !sessionId ||
      sessionId !== routeSessionId ||
      state.isStreaming ||
      state.workspaceMode !== MASTERY_WORKSPACE_MODE ||
      !movedTo ||
      movedTo === pathId
    )
      return;
    router.replace(
      sessionRoute({
        session_id: sessionId,
        preferences: {
          workspace_mode: MASTERY_WORKSPACE_MODE,
          workspace_id: activeWorkspaceId(),
          // A conversation that left its course is on a path of its own name,
          // which has no study page.
          mastery_path_id: movedTo === sessionId ? "" : movedTo,
        },
      }),
      { scroll: false },
    );
  }, [
    opened,
    pathId,
    routeSessionId,
    router,
    state.isStreaming,
    state.masteryPathId,
    state.sessionId,
    state.workspaceMode,
  ]);

  const sessionError =
    sessionResolution?.routeKey === currentRouteKey
      ? sessionResolution.error
      : null;
  const bindingMatches =
    topic?.path_id === pathId &&
    state.workspaceMode === MASTERY_WORKSPACE_MODE &&
    state.masteryPathId === pathId;
  const sessionLoading = routeSessionId
    ? sessionResolution?.routeKey !== currentRouteKey ||
      (!sessionError && (!bindingMatches || state.sessionId !== routeSessionId))
    : !bindingMatches ||
      !(
        isMasteryDraftSendReady({
          binding: draftBinding,
          routeKey: currentRouteKey,
          sessionKey: state.sessionKey,
          workspaceMode: state.workspaceMode,
          masteryPathId: state.masteryPathId,
          pathId,
          masterySessionMode: state.masterySessionMode,
          requestedMode,
        }) ||
        isMasteryDraftSessionReady({
          guard: draftBinding,
          routeKey: currentRouteKey,
          sessionId: state.sessionId,
          masteryPathId: state.masteryPathId,
          pathId,
        })
      );

  // The kind actually in force: what the server remembers for an existing
  // conversation, and what this route asked for while a new one is still
  // being created.
  const sessionMode: MasteryMode =
    (state.masterySessionMode as MasteryMode | null) || requestedMode;

  return {
    topic,
    topicError,
    knowledgeBases,
    sessionError,
    sessionLoading,
    sessionMode,
  };
}
