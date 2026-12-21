"use client";

import { scopedUrl } from "@/lib/workspace-scope";
import { MASTERY_HOME, masterySessionsRoute, masteryTopicRoute } from "@/lib/learning-routes";

import { browserStorage } from "@/shared/storage";
import Tooltip from "@/shared/ui/Tooltip";

import dynamic from "next/dynamic";
import Link from "next/link";
import {
  ArrowLeft,
  ArrowRight,
  BookmarkPlus,
  Compass,
  Flag,
  Loader2,
  Map as MapIcon,
  MessageCircle,
  PanelRight,
  Sparkles,
} from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { learnerErrorText } from "@/lib/learner-failure";

import { ChatMessageList } from "@/features/chat/messages";
import { ModuleSummaryCard } from "@/components/space/learning/ModuleSummaryCard";
import { ChatViewerBridges } from "@/components/chat/home/ChatViewerBridges";
import { buildSessionActivity } from "@/components/chat/home/SessionActivityPanel";
import { TurnNavigator } from "@/components/chat/home/TurnNavigator";
import SessionViewerPanel, {
  type SessionViewerPanelHandle,
} from "@/components/chat/home/LazySessionViewerPanel";
import {
  type MessageAttachment,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { useChatAutoScroll } from "@/hooks/useChatAutoScroll";
import { useMasteryOpening } from "@/hooks/useMasteryOpening";
import { useMasteryStudySession } from "@/hooks/useMasteryStudySession";
import { useMeasuredHeight } from "@/hooks/useMeasuredHeight";
import { useResearchOutlineContinuation } from "@/hooks/useResearchOutlineContinuation";
import {
  fetchMasteryAskHint,
  fetchMasteryTopic,
  setMasterySessionMode as setMasterySessionMode_api,
  setMasterySessionContext,
  moduleSummaryAction,
  skipPendingQuestion,
  type MasteryTopic,
  type PendingQuestionView,
} from "@/lib/learning-api";
import { notify } from "@/lib/notifications";
import { copyText } from "@/lib/clipboard";
import { buildChatOutline, scrollToChatTurn } from "@/lib/chat-outline";
import { buildConversationNotebookSave } from "@/lib/conversation-notebook-save";
import {
  masterySessionRoute,
  MASTERY_OPENING_SCOPE,
  type MasteryMode,
} from "@/lib/mastery-mode";
import { setPendingPrompt } from "@/lib/pending-prompt";
import { workspaceActionNeedsConfiguration } from "@/lib/workspace-mode";

import { ActivityHeader } from "@/components/activity";

import { ModeSwitch } from "./ModeSwitch";
import { topicDisplayName, type Translate } from "./format";
import { LevelUpCelebration } from "./LevelUpCelebration";
import { MasteryComposer } from "./MasteryComposer";
import { ProgressRing } from "./ProgressRing";
import { StudyOutline } from "./StudyOutline";

const OUTLINE_STORAGE_KEY = "dt.mastery.outline";

/**
 * How each kind of session presents itself, and what it opens with.
 *
 * ``autoOpen`` is the message the screen sends on the learner's behalf. Only
 * the outline session has one, and it has one for a reason: arriving there is
 * not a choice the learner made from a menu — they pressed "design the outline
 * with the tutor" and were moved to a screen that, left alone, would sit empty
 * waiting for them to work out what to type. The work is already agreed; the
 * session should be doing it.
 */
const MODE_PRESENTATION: Record<
  MasteryMode,
  {
    /** One line under the header: what this mode is and is not. */
    noteKey: string;
    /** The empty conversation's heading and the line under it. */
    emptyTitleKey: string;
    emptyBodyKey: string;
  }
> = {
  outline: {
    noteKey: "Nothing is being taught yet — this mode agrees on what you will learn.",
    emptyTitleKey: "Design your outline",
    emptyBodyKey:
      "The tutor reads the materials you chose, asks what you already know, and proposes a route you can change.",
  },
  study: {
    noteKey: "",
    // Study's heading is the waypoint itself; these are only its body and
    // are never read for the title.
    emptyTitleKey: "",
    emptyBodyKey:
      "Your tutor adapts to your answers. Begin with a quick check, an intuitive explanation, or a challenge.",
  },
  review: {
    noteKey:
      "This mode re-tests what you have already learned. It will not teach anything new.",
    emptyTitleKey: "Go back over what you know",
    emptyBodyKey:
      "Review re-tests what you have already mastered. Due items come first, but you can revisit anything.",
  },
};

const SaveToNotebookModal = dynamic(
  () => import("@/components/notebook/SaveToNotebookModal"),
  { ssr: false },
);

/** Ways in, per mode. What "start" means is not the same in all three. */
const STARTERS: Record<
  MasteryMode,
  readonly { icon: typeof Compass; key: string }[]
> = {
  outline: [
    { icon: Compass, key: "Draft an outline from the materials I chose" },
    { icon: Sparkles, key: "Ask me a few things first, then propose an outline" },
    { icon: Flag, key: "I want to talk about how far I need to get" },
  ],
  study: [
    { icon: Compass, key: "Start with a quick check of what I already know" },
    { icon: Sparkles, key: "Teach me from intuition and one concrete example" },
    { icon: Flag, key: "Give me a challenging question right away" },
  ],
  review: [
    { icon: Compass, key: "Review what is due today" },
    { icon: Sparkles, key: "Go back over what I found hardest" },
    { icon: Flag, key: "Test me on everything I have mastered" },
  ],
};

/**
 * Where the tutor is. The id matters as much as the name: the outline
 * highlights by id, so two knowledge points that happen to share a name
 * can no longer both light up.
 */
function currentWaypoint(topic: MasteryTopic, fallback: string, t: Translate) {
  if (topic.control?.objective_name) {
    return {
      id: topic.control.objective_id,
      name: topic.control.objective_name,
    };
  }
  for (const region of topic.map.modules) {
    const point = region.knowledge_points.find(
      (item) => item.status !== "mastered",
    );
    if (point) return { id: point.id, name: point.name };
  }
  return {
    id: "",
    name: topic.map.complete ? t("All complete") : fallback,
  };
}

export function MasteryStudy({
  pathId,
  routeSessionId,
  courseId = "",
  requestedMode = "study",
}: {
  pathId: string;
  routeSessionId?: string;
  courseId?: string;
  /** What a conversation opened here is for; ignored for an existing one. */
  requestedMode?: MasteryMode;
}) {
  const { t, i18n } = useTranslation();
  const searchParams = useSearchParams();
  const {
    state,
    sendMessage,
    submitUserReply,
    regenerateLastMessage,
    resendLastMessage,
    deleteTurn,
    editMessage,
    switchBranch,
    loadMessageTrace,
    releaseMessageTrace,
    setMasterySessionMode,
  } = useChatStateAdapter();
  const confirmResearchOutline = useResearchOutlineContinuation();
  const {
    topic,
    topicError,
    knowledgeBases,
    sessionError,
    sessionLoading,
    sessionMode,
  } = useMasteryStudySession(
    pathId,
    routeSessionId,
    courseId,
    requestedMode,
  );
  const hasMessages = state.messages.length > 0;
  const prefillInputRef = useRef<((text: string) => void) | null>(null);
  const viewerPanelRef = useRef<SessionViewerPanelHandle | null>(null);

  // Attachment cards were rendered without a click handler here, so a
  // generated file or image in the transcript simply did nothing when
  // clicked. The viewer panel below is already mounted; this opens the
  // attachment in it, the same way chat does.
  const handlePreviewMessageAttachment = useCallback(
    (attachment: MessageAttachment) => {
      viewerPanelRef.current?.openFileTab(attachment);
    },
    [],
  );
  const [viewerOpen, setViewerOpen] = useState(false);
  const [summaryAck, setSummaryAck] = useState(false);
  const [reviewAck, setReviewAck] = useState(false);
  const reviewAckKey = `mastery-review-ack:${pathId}:${
    topic?.control?.summary?.projection?.stop_at ?? "default"
  }`;
  const ackReview = useCallback(() => {
    setReviewAck(true);
    try {
      window.localStorage.setItem(reviewAckKey, "1");
    } catch {
      // Best effort only.
    }
  }, [reviewAckKey]);
  useEffect(() => {
    if (topic?.control?.pending_action !== "ack_review") {
      setReviewAck(false);
      return;
    }
    try {
      setReviewAck(window.localStorage.getItem(reviewAckKey) === "1");
    } catch {
      setReviewAck(false);
    }
  }, [topic?.control?.pending_action, reviewAckKey]);
  useEffect(() => {
    const moduleId = topic?.module_summary?.module_id;
    if (!moduleId) {
      setSummaryAck(false);
      return;
    }
    try {
      setSummaryAck(
        window.localStorage.getItem(`mastery-summary-ack:${pathId}:${moduleId}`) === "1",
      );
    } catch {
      setSummaryAck(false);
    }
  }, [pathId, topic?.module_summary?.module_id]);
  const ackSummary = useCallback(() => {
    const moduleId = topic?.module_summary?.module_id;
    if (moduleId) {
      try {
        window.localStorage.setItem(`mastery-summary-ack:${pathId}:${moduleId}`, "1");
      } catch {
        // Best effort only.
      }
    }
    setSummaryAck(true);
  }, [pathId, topic?.module_summary?.module_id]);
  const [summaryBusy, setSummaryBusy] = useState(false);
  const [summaryError, setSummaryError] = useState("");
  const runSummaryAction = useCallback(
    async (action: "continue" | "review" | "done") => {
      const moduleId = topic?.module_summary?.module_id || "";
      if (!moduleId) return;
      setSummaryBusy(true);
      setSummaryError("");
      const workspaceId =
        typeof window === "undefined"
          ? ""
          : new URLSearchParams(window.location.search).get("dt_workspace") || "";
      try {
        await moduleSummaryAction(
          pathId,
          {
            action,
            module_id: moduleId,
            session_id: state.sessionId || undefined,
          },
          workspaceId,
        );
        ackSummary();
      } catch (error) {
        setSummaryError(learnerErrorText(error, "summary_action", i18n?.language));
      } finally {
        setSummaryBusy(false);
      }
    },
    [ackSummary, i18n?.language, pathId, state.sessionId, topic?.module_summary?.module_id],
  );
  const [showSaveModal, setShowSaveModal] = useState(false);
  const sessionActivity = buildSessionActivity(state.messages);
  /* ── Transcript scrolling ────────────────────────────────────────────
     Was a bare `scrollIntoView` keyed on message count — no notion of the
     user having scrolled away, so it yanked the view back to the bottom
     on every delta regardless. See ReadingCompanion for the same wiring. */
  const { ref: composerBoxRef, height: composerHeight } =
    useMeasuredHeight<HTMLDivElement>();
  const lastMessage = state.messages[state.messages.length - 1];
  const {
    containerRef: messagesContainerRef,
    endRef: messagesEndRef,
    shouldAutoScrollRef,
    scrollToBottom,
    handleScroll: handleMessagesScroll,
  } = useChatAutoScroll({
    hasMessages,
    isStreaming: state.isStreaming,
    composerHeight,
    messageCount: state.messages.length,
    lastMessageContent: lastMessage?.content,
    lastEventCount: lastMessage?.events?.length,
    autoFollow: false,
  });
  const chatOutline = useMemo(
    () => buildChatOutline(state.messages, state.selectedBranches),
    [state.messages, state.selectedBranches],
  );

  useEffect(() => {
    if (!hasMessages || state.isStreaming) return;
    const container = messagesContainerRef.current;
    if (!container) return;
    const timer = window.setTimeout(() => {
      const nodes = container.querySelectorAll(
        '[data-chat-message-role="assistant"]',
      );
      const last = nodes[nodes.length - 1] as HTMLElement | undefined;
      if (!last) return;
      const top =
        last.getBoundingClientRect().top -
        container.getBoundingClientRect().top +
        container.scrollTop -
        12;
      container.scrollTop = Math.max(0, top);
    }, 1600);
    return () => window.clearTimeout(timer);
  }, [hasMessages, messagesContainerRef, state.isStreaming, state.messages.length, state.sessionId]);

  // The study composer lists KB sources by label, but the stored request
  // snapshot keeps the qualified ref — resolve it so sent-message reference
  // chips read the same way.
  const kbDisplayNames = useMemo(
    () =>
      Object.fromEntries(
        (topic?.sources ?? [])
          .filter(
            (source) =>
              source.kind === "knowledge_base" && source.source_id && source.label,
          )
          .map((source) => [source.source_id as string, source.label]),
      ),
    [topic],
  );
  const jumpToTurn = useCallback(
    (key: string) => {
      if (
        scrollToChatTurn(messagesContainerRef.current, key, {
          topOffset: 56,
          flash: true,
        })
      ) {
        shouldAutoScrollRef.current = false;
      }
    },
    [messagesContainerRef, shouldAutoScrollRef],
  );
  const resumeFollowingLatest = useCallback(() => {
    shouldAutoScrollRef.current = true;
    scrollToBottom("instant");
  }, [scrollToBottom, shouldAutoScrollRef]);

  const notebookFallbackTitle = topic
    ? topicDisplayName(topic, t)
    : t("Mastery Path");
  const { modalMessages: notebookSaveMessages, payload: notebookSavePayload } =
    useMemo(
      () =>
        buildConversationNotebookSave(state.messages, {
          source: "mastery_path",
          fallbackTitle: notebookFallbackTitle,
          activeCapability: state.activeCapability,
          language: state.language,
          sessionId: state.sessionId,
        }),
      [
        notebookFallbackTitle,
        state.activeCapability,
        state.language,
        state.messages,
        state.sessionId,
      ],
    );
  // A new turn is the clearest possible "show me the answer" — re-arm the
  // pin even if a previous turn's browsing had released it.
  useEffect(() => {
    if (!state.isStreaming) return;
    if ((window as unknown as { __dshMasteryScrollLock?: boolean }).__dshMasteryScrollLock) return;
    shouldAutoScrollRef.current = true;
    const container = messagesContainerRef.current;
    if (container) container.scrollTop = container.scrollHeight;
  }, [messagesContainerRef, shouldAutoScrollRef, state.isStreaming]);
  const [skippingPending, setSkippingPending] = useState(false);
  const [showPendingFallback, setShowPendingFallback] = useState(false);
  const [pendingFallback, setPendingFallback] = useState<PendingQuestionView | null>(null);
  const [pendingAlreadyRendered, setPendingAlreadyRendered] = useState(false);
  useEffect(() => {
    if (!topic) return;
    if (topic.pending_question) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- the open card is the whole state.
      setPendingFallback(topic.pending_question);
      // eslint-disable-next-line react-hooks/set-state-in-effect -- a waiting card must be visible.
      setShowPendingFallback(true);
      return;
    }
    if (!topic.control?.has_pending_question) return;
    let alive = true;
    void fetchMasteryTopic(pathId)
      .then((fresh) => {
        if (alive && fresh.pending_question) {
          setPendingFallback(fresh.pending_question);
          setShowPendingFallback(true);
        }
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [pathId, topic?.control?.has_pending_question, topic?.pending_question]);
  useEffect(() => {
    const questionId = (topic?.pending_question ?? pendingFallback)?.question_id;
    if (!questionId) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- no pending card.
      setPendingAlreadyRendered(false);
      return;
    }
    const check = () =>
      setPendingAlreadyRendered(
        Boolean(
          document.querySelector(
            `[data-mastery-question-id="${questionId}"]:not([data-testid="mastery-pending-fallback"])`,
          ),
        ),
      );
    check();
    const timer = window.setTimeout(check, 400);
    return () => window.clearTimeout(timer);
  }, [pendingFallback, state.messages.length, topic?.pending_question]);
  // Reading a conversation and consulting the map are different moments, so
  // the rail is dismissible — and the choice sticks, since a learner who
  // wants the width wants it on every session, not just this one.
  const [outlineOpen, setOutlineOpen] = useState(true);
  useEffect(() => {
    try {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setOutlineOpen(
        browserStorage.readRaw("local", OUTLINE_STORAGE_KEY) !== "0",
      );
    } catch {
      // Private mode / blocked storage: the default (open) stands.
    }
  }, []);
  const toggleOutline = useCallback(() => {
    setOutlineOpen((open) => {
      const next = !open;
      try {
        browserStorage.writeRaw("local", OUTLINE_STORAGE_KEY, next ? "1" : "0");
      } catch {
        // Preference is best-effort; the session still honours the toggle.
      }
      return next;
    });
  }, []);

  // A Course Study hand-off may have written the opening line before sending
  // the learner here. `useMasteryOpening` is the single consumer and sender;
  // consuming it here as well sent the same review prompt twice.

  // A question worth asking here, written by the task model. Fetched when the
  // turn settles rather than as it streams: what is worth asking next depends
  // on what the tutor just finished saying. The composer is fully usable
  // meanwhile — this only ever replaces a placeholder, so a slow or failed
  // call costs nothing but the offer.
  const [askHint, setAskHint] = useState("");
  useEffect(() => {
    if (state.isStreaming || sessionLoading || sessionError) return;
    let cancelled = false;
    void fetchMasteryAskHint(pathId, state.sessionId ?? "")
      .then((hint) => {
        if (!cancelled) setAskHint(hint);
      })
      .catch(() => {
        // Keep whatever is showing; the static placeholder is a fine floor.
      });
    return () => {
      cancelled = true;
    };
  }, [
    pathId,
    sessionError,
    sessionLoading,
    state.isStreaming,
    state.messages.length,
    state.sessionId,
  ]);

  // A point crossing into "mastered" is the one real payoff this screen
  // offers, and the backend does not emit a "just mastered" event to key
  // off — every mastery write lands as the same generic revision bump.
  // Diffing status transitions on each refetch catches it regardless of
  // *why* the map changed: the tutor's grade tool, a learner's own
  // override, a stale poll finally catching up.
  const priorPointStatusRef = useRef<Map<string, string> | null>(null);
  const answerInFlightRef = useRef(false);
  const celebrationCounterRef = useRef(0);
  const [celebration, setCelebration] = useState<{
    key: number;
    pointId: string;
  } | null>(null);
  useEffect(() => {
    if (!topic) return;
    const nextStatus = new Map<string, string>();
    for (const region of topic.map.modules) {
      for (const point of region.knowledge_points) {
        nextStatus.set(point.id, point.status);
      }
    }
    const priorStatus = priorPointStatusRef.current;
    priorPointStatusRef.current = nextStatus;
    if (!priorStatus) return;
    for (const region of topic.map.modules) {
      for (const point of region.knowledge_points) {
        const before = priorStatus.get(point.id);
        if (before && before !== "mastered" && point.status === "mastered") {
          celebrationCounterRef.current += 1;
          setCelebration({
            key: celebrationCounterRef.current,
            pointId: point.id,
          });
          return;
        }
      }
    }
  }, [topic]);

  const submit = useCallback(
    (value: string) => {
      const content = value.trim();
      if (!content || state.isStreaming || sessionLoading || sessionError)
        return false;
      sendMessage(content);
      return true;
    },
    [sendMessage, sessionError, sessionLoading, state.isStreaming],
  );

  // Answering a question card starts the next turn: posing the question ended
  // the one that asked. Gated exactly like the composer, because a path admits
  // one live turn at a time — submitting into a running one is refused by the
  // backend, and returning ``false`` here reopens the card instead of showing
  // the learner that refusal.
  const answerMasteryQuestion = useCallback(
    (answer: { questionId: string; text: string; mode?: "explain" }) => {
      const text = answer.text.trim();
      if (!text || state.isStreaming || sessionLoading || sessionError) {
        return false;
      }
      // Two synchronous clicks both see isStreaming=false before React
      // commits. Keep one submit in flight so a double click cannot reserve
      // two submissions for the same card.
      if (answerInFlightRef.current) return false;
      answerInFlightRef.current = true;
      window.setTimeout(() => {
        answerInFlightRef.current = false;
      }, 1500);
      if (answer.mode === "explain") {
        sendMessage(text);
        shouldAutoScrollRef.current = true;
        return true;
      }
      sendMessage(text, undefined, undefined, undefined, undefined, {
        masteryAnswer: { question_id: answer.questionId, text },
      });
      shouldAutoScrollRef.current = true;
      return true;
    },
    [
      sendMessage,
      sessionError,
      sessionLoading,
      shouldAutoScrollRef,
      state.isStreaming,
    ],
  );

  // Declining a question is a turn too: the engine holds one open question per
  // path, so a question left open is the one the tutor poses again next round.
  const skipMasteryQuestion = useCallback(
    (questionId: string) => {
      if (!questionId || state.isStreaming || sessionLoading || sessionError) {
        return false;
      }
      sendMessage(
        t("Let's skip this question."),
        undefined,
        undefined,
        undefined,
        undefined,
        { masterySkip: { question_id: questionId } },
      );
      shouldAutoScrollRef.current = true;
      return true;
    },
    [
      sendMessage,
      sessionError,
      sessionLoading,
      shouldAutoScrollRef,
      state.isStreaming,
      t,
    ],
  );

  const skipPendingFromApi = useCallback(async () => {
    if (skippingPending) return;
    setSkippingPending(true);
    try {
      await skipPendingQuestion(pathId);
      window.location.reload();
    } finally {
      setSkippingPending(false);
    }
  }, [pathId, skippingPending]);

  const startFromPrompt = useCallback(
    async (prompt: string) => {
      if (workspaceActionNeedsConfiguration(state.activeCapability)) {
        prefillInputRef.current?.(prompt);
        return;
      }
      if (!state.sessionId) {
        // A starter on the empty /sessions route has no conversation yet.
        // Drop the old path-level question first, otherwise the new opening
        // competes with a card the previous sitting left open.
        await Promise.race([
          skipPendingQuestion(pathId).catch(() => undefined),
          new Promise((resolve) => setTimeout(resolve, 2000)),
        ]);
        setPendingPrompt(prompt, MASTERY_OPENING_SCOPE);
        const destination = new URL(
          masterySessionsRoute(pathId),
          window.location.origin,
        );
        destination.searchParams.set("draft", String(Date.now()));
        window.location.assign(destination.toString());
        return;
      }
      submit(prompt);
    },
    [state.activeCapability, state.sessionId, pathId, submit],
  );

  useEffect(() => {
    if (!state.sessionId || !topic) return;
    const waypoint = currentWaypoint(topic, t("this waypoint"), t);
    const routeObjectiveId = searchParams.get("objective_id") || "";
    const routeObjectiveName = searchParams.get("objective_name") || "";
    const routeKind = searchParams.get("mode") === "review" ? "review" : sessionMode;
    void setMasterySessionContext(pathId, state.sessionId, {
      objective_id: routeObjectiveId || waypoint.id,
      objective_name: routeObjectiveName || waypoint.name,
      kind: routeKind,
      created_reason: searchParams.get("created_reason") || "opening",
    }).catch(() => undefined);
  }, [pathId, searchParams, sessionMode, state.sessionId, t, topic]);

  useMasteryOpening({
    pathId,
    topicReady: Boolean(topic),
    hasMessages,
    sessionLoading,
    sessionError,
    sessionMode,
    isStreaming: state.isStreaming,
    submit,
    sessionKey: state.sessionId || routeSessionId || "draft",
  });

  // The learner pressing one of the three modes above the transcript. The same
  // move the tutor makes with ``mastery_mode``, through the same admission
  // rule — so a refusal reads the same whoever asked for it.
  const [modeBusy, setModeBusy] = useState(false);
  const changeMode = useCallback(
    (next: MasteryMode) => {
      const sessionId = state.sessionId;
      if (!sessionId) {
        // Nothing has been said yet, so there is no conversation to record it
        // on. Keeping it locally is enough: the first turn carries it.
        setMasterySessionMode(next);
        return;
      }
      setModeBusy(true);
      void setMasterySessionMode_api(pathId, sessionId, next)
        .then(() => setMasterySessionMode(next))
        .catch((reason: unknown) => {
          notify(learnerErrorText(reason, "mode_change", i18n?.language), { tone: "info" });
        })
        .finally(() => setModeBusy(false));
    },
    [i18n?.language, pathId, setMasterySessionMode, state.sessionId, t],
  );

  const copyAssistantMessage = useCallback(
    (content: string) => copyText(content),
    [],
  );

  if (!topic && !topicError) {
    return (
      <div className="mastery-shell flex h-full items-center justify-center text-[var(--muted-foreground)]">
        <Loader2 className="h-5 w-5 animate-spin" />
      </div>
    );
  }

  if (!topic) {
    return (
      <div className="mastery-shell flex h-full flex-col items-center justify-center px-6 text-center">
        <MapIcon className="h-10 w-10 text-[var(--muted-foreground)] opacity-40" />
        <h1 className="mt-4 text-lg font-semibold">
          {t("This learning map could not be found")}
        </h1>
        <p className="mt-2 text-sm text-[var(--muted-foreground)]">
          {topicError}
        </p>
        <Link
          href={scopedUrl(MASTERY_HOME)}
          className="mt-5 text-sm font-medium text-[var(--primary)] hover:underline"
        >
          {t("Back to topics")}
        </Link>
      </div>
    );
  }

  const displayName = topicDisplayName(topic, t);
  const waypoint = currentWaypoint(topic, displayName, t);
  const completed = topic.map.counts.mastered;
  const total = topic.map.counts.total;
  const pendingQuestion = topic.pending_question ?? pendingFallback;

  return (
    <main className="mastery-shell flex h-full min-h-0 flex-col overflow-hidden">
      {/* One line, not two: the topic and the waypoint the tutor is on read
          as a single "where am I" statement, and the ring + count are one
          unit rather than a ring on the left and its own number on the
          right saying the same thing twice. */}
      <header className="flex h-[56px] shrink-0 items-center gap-1 border-b border-[var(--border)] bg-[var(--background)]/95 px-3 backdrop-blur sm:px-4">
        <Tooltip label={t("Learning topics")} side="bottom">
          <Link
            href={masteryTopicRoute(pathId)}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]"
            aria-label={t("Learning topics")}
          >
            <ArrowLeft className="h-4 w-4" />
          </Link>
        </Tooltip>

        <div className="ml-1.5 flex min-w-0 flex-1 items-baseline gap-2">
          <h1 className="shrink-0 truncate text-[14.5px] font-semibold tracking-[-0.01em] text-[var(--foreground)]">
            {displayName}
          </h1>
          <span
            aria-hidden="true"
            className="hidden shrink-0 text-[var(--muted-foreground)]/40 sm:inline"
          >
            /
          </span>
          {waypoint.name ? (
            <span className="hidden min-w-0 truncate text-[12.5px] text-[var(--muted-foreground)] sm:inline">
              {topic.control?.intent ? `${topic.control.intent} · ` : ""}
              {waypoint.name}
              {topic.control?.estimated_minutes
                ? ` · ${topic.control.estimated_minutes} 分钟`
                : ""}
              {topic.control?.summary?.due_count
                ? ` · 剩余 ${topic.control.summary.due_count} 项`
                : ""}
            </span>
          ) : null}
        </div>

        {/* All three modes, with the live one marked. The mode decides which
            tools the tutor may use, so it is the answer to "why can't it just
            fix that for me" — and that question can only be asked by someone
            who can see the other two exist. */}
        <ModeSwitch
          mode={sessionMode}
          onSelect={changeMode}
          disabled={state.isStreaming || modeBusy || sessionLoading}
          className="hidden shrink-0 sm:flex"
        />

        <div className="flex shrink-0 items-center gap-1.5 pl-2">
          <Tooltip label={t("Save to Notebook")}>
            <button
              type="button"
              onClick={() => setShowSaveModal(true)}
              disabled={!notebookSavePayload}
              className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)] disabled:cursor-not-allowed disabled:opacity-40"
              aria-label={t("Save to Notebook")}
            >
              <BookmarkPlus className="h-4 w-4" />
            </button>
          </Tooltip>
          <button
            type="button"
            onClick={() => setViewerOpen((open) => !open)}
            className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]"
            aria-label={t("Activity")}
            aria-pressed={viewerOpen}
          >
            <PanelRight className="h-4 w-4" />
          </button>
          <ProgressRing
            value={total ? completed / total : 0}
            size={18}
            stroke={2}
            showLabel={false}
          />
          <span className="text-[12px] tabular-nums text-[var(--muted-foreground)]">
            {completed}/{total}
          </span>
        </div>
      </header>

      {pendingQuestion?.invalid_reason ? (
        <section className="mx-4 mt-4 rounded-xl border border-[var(--destructive)]/30 bg-[var(--destructive)]/5 px-4 py-3">
          <div className="text-[13px] text-[var(--foreground)]">
            {t("This review card uses an old format and cannot be answered.")}
          </div>
          <button
            type="button"
            className="mt-2 rounded-lg border border-[var(--border)] px-3 py-1.5 text-[12px] hover:bg-[var(--accent)]"
            onClick={() => {
              void skipPendingQuestion(pathId, undefined, "review")
                .catch(() => undefined)
                .then(() => startFromPrompt("请重新出一道当前考点的选择题。"));
            }}
          >
            {t("Skip and ask a new one")}
          </button>
        </section>
      ) : null}

      {topic.control?.pending_action === "ack_review" && !reviewAck ? (
        <section className="mx-4 mt-4 rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5">
          <h2 className="text-[15px] font-semibold text-[var(--foreground)]">
            {t("guidedLearning.reviewComplete.title")}
          </h2>
          <p className="mt-2 text-[13px] text-[var(--muted-foreground)]">
            {t("guidedLearning.reviewComplete.body", {
              predicted: Math.round(
                topic.control.summary?.projection?.predicted_score ?? 0,
              ),
              target: Math.round(
                topic.control.summary?.projection?.target_score ?? 100,
              ),
              max: Math.round(topic.control.summary?.projection?.score_max ?? 150),
            })}
          </p>
          <div className="mt-4 flex gap-2">
            <button
              type="button"
              className="rounded-lg border border-[var(--border)] px-3 py-2 text-[12px] hover:bg-[var(--muted)]"
              onClick={ackReview}
            >
              {t("guidedLearning.reviewComplete.today")}
            </button>
            <button
              type="button"
              className="rounded-lg bg-[var(--primary)] px-3 py-2 text-[12px] text-[var(--primary-foreground)]"
              onClick={() => {
                ackReview();
                setPendingPrompt("再练 3 题");
              }}
            >
              {t("guidedLearning.reviewComplete.practice")}
            </button>
          </div>
        </section>
      ) : null}

      {topic.control?.state_id === "module_summary" && !summaryAck ? (
        <ModuleSummaryCard
          summary={topic.control.summary}
          busy={state.isStreaming || summaryBusy}
          error={summaryError}
          onContinue={() => runSummaryAction("continue")}
          onReview={() => runSummaryAction("review")}
          onDone={() => runSummaryAction("done")}
        />
      ) : null}

      <div className="flex min-h-0 flex-1">
        <aside
          className={`hidden shrink-0 overflow-y-auto border-r border-[var(--border)] bg-[var(--card)]/30 transition-[width] duration-200 xl:block ${
            outlineOpen ? "w-[252px] px-5 py-5" : "w-9"
          }`}
        >
          <StudyOutline
            topic={topic}
            currentPointId={waypoint.id}
            justMasteredId={celebration?.pointId ?? null}
            collapsed={!outlineOpen}
            onToggleCollapsed={toggleOutline}
          />
        </aside>

        <section className="flex min-w-0 flex-1 flex-col bg-[var(--background)]">
          <div className="relative min-h-0 flex-1">
            <div
              ref={messagesContainerRef}
              // Opts this scrollport into the global `overflow-anchor: none`
              // rule; without it the browser's own scroll anchoring fights
              // the pin every time a code block or KaTeX span reflows.
              data-chat-scroll-root="true"
              onScroll={() => {
                const container = messagesContainerRef.current;
                if (!container) return;
                const distanceFromBottom =
                  container.scrollHeight -
                  container.scrollTop -
                  container.clientHeight;
                // Arm-only while streaming: position alone should never
                // RELEASE the pin mid-turn (a gesture already does that,
                // unconditionally, inside the hook) — only ever confirm the
                // user scrolled back down to resume following.
                if (distanceFromBottom < 80) {
                  shouldAutoScrollRef.current = true;
                } else if (!state.isStreaming) {
                  handleMessagesScroll();
                }
              }}
              className="h-full overflow-y-auto overscroll-contain [scrollbar-gutter:stable]"
            >
              <div
                data-chat-column="true"
                className="mx-auto w-full max-w-[900px] px-4 pb-8 pt-7 sm:px-7"
              >
                {/* What this sitting is not. It stays visible for the whole
                    conversation rather than only on the empty state: the
                    question "have we started learning yet?" is asked by
                    someone scrolled halfway down, not by someone looking at a
                    blank screen. */}
                {MODE_PRESENTATION[sessionMode].noteKey && (
                  <p className="mb-6 rounded-lg border border-[var(--border)] bg-[var(--secondary)] px-3.5 py-2.5 text-[12px] leading-5 text-[var(--muted-foreground)]">
                    {t(MODE_PRESENTATION[sessionMode].noteKey)}
                  </p>
                )}
                {sessionLoading ? (
                  <div className="flex min-h-[45vh] flex-col items-center justify-center text-sm text-[var(--muted-foreground)]">
                    <Loader2 className="mb-3 h-5 w-5 animate-spin" />
                    {t("Reopening this session…")}
                  </div>
                ) : sessionError ? (
                  <div className="mx-auto mt-20 max-w-md rounded-xl border border-red-500/20 bg-red-500/5 p-6 text-center">
                    <MessageCircle className="mx-auto h-8 w-8 text-red-500/60" />
                    <h2 className="mt-3 text-sm font-semibold">
                      {t("The session did not open")}
                    </h2>
                    <p className="mt-2 text-xs leading-5 text-[var(--muted-foreground)]">
                      {sessionError}
                    </p>
                    <Link
                      href={masterySessionsRoute(pathId)}
                      className="mt-4 inline-flex rounded-xl bg-[var(--primary)] px-3 py-2 text-xs font-medium text-[var(--primary-foreground)]"
                    >
                      {t("Start a new session")}
                    </Link>
                  </div>
                ) : !hasMessages ? (
                  // Reached only when nothing was sent for the learner — a
                  // study conversation, or an opening the send refused. It
                  // therefore has to offer a way in rather than describing
                  // work that is not happening: a screen that claims the tutor
                  // is reading while nothing runs is the one state this
                  // surface must never reach, and it reached it twice.
                  <div className="mx-auto flex min-h-[54vh] max-w-2xl flex-col items-center justify-center text-center">
                    <div className="text-[12px] text-[var(--muted-foreground)]">
                      {sessionMode === "study" ? t("Next up") : t("Start here")}
                    </div>
                    <h2 className="mt-1.5 font-serif text-[20px] font-semibold tracking-[-0.01em] text-[var(--foreground)]">
                      {sessionMode === "study"
                        ? waypoint.name
                        : t(MODE_PRESENTATION[sessionMode].emptyTitleKey)}
                    </h2>
                    <p className="mt-2 max-w-xl text-sm leading-6 text-[var(--muted-foreground)]">
                      {t(MODE_PRESENTATION[sessionMode].emptyBodyKey)}
                    </p>
                    <div className="mt-7 grid w-full gap-2 sm:grid-cols-3">
                      {STARTERS[sessionMode].map((starter) => {
                        const Icon = starter.icon;
                        const label = t(starter.key);
                        return (
                          <button
                            key={starter.key}
                            type="button"
                            onClick={() =>
                              startFromPrompt(
                                starter.key ===
                                  "Start with a quick check of what I already know"
                                  ? "先出一道选择题，不要先讲解；答完再根据结果决定讲什么。"
                                  : starter.key ===
                                      "Give me a challenging question right away"
                                    ? "直接给我一道有难度的选择题，不要先讲解。"
                                    : starter.key ===
                                        "Teach me from intuition and one concrete example"
                                      ? "先用一个直觉解释和一个具体例子讲清这个知识点，然后立即用 mastery_explain 出一道问答题，让我用自己的话回答。不要只讲解而不出卡。"
                                      : label,
                              )
                            }
                            disabled={state.isStreaming || sessionLoading}
                            className="group rounded-lg border border-[var(--border)] bg-[var(--card)] p-4 text-left transition hover:-translate-y-0.5 hover:border-[var(--primary)]/35 disabled:opacity-50"
                          >
                            <Icon className="h-4 w-4 text-[var(--primary)]" />
                            <span className="mt-3 block text-xs font-medium leading-5 text-[var(--foreground)]">
                              {label}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ) : (
                  <div className="space-y-9">
                    {sessionMode === "outline" && total > 0 && (
                      // The outline exists, so this sitting has produced what
                      // it was opened for. Learning happens in a different
                      // kind of session, and nothing on this screen would
                      // otherwise tell the learner that — they would keep
                      // typing here and wonder why they were never taught.
                      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--primary)]/25 bg-[var(--primary)]/[0.06] px-4 py-3">
                        <div className="min-w-0">
                          <p className="text-[13px] font-medium text-[var(--foreground)]">
                            {t("Your outline is ready — {{count}} knowledge points", {
                              count: total,
                            })}
                          </p>
                          <p className="mt-0.5 text-[12px] leading-5 text-[var(--muted-foreground)]">
                            {t(
                              "Keep refining it here, or open a learning session to start working through it.",
                            )}
                          </p>
                        </div>
                        <Link
                          href={masterySessionRoute(pathId, "study", courseId)}
                          className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3.5 text-[13px] font-medium text-[var(--primary-foreground)] transition hover:opacity-90"
                        >
                          {t("Start learning")}
                          <ArrowRight className="h-3.5 w-3.5" />
                        </Link>
                      </div>
                    )}
                    <ChatMessageList
                      messages={state.messages}
                      isStreaming={state.isStreaming}
                      sessionId={state.sessionId}
                      language={state.language}
                      onCopyAssistantMessage={copyAssistantMessage}
                      onRegenerateMessage={regenerateLastMessage}
                      canResendLastTurn={state.lastTurnFailed}
                      onResendLastTurn={resendLastMessage}
                      onContinueFailedTask={(text) => {
                        // Resumes the failed turn's saved task (same session).
                        if (state.isStreaming || sessionLoading || sessionError) return;
                        sendMessage(text);
                      }}
                      autoRetriedFailure={state.autoRetriedFailure}
                      retryingSilently={state.retryingSilently}
                      onDeleteTurn={deleteTurn}
                      selectedBranches={state.selectedBranches}
                      onEditMessage={editMessage}
                      onSwitchBranch={switchBranch}
                      onSubmitUserReply={submitUserReply}
                      onAnswerMasteryQuestion={answerMasteryQuestion}
                      onSkipMasteryQuestion={skipMasteryQuestion}
                      onChallengeMasteryQuestion={(questionId) => {
                        if (state.isStreaming || sessionLoading || sessionError) return false;
                        sendMessage(t('Please review assessment {{questionId}} against its original source evidence. If it is unsupported, invalidate it and recompute learning state. Do not grant mastery merely because I challenged it.', { questionId }));
                        return true;
                      }}
                      suppressMasteryQuestionId={
                        pendingQuestion?.question_id
                      }
                      onPreviewAttachment={handlePreviewMessageAttachment}
                      onConfirmOutline={confirmResearchOutline}
                      onLoadMessageTrace={(messageId) =>
                        state.sessionId
                          ? loadMessageTrace(state.sessionId, messageId)
                          : Promise.resolve()
                      }
                      onReleaseMessageTrace={(messageId) => {
                        if (state.sessionId) {
                          releaseMessageTrace(state.sessionId, messageId);
                        }
                      }}
                      availableKbNames={new Set(knowledgeBases)}
                      kbDisplayNames={kbDisplayNames}
                      showModeBadge={false}
                    />
                  </div>
                )}
                <div ref={messagesEndRef} className="h-px" />
              </div>
            </div>
            <TurnNavigator
              entries={chatOutline}
              scrollRootRef={messagesContainerRef}
              onJump={jumpToTurn}
              onJumpToBottom={resumeFollowingLatest}
            />
          </div>

          {topic.control?.has_pending_question && (
            <div
              data-testid="mastery-pending-banner"
              className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] bg-[var(--secondary)] px-4 py-2 text-[12px] text-[var(--muted-foreground)]"
            >
              <span>{t("A question is still waiting for your answer.")}</span>
              {pendingQuestion ? (
                <button
                  type="button"
                  data-testid="mastery-show-pending"
                  onClick={() => setShowPendingFallback((value) => !value)}
                  className="rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--accent)]"
                >
                  {t("Show the waiting question")}
                </button>
              ) : null}
              {showPendingFallback && pendingQuestion && !pendingAlreadyRendered ? (
                <div
                  data-testid="mastery-pending-fallback"
                  data-mastery-question-id={pendingQuestion.question_id}
                  data-mastery-explain-card="true"
                  className="w-full rounded-md border border-[var(--border)] bg-[var(--card)] p-2 text-[var(--foreground)]"
                >
                  <div className="mb-1 text-[13px] font-medium">{pendingQuestion.prompt}</div>
                  {pendingQuestion.options?.map((option) => (
                    <button
                      key={option.label}
                      type="button"
                      onClick={() =>
                        void answerMasteryQuestion({
                          questionId: pendingQuestion.question_id,
                          text: option.label,
                        })
                      }
                      className="mb-1 block w-full rounded-md border border-[var(--border)] px-2 py-1 text-left text-[12px] hover:bg-[var(--accent)]"
                    >
                      {option.label}. {option.body}
                    </button>
                  ))}
                </div>
              ) : null}
              <button
                type="button"
                data-testid="mastery-repose-pending"
                onClick={() => {
                  void skipPendingQuestion(pathId)
                    .catch(() => undefined)
                    .then(() => startFromPrompt("请重新出一道当前考点的选择题。"));
                }}
                disabled={skippingPending}
                className="rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--accent)] disabled:opacity-40"
              >
                {t("Pose the question again")}
              </button>
              <button
                type="button"
                data-testid="mastery-skip-pending"
                onClick={() => void skipPendingFromApi()}
                disabled={skippingPending}
                className="rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--accent)] disabled:opacity-40"
              >
                {t("Skip this question")}
              </button>
            </div>
          )}
          {!sessionError && (
            <div
              ref={composerBoxRef}
              className="shrink-0 bg-[var(--background)]"
            >
              <MasteryComposer
                placeholder={t("Ask your tutor about “{{waypoint}}”…", {
                  waypoint: waypoint.name,
                })}
                askHint={askHint}
                disabled={sessionLoading}
                prefillInputRef={prefillInputRef}
              />
            </div>
          )}
        </section>
      </div>

      {celebration && (
        <LevelUpCelebration
          key={celebration.key}
          onDone={() => setCelebration(null)}
        />
      )}
      <SaveToNotebookModal
        open={showSaveModal}
        payload={notebookSavePayload}
        messages={notebookSaveMessages}
        onClose={() => setShowSaveModal(false)}
      />
      <SessionViewerPanel
        ref={viewerPanelRef}
        open={viewerOpen}
        sessionId={state.sessionId}
        activity={sessionActivity}
        onClose={() => setViewerOpen(false)}
        onAutoOpen={() => setViewerOpen(true)}
      />
      <ChatViewerBridges viewerPanelRef={viewerPanelRef} />
    </main>
  );
}
