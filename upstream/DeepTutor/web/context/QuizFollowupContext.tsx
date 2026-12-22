"use client";

/**
 * QuizFollowupContext — owns the per-question follow-up chat state
 * (messages, sessionId, streaming flags) and the WS runners that drive it.
 *
 * Lifted out of QuizViewer so the same thread can be read from:
 *   • the quiz card itself (for the "follow-up has N messages" badge), and
 *   • the SessionViewerPanel's quiz-followup tab body, where the actual
 *     chat now happens.
 *
 * The provider also exposes ``openFollowupTab`` which forwards to whichever
 * SessionViewerPanel has registered itself via ``setOpenTabHandler`` — i.e.
 * the chat page wires the viewer panel's imperative ``openQuizFollowupTab``
 * method through this context so QuizViewer (a descendant of ChatMessages)
 * doesn't need to drill the ref through several layers of props.
 */

import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";
import { updateNotebookEntry } from "@/lib/notebook-api";
import {
  emptySideChat,
  SideChatRunner,
  type SavedSideChat,
  type SideChatReply,
  type SideChatState,
} from "@/features/chat/side-chat/SideChatRunner";
import type { LLMSelection } from "@/features/chat/model/protocol";
import type { QuizQuestion } from "@/lib/quiz-types";
import type { QuizVerdict } from "@/lib/quiz-verdict";
import type { SelectionTutorContext } from "@/lib/selection-tutor";

export interface FollowupThreadState extends SideChatState {
  /** Something beside the answer went wrong; already in the learner's words. */
  notice: string | null;
  /** The last question can be asked again. */
  canRetry: boolean;
}

export function createEmptyThreadState(): FollowupThreadState {
  return { ...emptySideChat(), notice: null, canRetry: false };
}

/** Snapshot of the question + answer + judgment that a follow-up tab pins. */
export interface QuizFollowupTabContext {
  /** Stable key for the question — same key used by ``threads``. */
  questionKey: string;
  question: QuizQuestion;
  /** Plain-text user answer the learner submitted. */
  userAnswer: string;
  /** "ungraded" while nobody has judged an open-ended answer. */
  verdict: QuizVerdict;
  /** Image attachments associated with the answer (multi-image supported). */
  answerImages: Array<{
    id: string;
    base64: string | null;
    url: string | null;
    filename: string;
    mime: string;
    previewUrl?: string | null;
  }>;
  /** Latest AI judgment text (empty when never run). */
  aiJudgment: string;
  /** Parent quiz session id — passed through to the followup_question_context. */
  parentQuizSessionId: string | null;
  /** Notebook entry id for ``followup_session_id`` persistence. */
  notebookEntryId: number | null;
  /**
   * Persisted follow-up session id from the notebook entry, if any. When
   * non-null the tab body restores prior chat history from the backend on
   * mount instead of starting a fresh thread.
   */
  followupSessionId: string | null;
  /** UI language ("zh" / "en") for the conversation. */
  language: string;
  /** Short label for the tab strip, e.g. "Q1 follow-up". */
  tabLabel: string;
  /** Present when this thread tutors a selected chat passage, not a quiz. */
  tutorSelection?: SelectionTutorContext;
}

export interface SendMessageInput {
  questionKey: string;
  content: string;
  /** Files / images / docs the user is attaching to this turn. */
  attachments: Array<{
    type: string;
    base64?: string;
    url?: string;
    filename?: string;
    mime_type?: string;
  }>;
  config?: Record<string, unknown>;
  language?: string;
  /** Selected knowledge bases (names) for this turn. */
  knowledgeBases?: string[];
  /** Notebook/books/history/question references — same shape the
   *  main ChatPage builds for ``sendMessage``. */
  notebookReferences?: { notebook_id: string; record_ids: string[] }[];
  historyReferences?: string[];
  bookReferences?: { book_id: string; page_ids: string[] }[];
  questionNotebookReferences?: number[];
  /** Behavior persona name to apply for this turn (single, optional). */
  persona?: string;
  /** Pinned LLM selection: null is the server default, undefined what the
   *  conversation used before. */
  llmSelection?: LLMSelection | null;
}

export interface QuizFollowupController {
  /**
   * Show a saved conversation (e.g. from ``getSession()``) and follow an
   * answer that is still being written. No-op when the thread already has
   * messages: a live conversation is never replaced by a saved one.
   */
  hydrateThread(questionKey: string, saved: SavedSideChat): void;
  /** Send a user turn through the chat capability for this question. False
   *  when nothing was sent because an answer is still being written. */
  sendMessage(input: SendMessageInput): boolean;
  /** Ask the last question again after it was stopped or failed. */
  retry(questionKey: string): void;
  /** Stop the answer that is being written. */
  stop(questionKey: string): void;
  /**
   * Deliver an answer for a turn paused on ``ask_user``. Resolves false when
   * the turn no longer waits; rejects when the delivery is unconfirmed.
   */
  submitAskUserReply(questionKey: string, reply: SideChatReply): Promise<boolean>;
  /** Tab open helper — forwards to whoever registered an open handler. */
  openFollowupTab(context: QuizFollowupTabContext): void;
  /**
   * Wire up the SessionViewerPanel's imperative ``openQuizFollowupTab``.
   * Called once by the chat page after it acquires its viewer-panel ref.
   * Returns an unregister fn so the chat page can clean up on unmount.
   */
  setOpenTabHandler(
    handler: ((ctx: QuizFollowupTabContext) => void) | null,
  ): void;
}

const QuizFollowupCtx = createContext<QuizFollowupController | null>(null);
// Public access to the threads state for components that want to react to
// thread updates without keeping their own snapshot. Updating the inner
// state triggers re-renders of subscribers via React's normal mechanism.
const QuizFollowupStateCtx = createContext<Record<string, FollowupThreadState>>(
  {},
);

interface ProviderProps {
  children: ReactNode;
}

export function QuizFollowupProvider({ children }: ProviderProps) {
  const { t } = useTranslation();
  const [threads, setThreads] = useState<Record<string, FollowupThreadState>>(
    {},
  );
  const runnersRef = useRef(new Map<string, SideChatRunner>());
  // Notebook entry ids per question, so that the conversation the server
  // creates can be linked to its entry.
  const entryIdsRef = useRef<Map<string, number | null>>(new Map());
  const openTabHandlerRef = useRef<
    ((ctx: QuizFollowupTabContext) => void) | null
  >(null);

  useEffect(() => {
    const runners = runnersRef.current;
    return () => {
      runners.forEach((runner) => runner.dispose());
      runners.clear();
    };
  }, []);

  const linkToNotebookEntry = useCallback(
    (key: string, sessionId: string) => {
      const entryId = entryIdsRef.current.get(key);
      if (!entryId) return;
      const write = () =>
        updateNotebookEntry(entryId, { followup_session_id: sessionId });
      void write().catch(write).catch(() => {
        const notice = t("Failed to link this follow-up chat to its notebook entry.");
        setThreads((prev) => ({
          ...prev,
          [key]: { ...(prev[key] ?? createEmptyThreadState()), notice },
        }));
      });
    },
    [t],
  );

  const runnerFor = useCallback(
    (key: string): SideChatRunner => {
      const existing = runnersRef.current.get(key);
      if (existing) return existing;
      const runner: SideChatRunner = new SideChatRunner({
        onChange: (state) =>
          setThreads((prev) => ({
            ...prev,
            [key]: { ...state, notice: prev[key]?.notice ?? null, canRetry: runner.canRetry },
          })),
        onSession: (sessionId) => linkToNotebookEntry(key, sessionId),
      });
      runnersRef.current.set(key, runner);
      return runner;
    },
    [linkToNotebookEntry],
  );

  const sendMessage = useCallback(
    (input: SendMessageInput) => {
      const content = input.content.trim();
      if (!content && input.attachments.length === 0) return false;
      const {
        followup_question_context: followupQuestionContext,
        selection_tutor_context: selectionTutorContext,
        subagent_consult_budget: subagentConsultBudget,
        consult_partner_id: consultPartnerId,
        partner_discussion_group_id: partnerDiscussionGroupId,
        auto_route: autoRoute,
        ...capabilityConfig
      } = input.config ?? {};
      return runnerFor(input.questionKey).ask({
        type: "start_turn",
        content,
        tools: [],
        capability: "chat",
        knowledge_bases: input.knowledgeBases ?? [],
        attachments: input.attachments,
        language: input.language,
        ...(Object.keys(capabilityConfig).length
          ? { config: capabilityConfig }
          : {}),
        ...(followupQuestionContext &&
        typeof followupQuestionContext === "object"
          ? {
              followup_question_context: followupQuestionContext as Record<
                string,
                unknown
              >,
            }
          : {}),
        ...(selectionTutorContext && typeof selectionTutorContext === "object"
          ? {
              selection_tutor_context: selectionTutorContext as Record<
                string,
                unknown
              >,
            }
          : {}),
        ...(typeof consultPartnerId === "string" && consultPartnerId ? { consult_partner_id: consultPartnerId } : {}),
        ...(typeof partnerDiscussionGroupId === "string" && partnerDiscussionGroupId ? { partner_discussion_group_id: partnerDiscussionGroupId } : {}),
        ...(typeof subagentConsultBudget === "number"
          ? { subagent_consult_budget: subagentConsultBudget }
          : {}),
        ...(typeof autoRoute === "boolean" ? { auto_route: autoRoute } : {}),
        notebook_references: input.notebookReferences,
        history_references: input.historyReferences,
        book_references: input.bookReferences,
        question_notebook_references: input.questionNotebookReferences,
        // Always send the key (possibly ""): an absent key makes the backend
        // fall back to the session's stored persona preference, which would
        // turn this surface's deliberately per-turn persona into a sticky
        // one. Explicit "" keeps each follow-up turn persona-free unless
        // picked for that turn.
        persona: input.persona ?? "",
        ...(input.llmSelection === undefined ? {} : { llm_selection: input.llmSelection }),
      }, { role: "user", content });
    },
    [runnerFor],
  );

  const retry = useCallback((key: string) => runnersRef.current.get(key)?.retry(), []);
  const stop = useCallback((key: string) => runnersRef.current.get(key)?.stop(), []);
  const submitAskUserReply = useCallback<QuizFollowupController["submitAskUserReply"]>(
    async (key, reply) => (await runnersRef.current.get(key)?.reply(reply)) ?? false,
    [],
  );

  const openFollowupTab = useCallback((context: QuizFollowupTabContext) => {
    entryIdsRef.current.set(context.questionKey, context.notebookEntryId);
    const handler = openTabHandlerRef.current;
    if (handler) handler(context);
  }, []);

  const hydrateThread = useCallback(
    (key: string, saved: SavedSideChat) => runnerFor(key).restore(saved),
    [runnerFor],
  );

  const setOpenTabHandler = useCallback(
    (handler: ((ctx: QuizFollowupTabContext) => void) | null) => {
      openTabHandlerRef.current = handler;
    },
    [],
  );

  const controller = useMemo<QuizFollowupController>(
    () => ({
      hydrateThread,
      sendMessage,
      retry,
      stop,
      submitAskUserReply,
      openFollowupTab,
      setOpenTabHandler,
    }),
    [
      hydrateThread,
      sendMessage,
      retry,
      stop,
      submitAskUserReply,
      openFollowupTab,
      setOpenTabHandler,
    ],
  );

  return (
    <QuizFollowupCtx.Provider value={controller}>
      <QuizFollowupStateCtx.Provider value={threads}>
        {children}
      </QuizFollowupStateCtx.Provider>
    </QuizFollowupCtx.Provider>
  );
}

export function useQuizFollowupController(): QuizFollowupController {
  const ctx = useContext(QuizFollowupCtx);
  if (!ctx) {
    throw new Error(
      "useQuizFollowupController must be used inside a QuizFollowupProvider",
    );
  }
  return ctx;
}

/** Returns the live thread snapshot for a question key, re-rendering on
 *  every update. Returns the empty thread when no entry exists yet. */
export function useFollowupThread(questionKey: string): FollowupThreadState {
  const threads = useContext(QuizFollowupStateCtx);
  return threads[questionKey] ?? createEmptyThreadState();
}

/** Returns the full threads record — used by QuizViewer for "any thread
 *  with messages?" lookups across all questions in a quiz. */
export function useAllFollowupThreads(): Record<string, FollowupThreadState> {
  return useContext(QuizFollowupStateCtx);
}
