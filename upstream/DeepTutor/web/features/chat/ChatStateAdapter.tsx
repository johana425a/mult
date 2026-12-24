"use client";

import { tellFailure } from "@/lib/done-or-told";
import { activeWorkspaceId } from "@/lib/workspace-scope";
import { apiFetch } from "@/lib/api";
import {
  clearFailedSubmission,
  moveFailedSubmissions,
  noteFailedSubmissionRefusal,
  readFailedSubmissions,
  serverContainsFailedSubmission,
  storeFailedSubmission,
  type FailedSubmissionRecord,
} from "@/lib/failed-submissions";
import { randomUuid } from "@/lib/random-uuid";
import { buildResumeTurn, newCommandId } from "@/contracts/parse/turn-command";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
} from "react";
import type { ClientCommand } from "@/contracts/generated/turn-protocol";
import {
  RESPONSE_LANGUAGE_EVENT,
  RESPONSE_LANGUAGE_STORAGE_KEY,
  isResponseLanguage,
  readStoredChatResponseTimeout,
  readStoredResponseLanguage,
  resolveResponseLanguage,
  writeStoredActiveSessionId,
} from "@/context/app-shell-storage";
import type {
  StreamEvent,
  ChatMessage,
  LLMSelection,
} from "@/features/chat/model/protocol";
import { UnifiedTurnClient } from "@/features/chat/transport/UnifiedTurnClient";
import { buildStartTurnInput } from "@/features/chat/controllers/buildStartTurnInput";
import {
  getSession,
  getMessageTrace,
  deleteMessage,
  updateBranchSelection,
  updateSessionTitle,
  updateSessionReplyLanguage,
  type MessageTracePage,
  type SessionMessage,
  type OrphanedFailedTurn,
  type UnfinishedReplacement,
} from "@/lib/session-api";
import {
  TraceCache,
  compactTracePreview,
  hasStoredTrace,
  settleMessageTrace,
  traceSettleAction,
  type MessageTraceMetadata,
} from "@/features/chat/trace/memory";
import {
  appendWithEmphasisRepair,
  hasVisibleMarkdownContent,
  normalizeMarkdownForDisplay,
  repairChineseEmphasis,
} from "@/lib/markdown-display";
import { normalizeMessageContent } from "@/lib/message-content";
import {
  buildVisiblePath,
  persistedBranchSelections,
  selectChildBranch,
  tipMessageId,
  withoutMessages,
} from "@/lib/message-branches";
import { nextOptimisticId, resolvePersistedMessage } from "@/lib/optimistic-id";
import {
  SUBMIT_CONNECT_RETRY_INTERVAL_MS,
  SUBMIT_CONNECT_RETRY_LIMIT,
} from "@/lib/send-retry";
import { reconcileTurnIds } from "@/lib/turn-reconcile";
import { addedToMessage, addToAnswer, AFTER_ANSWER_MS } from "@/lib/answer-addition";
import {
  decideFailedTurnReplay,
  isFailedTurnVisible,
  isFinishedAnswer,
  resendSnapshot,
  withoutUnsentTail,
} from "@/lib/chat-resend";
import {
  isRetractionMarker,
  recomputeAnswerContent,
  shouldAppendEventContent,
} from "@/lib/stream";
import {
  hasOpenQuestion,
  hasPendingAskUserInMessages,
  openQuestionAnswer,
  pendingAskUserKeyInMessages,
  QUESTION_OPEN,
} from "@/lib/ask-user-state";
import { notify } from "@/lib/notifications";
import { subscribeScheduledTurns } from "@/lib/scheduled-turns";
import { displaySessionTitle } from "@/lib/session-title";
import { notifySessionsChanged } from "@/lib/session-events";
import { tellWhenSeen } from "@/lib/unasked-notice";
import { publicResolvedModel, saveSessionModel, type ResolvedModel } from "@/lib/resolved-model";
import { forwardReaderAction } from "@/lib/reading-reader-action";
import {
  normalizeReadingMaterialId,
  normalizeReadingMaterialRevision,
  readingTurnFields,
} from "@/lib/reading-turn-state";
import {
  decideIdleTurnRecovery,
  resolveLoadedRunStatus,
} from "@/lib/chat-idle-recovery";
import {
  classifyTurnFailure,
  failureInputFromEvent,
  isSpecificSubmissionKind,
  learnerNotice,
} from "@/lib/learner-failure";
import { calmActionNotice } from "@/lib/learner-copy";
import {
  REGENERATE_FINGERPRINT,
  isDuplicateSend,
  sendFingerprint,
  type PendingSend,
} from "@/lib/chat-send-guard";
import {
  AUTO_RETRY_DELAY_MS,
  decideReconcileOutcome,
  decideAutoRetry,
  decideUnreadableTranscript,
  RESEND_RECHECK_DELAY_MS,
  decideStalledTurn,
  inspectFailedTail,
  withinCooldown,
} from "@/lib/turn-recovery-policy";
import i18n from "i18next";
import {
  CHAT_CONTROLS_SOURCE_MARKER,
  WAITING_PERMISSION,
  addStartWatch,
  clearStartWatches,
  gateUserReply,
  isMirroredControlAction,
  listedTurnStatus,
  controlsKnownToServer,
  mergeChangedControls,
  messageControls,
  type MessageControls,
  type UnsentControl,
  needsSingleDelivery,
  regenerateReceiptMatches,
  regenerateTarget,
  regenerationReplaced,
  restoreDisplacedAnswer,
  retiredStartAction,
  selectReplyBranch,
  supersedesUnnamedStart,
  waitingVersionOf,
  type RegenerateReceipt,
  type StartWatchHolder,
} from "@/features/chat/model/chat-controls";
import {
  draftAccess,
  rememberSubmissionAccess,
  type WorkspaceAccess,
} from "@/lib/workspace-access-views";
import { hasOptionalToolScope } from "@/lib/chat-tool-scope";
import {
  normalizeBookReferences,
  type BookReferencePayload,
} from "@/lib/book-references";
import {
  normalizeWorkspaceMode,
  type WorkspaceMode,
} from "@/lib/workspace-mode";
import {
  normalizeReadingReferences,
  type ReadingReferencePayload,
} from "@/lib/reading-references";

type SessionRuntimeStatus =
  "idle" | "running" | "completed" | "failed" | "cancelled" | "rejected";

interface OutgoingAttachment {
  type: string;
  url?: string;
  base64?: string;
  filename?: string;
  mime_type?: string;
}

interface NotebookReferencePayload {
  notebook_id: string;
  record_ids: string[];
}

type HistoryReferencePayload = string[];

type QuestionNotebookReferencePayload = number[];

type MemoryReferencePayload = Array<"summary" | "profile">;

export interface SendMessageOptions {
  displayUserMessage?: boolean;
  persistUserMessage?: boolean;
  requestSnapshotOverride?: MessageRequestSnapshot;
  /** Internal resend identity: reuse the original server correlation token. */
  retrySubmissionId?: string;
  bookReferences?: BookReferencePayload[];
  readingReferences?: ReadingReferencePayload[];
  /** Edit-branching: when set, the new user message is inserted as a
   *  sibling under this parent rather than appended to the session tail.
   *  ``null`` means "explicitly attach to the session root". */
  parentMessageId?: number | null;
  /** Which mastery question this message is answering. Set when the message
   *  came from a question card, so the backend can commit the answer to the
   *  engine before the tutor's first token instead of pairing a bare "C"
   *  with a question from scrollback. */
  masteryAnswer?: { question_id: string; text: string } | null;
  /** Which mastery question this message drops. Set when the learner used the
   *  card's skip control, so the engine is clear of it before the tutor's
   *  first ``mastery_status`` 鈥?otherwise the next ``mastery_quiz`` simply
   *  re-presents the question they just declined. */
  masterySkip?: { question_id: string } | null;
  /** Run this one turn in another mode (a reading "Quiz me" asks the quiz
   *  engine) without switching the conversation's own mode. Recorded in the
   *  turn's snapshot, so a regenerate runs in it again. */
  capability?: string;
  /** The optional tools the chat page confirmed for this turn (they win
   *  over the session's copy, which can trail a settings read). */
  chatToolSelection?: string[];
}

/** Per-conversation narrowing of the workspace's skill and MCP selections.
 *  Both lists are intersected with what the workspace allows, never added to
 *  it, so a conversation can only ever reach less than its workspace. */
export interface ResourceSelection {
  skills: string[];
  mcp: string[];
}

export function emptyResourceSelection(): ResourceSelection {
  return { skills: [], mcp: [] };
}

export type ReplyRecovery = "reconnecting" | "resuming";

export interface ChatState {
  /** Local identity, available before the backend assigns a session ID. */
  sessionKey: string;
  sessionId: string | null;
  sessionTitle: string;
  enabledTools: string[];
  activeCapability: string | null;
  /** Stable product surface; per-turn capability selection is orthogonal. */
  workspaceMode: WorkspaceMode | null;
  knowledgeBases: string[];
  llmSelection: LLMSelection | null;
  /** Persistent mastery state associated with this conversation. */
  masteryPathId: string | null;
  /** What this mastery conversation is for 鈥?"outline" | "study" | "review".
   *  Durable like the path id and decided when the conversation is opened: it
   *  picks the tutor's prompt block and narrows its tool surface, so a session
   *  that changed it mid-way would hand itself tools its kind withholds. */
  masterySessionMode: string | null;
  /** Study course this conversation belongs to; "" = unclassified.
   *  Read by the composer's course pill and sent with every turn, so Course
   *  Study senses the same course the learner can see it is bound to. */
  workspaceId: string | null;
  courseId: string;
  /** Session-level persona preference; "" = Default (no persona). Applies
   *  to every following message until changed (persisted on the session). */
  personaSelection: string;
  /** Skills and MCP servers this conversation narrowed itself to. Empty means
   *  inherit 鈥?everything the workspace allows 鈥?which is what a conversation
   *  that never opened the pickers keeps sending. */
  resourceSelection: ResourceSelection;
  /** The message controls the server has; see unsentControls. */
  serverControls?: MessageControls;
  messages: MessageItem[];
  isStreaming: boolean;
  /** Local to this session's live reply. Never part of its saved trace. */
  replyRecovery?: ReplyRecovery;
  currentStage: string;
  language: string;
  /** Explicit conversation choice; null follows the account reply language. */
  replyLanguageOverride: string | null;
  /** Edit-branching: keyed by stringified parent_message_id (or "null"
   *  for the root). Empty means "default to latest sibling everywhere". */
  selectedBranches: Record<string, number>;
  /** True when the last turn ended in a failure (not a user cancel) and
   *  the session is no longer streaming. Drives the Resend affordance. */
  lastTurnFailed: boolean;
  /** True when the tail of the transcript is a user row the server never
   *  accepted (#1594). Drives the composer-adjacent error banner; the
   *  error must not render as an assistant reply. */
  submissionFailed: boolean;
  /** The text was recovered without its attachments or other request context. */
  submissionNeedsReview: boolean;
  /** No browser storage accepted even the text. Copy before leaving this tab. */
  submissionNotSaved: boolean;
  /** Failure code of the unsent tail, for the learner-failure owner. */
  submissionFailureCode?: string | null;
  /** The trailing failure was already retried once automatically. */
  autoRetriedFailure?: boolean;
  /** A silent automatic retry is pending: hide the failure line meanwhile. */
  retryingSilently?: boolean;
}

export interface SessionConfiguration {
  capability?: string | null;
  workspaceMode?: WorkspaceMode | null;
  knowledgeBases?: string[];
  masteryPathId?: string | null;
  masterySessionMode?: string | null;
  workspaceId?: string | null;
  courseId?: string;
  enabledTools?: string[];
}

interface SessionStatusSnapshot {
  sessionId: string;
  status: SessionRuntimeStatus;
  activeTurnId: string | null;
  updatedAt: number;
}

export interface MessageAttachment {
  type: string;
  filename?: string;
  base64?: string;
  url?: string;
  mime_type?: string;
  /** Stable per-attachment id; matches the URL segment served by /files/attachments. */
  id?: string;
  /** Plain-text rendering of office docs, populated by the backend extractor.
   *  Used by the preview drawer to show "what the LLM saw" for binary docs. */
  extracted_text?: string;
  /** The server took this picture out of an attached document or the open page. */
  embedded?: boolean;
  /** Set on files the assistant produced this turn (exec
   *  artifacts) rather than files the user uploaded. Rendered as openable
   *  cards under the assistant message. */
  generated?: boolean;
  /** Byte size of the generated file, for the card's subtitle. */
  size_bytes?: number;
  /** Unified content-workspace presentation metadata. Physical paths are
   * deliberately never sent to the browser. */
  origin?: "workspace";
  workspace_id?: string;
  workspace_item_id?: string;
  relative_path?: string;
  sha256?: string;
  title?: string;
  caption?: string;
}

export interface MessageRequestSnapshot {
  resourceSelection?: ResourceSelection;
  content: string;
  capability?: string | null;
  workspaceMode?: WorkspaceMode | null;
  workspaceId?: string | null;
  courseId?: string | null;
  replyLanguageOverride?: string | null;
  enabledTools: string[];
  knowledgeBases: string[];
  language: string;
  attachments?: MessageAttachment[];
  config?: Record<string, unknown>;
  notebookReferences?: NotebookReferencePayload[];
  historyReferences?: HistoryReferencePayload;
  questionNotebookReferences?: QuestionNotebookReferencePayload;
  bookReferences?: BookReferencePayload[];
  readingReferences?: ReadingReferencePayload[];
  masteryPathId?: string;
  masterySessionMode?: string;
  masteryAnswer?: { question_id: string; text: string };
  masterySkip?: { question_id: string };
  timedMediaId?: string;
  persona?: string;
  memoryReferences?: MemoryReferencePayload;
  llmSelection?: LLMSelection | null;
  /** Stable identity of the material open for this turn. */
  readingMaterialId?: string;
  /** Immutable content revision open when the turn was submitted. */
  readingMaterialRevision?: number;
  /** The passage the question was asked about, and the unit it came from. */
  readingSelection?: ReadingSelectionSnapshot;
  /** Complete wire context captured at first send for deterministic retry. */
  readingTurnFields?: ReturnType<typeof readingTurnFields>;
  watchingTurnFields?: { timed_media_id?: string; timed_media_viewport?: { time_seconds: number } };
  /** `capability` ran for this turn only (see SendMessageOptions.capability). */
  capabilityOnce?: boolean;
  /** Computer access the first send carried; retries can only narrow it. */
  workspaceAccess?: WorkspaceAccess;
}

export interface ReadingSelectionSnapshot {
  quote: string;
  locator: number;
}

export interface MessageItem {
  resolvedModel?: ResolvedModel | null;
  id?: number;
  role: "user" | "assistant" | "system";
  content: string;
  /** Original model text accumulated during a live stream. Kept separate from
   * `content`, which may be Markdown-normalized for display. */
  rawContent?: string;
  capability?: string;
  events?: StreamEvent[];
  attachments?: MessageAttachment[];
  requestSnapshot?: MessageRequestSnapshot;
  trace?: MessageTraceMetadata;
  /** Edit-branching: id of the message this row continues. */
  parentMessageId?: number | null;
  /** This submission never reached the server (#1594). Rendered with an
   *  "unsent" marker; its requestSnapshot drives the retry. */
  failedSubmission?: boolean;
  failedSubmissionNeedsReview?: boolean;
  failedSubmissionNotSaved?: boolean;
  failedSubmissionId?: string;
  /** Why this submission did not reach a turn (learner-failure code). */
  failedSubmissionCode?: string;
  /** A backend failure with a saved user row and no assistant reply (#1570). */
  orphanedFailedTurn?: OrphanedFailedTurn;
  /** The last regeneration of this answer ended without a new one. */
  unfinishedReplacement?: UnfinishedReplacement;
}

interface SessionEntry extends Omit<ChatState, "sessionKey"> {
  key: string;
  status: SessionRuntimeStatus;
  activeTurnId: string | null;
  lastSeq: number;
  updatedAt: number;
  /** Edit-branching: maps a parent_message_id (stringified, or "null" for
   *  the session root) to the chosen child id at that branch point. */
  selectedBranches: Record<string, number>;
}

interface ProviderState {
  selectedKey: string | null;
  sessions: Record<string, SessionEntry>;
  sidebarRefreshToken: number;
}

/** A session as the server describes it. ``LOAD_SESSION`` applies it and
 *  selects the session; ``REVALIDATE_SESSION`` applies it in the background
 *  to a session the user is already reading. */
interface SessionSnapshot {
  key: string;
  sessionId: string;
  title?: string;
  messages: MessageItem[];
  activeTurnId?: string | null;
  status?: SessionRuntimeStatus;
  tools?: string[];
  capability?: string | null;
  workspaceMode?: WorkspaceMode | null;
  knowledgeBases?: string[];
  llmSelection?: LLMSelection | null;
  masteryPathId?: string | null;
  masterySessionMode?: string | null;
  workspaceId?: string | null;
  courseId?: string;
  personaSelection?: string;
  resourceSelection?: ResourceSelection;
  language?: string;
  replyLanguageOverride?: string | null;
  selectedBranches?: Record<string, number>;
  serverControls?: MessageControls;
}

type Action =
  | { type: "SET_TOOLS"; tools: string[] }
  | { type: "SET_CAPABILITY"; cap: string | null }
  | { type: "SET_KB"; kbs: string[] }
  | { type: "SET_LLM_SELECTION"; selection: LLMSelection | null; key?: string }
  // ``key`` targets a specific conversation 鈥?a backend push belongs to the
  // session that produced it, which may no longer be the selected one. The
  // composer omits it and means "the one on screen".
  | { type: "SET_MASTERY_PATH_ID"; masteryPathId: string | null; key?: string }
  | { type: "SET_MASTERY_SESSION_MODE"; mode: string | null; key?: string }
  | { type: "SET_COURSE_ID"; courseId: string }
  | { type: "SET_PERSONA_SELECTION"; persona: string }
  | { type: "SET_RESOURCE_SELECTION"; selection: ResourceSelection }
  | { type: "SET_UNSENT_CONTROLS"; key: string; controls: UnsentControl[] }
  | { type: "SET_LANGUAGE"; lang: string }
  | { type: "SET_REPLY_LANGUAGE_OVERRIDE"; key: string; language: string | null }
  | {
      type: "ADD_USER_MSG";
      key: string;
      content: string;
      capability?: string | null;
      attachments?: MessageAttachment[];
      requestSnapshot?: MessageRequestSnapshot;
      parentMessageId?: number | null;
      failedSubmissionId?: string;
    }
  | { type: "SET_SUBMISSION_PERSISTENCE"; key: string; submissionId: string; saved: boolean }
  | { type: "POP_LAST_ASSISTANT"; key: string }
  | {
      type: "RESTORE_ASSISTANT";
      key: string;
      message: MessageItem;
      /** Where a displaced branch answer stood, and the question's branch
       *  choice before its regeneration selected the new reply. */
      restoreAt?: number;
      priorChoice?: number;
    }
  /** Hide the rendered answer a branch regeneration replaces. */
  | { type: "DISPLACE_BRANCH_ANSWER"; key: string; answer: MessageItem }
  | {
      type: "STREAM_START";
      key: string;
      startedAt: number;
      /** The mode this turn runs in. "Quiz me on this page" runs a quiz while
       *  the composer stays in chat, and the reply is drawn by its own mode. */
      capability: string;
      /** The question a regenerated reply answers (not the flat tail). */
      replyParent?: number | null;
    }
  | { type: "STREAM_TOUCH"; key: string }
  | { type: "STREAM_CONNECTION"; key: string; turnId: string; connection: "recovering" | "connected" }
  | { type: "STREAM_EVENT"; key: string; event: StreamEvent }
  | {
      type: "STREAM_END";
      key: string;
      status?: SessionRuntimeStatus;
      errorMessage?: string;
      turnId?: string | null;
      /** The turn never left this tab: the WebSocket could not connect, so
       *  the server never saw the user's message (#1594). */
      submissionFailed?: boolean;
      /** Stable failure code for the learner-failure owner (never shown). */
      failureCode?: string;
      /** The DONE's `auto_retry: false` / `side_effects: true`, kept on the
       *  terminal error so no silent retry repeats this turn's work. */
      recovery?: { auto_retry?: false; side_effects?: true };
      /** The DONE of a turn whose question still waits (ADR 0049). It stays
       *  with the answer, so that the card is answerable at once. */
      openQuestion?: StreamEvent;
    }
  | {
      type: "BIND_SERVER_SESSION";
      key: string;
      sessionId: string;
      turnId?: string | null;
      /** The mode of a turn that no message of the learner asks for. */
      continues?: string;
    }
  | ({ type: "LOAD_SESSION" } & SessionSnapshot)
  | ({ type: "REVALIDATE_SESSION" } & SessionSnapshot)
  | { type: "SELECT_SESSION"; key: string }
  | { type: "SET_SESSION_TITLE"; key: string; title: string }
  | { type: "ADD_TO_ANSWER"; key: string; event: StreamEvent }
  | {
      type: "RECONCILE_TURN";
      key: string;
      turnId?: string | null;
      userMessageId?: number | null;
      assistantMessageId?: number | null;
    }
  | {
      type: "SET_MESSAGE_TRACE";
      key: string;
      messageId: number;
      events: StreamEvent[];
      trace: MessageTraceMetadata;
    }
  | {
      type: "SETTLE_MESSAGE_TRACE";
      key: string;
      messageId: number;
      turnId: string | null;
    }
  /** `deleted` is what the server deleted with it. */
  /** `deleted`: the question and every answer that went with it. */
  | { type: "DELETE_TURN"; key: string; deleted: number[] }
  | {
      type: "NEW_SESSION";
      key: string;
      configuration?: SessionConfiguration;
    }
  | {
      type: "CONFIGURE_SESSION";
      key?: string;
      configuration: SessionConfiguration;
    }
  | { type: "DISCARD_UNSENT"; key: string; submissionId: string }
  | { type: "DISCARD_STALE_MASTERY"; key: string; submissionId: string }
  | { type: "ENSURE_DRAFT_SESSION"; key: string; failedRecords?: FailedSubmissionRecord[] }
  | {
      type: "SET_SELECTED_BRANCH";
      key: string;
      parentKey: string;
      childId: number;
    }
  | {
      type: "REPLACE_SELECTED_BRANCHES";
      key: string;
      selectedBranches: Record<string, number>;
    }
  | { type: "BUMP_SIDEBAR_REFRESH" };

function createSessionEntry(
  key: string,
  sessionId: string | null = null,
): SessionEntry {
  return {
    key,
    sessionId,
    sessionTitle: "",
    enabledTools: [],
    activeCapability: null,
    workspaceMode: null,
    knowledgeBases: [],
    llmSelection: null,
    masteryPathId: null,
    masterySessionMode: null,
    workspaceId: activeWorkspaceId() || null,
    courseId: "",
    personaSelection: "",
    resourceSelection: emptyResourceSelection(),
    messages: [],
    isStreaming: false,
    currentStage: "",
    language:
      typeof window === "undefined" ? "en" : readStoredResponseLanguage(),
    replyLanguageOverride: null,
    status: "idle",
    activeTurnId: null,
    lastSeq: 0,
    updatedAt: Date.now(),
    selectedBranches: {},
    lastTurnFailed: false,
    submissionFailed: false,
    submissionNeedsReview: false,
    submissionNotSaved: false,
  };
}

/**
 * Best effort Stop: the HTTP endpoint cancels every active turn in the
 * session, so the backend is not left running when a websocket send is lost.
 * The shared client scopes it to the task's workspace.
 */
function cancelSessionTurns(sessionId: string): void {
  void apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/cancel`, {
    method: "POST",
    skipAuthRedirect: true,
  }).catch(() => undefined);
}

/** Unsent first turns are stored per workspace: the explicit one when the
 *  draft names it (the URL can still name the previous workspace). */
function draftFailedSubmissionKey(workspaceId?: string | null): string {
  return `draft:${workspaceId || activeWorkspaceId() || "general"}`;
}

/** Records of one workspace's draft key. Older records filed under the
 *  wrong workspace stay intact but are never shown in this one. */
function draftFailedSubmissions(workspaceId?: string | null): FailedSubmissionRecord[] {
  const key = draftFailedSubmissionKey(workspaceId);
  return readFailedSubmissions(key).filter((record) => {
    const snapshot = record.requestSnapshot as { workspaceId?: string | null } | null;
    return snapshot?.workspaceId === undefined ||
      draftFailedSubmissionKey(snapshot.workspaceId) === key;
  });
}

function restoredFailedMessage(
  record: FailedSubmissionRecord,
  parentMessageId: number | null,
): MessageItem {
  const stored = record.requestSnapshot;
  const base: Record<string, unknown> =
    typeof stored === "object" && stored !== null
      ? (stored as Record<string, unknown>)
      : {};
  const snapshot = {
    ...base,
    content: record.content,
    enabledTools: Array.isArray(base.enabledTools) ? base.enabledTools : [],
    knowledgeBases: Array.isArray(base.knowledgeBases) ? base.knowledgeBases : [],
    language: typeof base.language === "string" ? base.language : "en",
  } as MessageRequestSnapshot;
  return {
    id: nextOptimisticId(),
    role: "user",
    content: record.content,
    capability: record.capability,
    parentMessageId,
    ...(snapshot.attachments?.length ? { attachments: snapshot.attachments } : {}),
    requestSnapshot: snapshot,
    failedSubmission: true,
    failedSubmissionNeedsReview: record.retryRequiresReview,
    failedSubmissionId: record.submissionId,
    ...(record.refusalCode ? { failedSubmissionCode: record.refusalCode } : {}),
  };
}

function ensureSelectedSession(state: ProviderState): SessionEntry {
  if (state.selectedKey && state.sessions[state.selectedKey]) {
    return state.sessions[state.selectedKey];
  }
  return createSessionEntry("draft");
}

function updateSelectedSession(
  state: ProviderState,
  updater: (session: SessionEntry) => SessionEntry,
): ProviderState {
  const current = ensureSelectedSession(state);
  const key = state.selectedKey || current.key;
  const nextSession = updater(current);
  return {
    ...state,
    selectedKey: key,
    sessions: {
      ...state.sessions,
      [key]: nextSession,
    },
  };
}

function applySessionConfiguration(
  session: SessionEntry,
  configuration?: SessionConfiguration,
): SessionEntry {
  if (!configuration) return session;
  return {
    ...session,
    activeCapability:
      configuration.capability !== undefined
        ? configuration.capability
        : session.activeCapability,
    workspaceMode:
      configuration.workspaceMode !== undefined
        ? configuration.workspaceMode
        : session.workspaceMode,
    knowledgeBases:
      configuration.knowledgeBases !== undefined
        ? [...configuration.knowledgeBases]
        : session.knowledgeBases,
    masteryPathId:
      configuration.masteryPathId !== undefined
        ? configuration.masteryPathId
        : session.masteryPathId,
    masterySessionMode:
      configuration.masterySessionMode !== undefined
        ? configuration.masterySessionMode
        : session.masterySessionMode,
    workspaceId: configuration.workspaceId !== undefined ? configuration.workspaceId : session.workspaceId,
    courseId:
      configuration.courseId !== undefined
        ? configuration.courseId
        : session.courseId,
    enabledTools:
      configuration.enabledTools !== undefined
        ? [...configuration.enabledTools]
        : session.enabledTools,
    updatedAt: Date.now(),
  };
}

/** Add an empty session under ``key`` and make it the selected one. */
function selectFreshDraft(
  state: ProviderState,
  key: string,
  configuration?: SessionConfiguration,
): ProviderState {
  const MAX_CACHED_SESSIONS = 20;
  const nextSessions = {
    ...state.sessions,
    [key]: applySessionConfiguration(createSessionEntry(key), configuration),
  };
  const keys = Object.keys(nextSessions);
  if (keys.length > MAX_CACHED_SESSIONS) {
    const evictable = keys
      .filter((k) => k !== key && nextSessions[k].status !== "running")
      .sort((a, b) => nextSessions[a].updatedAt - nextSessions[b].updatedAt);
    const toRemove = evictable.slice(0, keys.length - MAX_CACHED_SESSIONS);
    for (const k of toRemove) delete nextSessions[k];
  }
  return { ...state, selectedKey: key, sessions: nextSessions };
}

function isSameTurnEvent(a: StreamEvent, b: StreamEvent): boolean {
  const aSeq = Number(a.seq || 0);
  const bSeq = Number(b.seq || 0);
  if (aSeq <= 0 || bSeq <= 0 || aSeq !== bSeq) return false;
  const aTurn = a.turn_id || "";
  const bTurn = b.turn_id || "";
  return Boolean(aTurn && bTurn && aTurn === bTurn);
}

function reducer(state: ProviderState, action: Action): ProviderState {
  switch (action.type) {
    case "SET_TOOLS":
      return updateSelectedSession(state, (session) => ({
        ...session,
        enabledTools: action.tools,
      }));
    case "SET_CAPABILITY":
      return updateSelectedSession(state, (session) => ({
        ...session,
        activeCapability: action.cap,
      }));
    case "SET_KB":
      return updateSelectedSession(state, (session) => ({
        ...session,
        knowledgeBases: action.kbs,
      }));
    case "SET_LLM_SELECTION":
      if (action.key) {
        const target = state.sessions[action.key];
        if (!target) return state;
        return { ...state, sessions: { ...state.sessions, [action.key]: { ...target, llmSelection: action.selection } } };
      }
      return updateSelectedSession(state, (session) => ({
        ...session,
        llmSelection: action.selection,
      }));
    case "SET_MASTERY_SESSION_MODE": {
      // ``key`` targets the conversation that produced the change: a backend
      // push belongs to the session it came from, which may no longer be the
      // one on screen. The mode buttons omit it and mean "the one I am in".
      if (!action.key) {
        return updateSelectedSession(state, (session) => ({
          ...session,
          masterySessionMode: action.mode,
        }));
      }
      const target = state.sessions[action.key];
      if (!target) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: { ...target, masterySessionMode: action.mode },
        },
      };
    }
    case "SET_MASTERY_PATH_ID": {
      if (!action.key) {
        return updateSelectedSession(state, (session) => ({
          ...session,
          masteryPathId: action.masteryPathId,
        }));
      }
      const target = state.sessions[action.key];
      if (!target) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: { ...target, masteryPathId: action.masteryPathId },
        },
      };
    }
    case "SET_COURSE_ID":
      return updateSelectedSession(state, (session) => ({
        ...session,
        courseId: action.courseId,
      }));
    case "SET_PERSONA_SELECTION":
      return updateSelectedSession(state, (session) => ({
        ...session,
        personaSelection: action.persona,
      }));
    case "SET_RESOURCE_SELECTION":
      return updateSelectedSession(state, (session) => ({
        ...session,
        resourceSelection: action.selection,
      }));
    case "SET_UNSENT_CONTROLS": {
      const session = state.sessions[action.key];
      if (!session) return state;
      const changed = Object.fromEntries(action.controls.map(({ name, value }) => [name, value]));
      return {
        ...state,
        sessions: { ...state.sessions, [action.key]: { ...session, ...changed } },
      };
    }
    case "SET_LANGUAGE":
      return updateSelectedSession(state, (session) => ({
        ...session,
        language: session.replyLanguageOverride ?? action.lang,
      }));
    case "SET_REPLY_LANGUAGE_OVERRIDE": {
      const session = state.sessions[action.key];
      if (!session) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            replyLanguageOverride: action.language,
            language: action.language ?? readStoredResponseLanguage(),
          },
        },
      };
    }
    case "ADD_USER_MSG": {
      const session =
        state.sessions[action.key] ?? createSessionEntry(action.key);
      const userId = nextOptimisticId();
      const parentId =
        action.parentMessageId === undefined ? null : action.parentMessageId;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            messages: [
              ...session.messages,
              {
                id: userId,
                role: "user",
                content: action.content,
                capability: action.capability || "",
                parentMessageId: parentId,
                ...(action.attachments?.length
                  ? { attachments: action.attachments }
                  : {}),
                ...(action.requestSnapshot
                  ? { requestSnapshot: action.requestSnapshot }
                  : {}),
                ...(action.failedSubmissionId
                  ? { failedSubmissionId: action.failedSubmissionId }
                  : {}),
              },
            ],
            selectedBranches: selectChildBranch(
              session.selectedBranches,
              parentId,
              userId,
            ),
            serverControls: messageControls(session),
            updatedAt: Date.now(),
          },
        },
      };
    }
    case "SET_SUBMISSION_PERSISTENCE": {
      const session = state.sessions[action.key];
      if (!session) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            messages: session.messages.map((message) =>
              message.failedSubmissionId === action.submissionId
                ? { ...message, failedSubmissionNotSaved: !action.saved }
                : message),
          },
        },
      };
    }
    case "DISCARD_STALE_MASTERY": {
      // Admission created no turn. Match this start's local pair even if
      // Stop has already removed its empty assistant and flagged the user.
      const session = state.sessions[action.key];
      if (!session || session.activeTurnId) return state;
      const last = session.messages.at(-1);
      const placeholder = last?.role === "assistant" && !last.content &&
        !last.events?.length && typeof last.id === "number" && last.id < 0;
      const user = placeholder ? session.messages.at(-2) : last;
      if (user?.role !== "user" || typeof user.id !== "number" || user.id >= 0 ||
          user.failedSubmissionId !== action.submissionId ||
          (placeholder ? last?.parentMessageId !== user.id : !user.failedSubmission)) return state;
      const rest = withoutUnsentTail(placeholder ? session.messages.slice(0, -1) : session.messages);
      const selectedBranches = { ...session.selectedBranches };
      for (const [parent, child] of Object.entries(selectedBranches)) {
        if (child === user.id) delete selectedBranches[parent];
      }
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            messages: rest.messages,
            selectedBranches,
            isStreaming: false,
            currentStage: "",
            status: rest.failed ? "failed" : "idle",
            updatedAt: Date.now(),
          },
        },
      };
    }
    case "DISCARD_UNSENT": {
      const session = state.sessions[action.key];
      const tail = session?.messages.at(-1);
      if (!session || session.isStreaming || !tail?.failedSubmission ||
          tail.failedSubmissionId !== action.submissionId) return state;
      const rest = withoutUnsentTail(session.messages);
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            messages: rest.messages,
            status: rest.failed ? "failed" : "idle",
          },
        },
      };
    }
    case "POP_LAST_ASSISTANT": {
      const session = state.sessions[action.key];
      if (!session || session.messages.length === 0) return state;
      const last = session.messages[session.messages.length - 1];
      if (last.role !== "assistant") return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            messages: session.messages.slice(0, -1),
            updatedAt: Date.now(),
          },
        },
      };
    }
    case "RESTORE_ASSISTANT": {
      // Revert an optimistic POP_LAST_ASSISTANT when the server rejects a
      // regenerate request (e.g. ``regenerate_busy``), so the user doesn't
      // silently lose their last reply.
      const session = state.sessions[action.key];
      if (!session) return state;
      // Admission and transport failures can attach an error to the
      // optimistic placeholder before rollback. It is still the retry's
      // bubble, so discard it rather than leaving two assistant rows. A
      // displaced branch answer goes back to where it stood, and the branch
      // choice that pointed at the placeholder is undone.
      const restored = restoreDisplacedAnswer(
        session.messages,
        session.selectedBranches,
        {
          message: action.message,
          restoreAt: action.restoreAt,
          priorChoice: action.priorChoice,
        },
      );
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            messages: restored.messages,
            selectedBranches: restored.selectedBranches,
            updatedAt: Date.now(),
          },
        },
      };
    }
    case "DISPLACE_BRANCH_ANSWER": {
      const session = state.sessions[action.key];
      if (!session) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            messages: session.messages.filter((message) => message !== action.answer),
          },
        },
      };
    }
    case "STREAM_START": {
      const session =
        state.sessions[action.key] ?? createSessionEntry(action.key);
      const existing = session.messages ?? [];
      // A retry (or the next message) is underway, so the trailing user row
      // is being submitted again 鈥?drop the unsent marker for the attempt
      // in flight; a failing attempt re-flags it on STREAM_END (#1594).
      const flaggedTail = existing[existing.length - 1];
      const unflagged =
        flaggedTail?.role === "user" && flaggedTail.failedSubmission
          ? [
              ...existing.slice(0, -1),
              { ...flaggedTail, failedSubmission: false },
            ]
          : existing;
      // Chain the placeholder assistant onto whatever message currently
      // sits at the tip 鈥?this is normally the user row just added by
      // ADD_USER_MSG (possibly an optimistic negative id during an edit).
      const tip = unflagged.length > 0 ? unflagged[unflagged.length - 1] : null;
      const replyId = nextOptimisticId();
      const replyParent =
        action.replyParent !== undefined ? action.replyParent : tip?.id ?? null;
      const selectedBranches = action.replyParent !== undefined
        ? selectReplyBranch(session.selectedBranches, unflagged, action.replyParent, replyId)
        : session.selectedBranches;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            isStreaming: true,
            replyRecovery: undefined,
            status: "running",
            // Sequence numbers belong to one turn, not the conversation.
            // Reusing the previous turn's cursor when answering ask_user
            // makes the transport drop the new turn's reply and done frames.
            activeTurnId: null,
            lastSeq: 0,
            selectedBranches,
            messages: [
              ...unflagged,
              {
                id: replyId,
                role: "assistant",
                content: "",
                rawContent: "",
                events: [],
                // Include connection and provider latency before the first frame (#1435).
                trace: { started_at: action.startedAt },
                capability: action.capability,
                parentMessageId: replyParent,
              },
            ],
            updatedAt: Date.now(),
          },
        },
      };
    }
    case "STREAM_CONNECTION": {
      const session = state.sessions[action.key];
      if (!session?.isStreaming || session.activeTurnId !== action.turnId) return state;
      // Opening a socket is not proof that the turn has caught up. Keep the
      // notice until a new frame arrives, without resetting the idle clock.
      if (action.connection === "connected" && !session.replyRecovery) return state;
      const replyRecovery = action.connection === "recovering" ? "reconnecting" : "resuming";
      if (session.replyRecovery === replyRecovery) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: { ...session, replyRecovery },
        },
      };
    }
    case "STREAM_TOUCH": {
      const session = state.sessions[action.key];
      if (!session) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: { ...session, updatedAt: Date.now() },
        },
      };
    }
    case "STREAM_EVENT": {
      // If the session entry has been removed (e.g., BIND_SERVER_SESSION
      // just renamed ``draft_X`` to a real id but a stray event still
      // targets the old key), drop the event rather than synthesise an
      // orphan session with no user message 鈥?that would scrub the
      // user's just-sent bubble from view.
      if (!state.sessions[action.key]) return state;
      const session = state.sessions[action.key];
      const msgs = [...session.messages];
      // A restored waiting-input turn is idle until the server confirms
      // its reply was consumed. Resume that same turn without resetting
      // the replay cursor or inserting a second assistant message.
      const resumedReply = !session.isStreaming &&
        action.event.metadata?.ask_user_resolved === true &&
        !!session.activeTurnId && action.event.turn_id === session.activeTurnId &&
        (action.event.seq || 0) > session.lastSeq;
      let last = msgs[msgs.length - 1];
      if (last?.role !== "assistant") {
        msgs.push({
          id: nextOptimisticId(),
          role: "assistant",
          content: "",
          rawContent: "",
          events: [],
          // The question knows the mode of its turn; the composer may differ.
          capability: last?.capability ?? session.activeCapability ?? "",
          parentMessageId: last?.id ?? null,
        });
        last = msgs[msgs.length - 1];
      }
      if (
        (last?.events || []).some((event) =>
          isSameTurnEvent(event, action.event),
        )
      ) {
        return state;
      }
      const events = [...(last?.events || []), action.event];
      const language = session.language;
      let rawContent = last?.rawContent ?? last?.content ?? "";
      let content = last?.content ?? "";
      if (isRetractionMarker(action.event)) {
        // A capability rejected this round after it had already streamed:
        // drop its text from the answer 鈥?it stays in the trace. Recompute
        // from immutable event content, never from display text.
        rawContent = recomputeAnswerContent(events);
        content = repairChineseEmphasis(rawContent, language);
      } else if (shouldAppendEventContent(action.event)) {
        const delta = action.event.content;
        rawContent += delta;
        content = appendWithEmphasisRepair(content, delta, rawContent, language);
      }
      // Any other event (progress, tool rows, stage markers) leaves the text
      // alone, so it reuses the display string as-is. Re-deriving it here was
      // running the Chinese emphasis repair over the whole reply for events
      // that could not have changed a character of it.
      const capability = last?.capability ?? session.activeCapability ?? "";
      msgs[msgs.length - 1] = {
        ...(last || { role: "assistant", content: "" }),
        content,
        rawContent,
        events,
        capability,
        ...(resumedReply && last?.trace
          ? { trace: { ...last.trace, ended_at: undefined } }
          : {}),
        resolvedModel: last?.resolvedModel ?? publicResolvedModel(action.event.metadata?.resolved_model),
      };
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            messages: msgs,
            ...(resumedReply ? { isStreaming: true, status: "running" as const } : {}),
            replyRecovery: action.event.turn_id === session.activeTurnId &&
              (action.event.seq ?? 0) > session.lastSeq ? undefined : session.replyRecovery,
            currentStage:
              action.event.type === "stage_start"
                ? action.event.stage
                : action.event.type === "stage_end"
                  ? ""
                  : session.currentStage,
            activeTurnId: action.event.turn_id || session.activeTurnId,
            lastSeq:
              action.event.turn_id &&
              action.event.turn_id !== session.activeTurnId
                ? action.event.seq || 0
                : Math.max(session.lastSeq, action.event.seq || 0),
            updatedAt: Date.now(),
          },
        },
      };
    }
    case "STREAM_END": {
      const ending = state.sessions[action.key];
      // A submission the server never received (#1594): drop the empty
      // STREAM_START placeholder so the failure cannot read as an assistant
      // reply that errored, and flag the optimistic user row as unsent
      // instead. The connection error surfaces next to the composer, retry
      // rides on the flagged row's request snapshot. Only this submission's
      // own optimistic row qualifies 鈥?a regenerate or ask_user reply that
      // cannot connect falls through to the standard failed handling below,
      // where its user row is a row the server already holds.
      if (action.submissionFailed && ending) {
        const messages = [...ending.messages];
        const placeholder = messages[messages.length - 1];
        const candidate =
          placeholder?.role === "assistant" &&
          !placeholder.content &&
          !(placeholder.events ?? []).length
            ? messages[messages.length - 2]
            : undefined;
        if (
          candidate?.role === "user" &&
          typeof candidate.id === "number" &&
          candidate.id < 0
        ) {
          messages.pop();
          messages[messages.length - 1] = {
            ...candidate,
            failedSubmission: true,
            failedSubmissionCode: action.failureCode,
          };
          return {
            ...state,
            sessions: {
              ...state.sessions,
              [action.key]: {
                ...ending,
                messages,
                isStreaming: false,
                replyRecovery: undefined,
                currentStage: "",
                status: action.status ?? "failed",
                activeTurnId: null,
                updatedAt: Date.now(),
              },
            },
            sidebarRefreshToken: state.sidebarRefreshToken + 1,
          };
        }
      }
      // Settle the trailing line: during streaming the emphasis repair runs
      // only when a newline completes a line, so the last one is still raw.
      const settled = (() => {
        if (!ending?.messages?.length) return ending?.messages ?? [];
        const messages = [...ending.messages];
        const last = messages[messages.length - 1];
        if (last?.role !== "assistant") return messages;
        const raw = last.rawContent ?? last.content ?? "";
        const repaired = repairChineseEmphasis(raw, ending.language);
        const trace =
          ending.isStreaming && last.trace?.started_at != null
            ? { ...last.trace, ended_at: Date.now() / 1000 }
            : last.trace;
        let events = last.events ?? [];
        if (
          ["cancelled", "failed", "rejected"].includes(action.status ?? "") &&
          !events.some((event) => event.type === "error" && event.metadata?.turn_terminal)
        ) {
          events = [...events, {
            type: "error",
            source: "transport",
            stage: "",
            content: action.errorMessage ?? [...events].reverse().find((event) => event.type === "error")?.content ?? "",
            timestamp: Date.now() / 1000,
            metadata: {
              turn_terminal: true,
              status: action.status,
              retryable: action.status !== "cancelled",
              ...(action.failureCode ? { error_code: action.failureCode } : {}),
              ...(action.recovery ?? {}),
            },
          }];
        } else if (action.recovery && Object.keys(action.recovery).length) {
          // The server's ERROR came first; its DONE may still forbid a retry.
          // Only ever tighten: a later event never re-allows a silent retry.
          let index = -1;
          for (let i = events.length - 1; i >= 0; i -= 1) {
            if (events[i].type === "error" && events[i].metadata?.turn_terminal) {
              index = i;
              break;
            }
          }
          if (index >= 0) {
            events = [...events];
            events[index] = {
              ...events[index],
              metadata: { ...(events[index].metadata ?? {}), ...action.recovery },
            };
          }
        }
        if (action.openQuestion) events = [...events, action.openQuestion];
        if (repaired === last.content && trace === last.trace && events === last.events) return messages;
        messages[messages.length - 1] = { ...last, content: repaired, trace, events };
        return messages;
      })();
      const endedTurnId = action.turnId || ending?.activeTurnId || null;
      // A completed turn can still own an unanswered card (for example, a
      // replay/sentinel race). Keep its address so submit_user_reply can
      // reach the backend waiter instead of failing the visible card.
      const pendingAskUser =
        action.status === "completed" &&
        hasPendingAskUserInMessages(settled, endedTurnId);
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...(state.sessions[action.key] ?? createSessionEntry(action.key)),
            messages: settled,
            isStreaming: false,
            replyRecovery: undefined,
            currentStage: "",
            status: action.status ?? "completed",
            activeTurnId:
              action.status === "running" || pendingAskUser
                ? action.turnId ||
                  state.sessions[action.key]?.activeTurnId ||
                  null
                : null,
            updatedAt: Date.now(),
          },
        },
        sidebarRefreshToken: state.sidebarRefreshToken + 1,
      };
    }
    case "BIND_SERVER_SESSION": {
      const current =
        state.sessions[action.key] ?? createSessionEntry(action.key);
      const targetKey = action.sessionId;
      const existing = state.sessions[targetKey];
      const merged: SessionEntry = {
        ...(existing ?? current),
        ...current,
        key: targetKey,
        sessionId: action.sessionId,
        sessionTitle: current.sessionTitle || existing?.sessionTitle || "",
        activeTurnId: action.turnId || current.activeTurnId,
        lastSeq:
          action.turnId && action.turnId !== current.activeTurnId
            ? 0
            : current.lastSeq,
        status: current.isStreaming ? "running" : current.status,
        updatedAt: Date.now(),
      };
      const last = current.messages.at(-1);
      if (action.continues && last?.role === "assistant" && (last.id ?? 0) > 0 &&
          last.trace?.turn_id !== action.turnId) {
        // The conversation was opened while a report was being written: its
        // events are not a part of the answer that was given before it.
        merged.messages = [...current.messages, {
          id: nextOptimisticId(),
          role: "assistant",
          content: "",
          rawContent: "",
          events: [],
          capability: action.continues,
          parentMessageId: tipMessageId(
            buildVisiblePath(current.messages, current.selectedBranches).messages,
          ),
        }];
      }
      const nextSessions = { ...state.sessions };
      delete nextSessions[action.key];
      nextSessions[targetKey] = merged;
      return {
        ...state,
        selectedKey:
          state.selectedKey === action.key ? targetKey : state.selectedKey,
        sessions: nextSessions,
        sidebarRefreshToken: state.sidebarRefreshToken + 1,
      };
    }
    case "SELECT_SESSION": {
      // Show a session we already hold in memory. No fetch, no spinner 鈥?      // the pair to ``REVALIDATE_SESSION``, which refreshes it afterwards.
      if (!state.sessions[action.key]) return state;
      if (state.selectedKey === action.key) return state;
      return { ...state, selectedKey: action.key };
    }
    case "LOAD_SESSION":
    case "REVALIDATE_SESSION": {
      if (action.type === "REVALIDATE_SESSION") {
        // Second line of defence: ``loadSession`` already drops a revalidate
        // whose session went live, but the check belongs here too so no
        // background snapshot can ever clobber a streaming turn.
        const local = state.sessions[action.key];
        if (!local || local.isStreaming || local.status === "running") {
          return state;
        }
      }
      const existing =
        state.sessions[action.key] ??
        createSessionEntry(action.key, action.sessionId);
      return {
        ...state,
        selectedKey:
          action.type === "LOAD_SESSION" ? action.key : state.selectedKey,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...existing,
            key: action.key,
            sessionId: action.sessionId,
            sessionTitle:
              action.title !== undefined ? action.title : existing.sessionTitle,
            enabledTools: action.tools ?? existing.enabledTools,
            activeCapability:
              action.capability !== undefined
                ? action.capability
                : existing.activeCapability,
            workspaceMode:
              action.workspaceMode !== undefined
                ? action.workspaceMode
                : existing.workspaceMode,
            knowledgeBases: action.knowledgeBases ?? existing.knowledgeBases,
            llmSelection:
              action.llmSelection !== undefined
                ? action.llmSelection
                : existing.llmSelection,
            masteryPathId:
              action.masteryPathId !== undefined
                ? action.masteryPathId
                : existing.masteryPathId,
            masterySessionMode:
              action.masterySessionMode !== undefined
                ? action.masterySessionMode
                : existing.masterySessionMode,
            workspaceId: action.workspaceId !== undefined ? action.workspaceId : existing.workspaceId,
            courseId:
              action.courseId !== undefined
                ? action.courseId
                : existing.courseId,
            personaSelection:
              action.personaSelection !== undefined
                ? action.personaSelection
                : existing.personaSelection,
            resourceSelection:
              action.resourceSelection !== undefined
                ? action.resourceSelection
                : existing.resourceSelection,
            serverControls: action.serverControls ?? existing.serverControls,
            messages: action.messages,
            isStreaming: (action.status || "idle") === "running",
            replyRecovery: undefined,
            currentStage: "",
            activeTurnId: action.activeTurnId || null,
            // Loaded messages contain only a trace preview. Replay the live
            // turn from the start rather than trusting a cached cursor.
            lastSeq: 0,
            status: action.status || "idle",
            language: action.language ?? existing.language,
            replyLanguageOverride:
              action.replyLanguageOverride !== undefined
                ? action.replyLanguageOverride
                : existing.replyLanguageOverride,
            selectedBranches:
              action.selectedBranches ?? existing.selectedBranches,
            updatedAt: Date.now(),
          },
        },
      };
    }
    case "SET_SESSION_TITLE": {
      const session = state.sessions[action.key];
      if (!session) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            sessionTitle: action.title,
            updatedAt: Date.now(),
          },
        },
        sidebarRefreshToken: state.sidebarRefreshToken + 1,
      };
    }
    case "ADD_TO_ANSWER": {
      const session = state.sessions[action.key];
      const messages = session && addToAnswer(session.messages, action.event);
      if (!session || !messages || messages === session.messages) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: { ...session, messages, updatedAt: Date.now() },
        },
      };
    }
    case "RECONCILE_TURN": {
      // Swap the finished turn's optimistic (negative) message ids for the
      // persisted ids carried on the ``done`` event. This replaces the old
      // "refetch the whole session after every turn" reconcile, whose
      // hydrate + normalize + full re-render froze the tab for seconds on
      // long conversations.
      const session = state.sessions[action.key];
      if (!session) return state;
      const result = reconcileTurnIds(
        session.messages,
        session.selectedBranches,
        {
          turnId: action.turnId,
          userMessageId: action.userMessageId,
          assistantMessageId: action.assistantMessageId,
        },
      );
      if (!result.changed) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            messages: result.messages,
            selectedBranches: result.selectedBranches,
            updatedAt: Date.now(),
          },
        },
      };
    }
    case "SET_MESSAGE_TRACE": {
      const session = state.sessions[action.key];
      if (!session) return state;
      const messages = session.messages.map((message) =>
        message.id === action.messageId && message.role === "assistant"
          ? { ...message, events: action.events, trace: action.trace }
          : message,
      );
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: { ...session, messages, updatedAt: Date.now() },
        },
      };
    }
    case "SETTLE_MESSAGE_TRACE": {
      // The finished message trades its full event list for the compact
      // preview it keeps in memory. Done here, from the events the reducer
      // holds, rather than from a snapshot taken in the ``done`` handler: that
      // snapshot lags React's commit, and the last round's content, tool call
      // and card arrive in the same burst as ``done`` 鈥?a stale snapshot
      // settled the message on a trace without its card.
      const session = state.sessions[action.key];
      if (!session) return state;
      //
      // The compaction is deferred by one turn. The turn that just finished is
      // the one the reader is most likely to open, and trading its events for
      // a preview means the rows they were watching a second ago have to come
      // back from the server: the reasoning vanishes from the trace, the fetch
      // lands, and the whole block jumps. Keeping the newest turn whole costs
      // one turn's events and makes opening it instant; the turn before it is
      // compacted now instead, which is what bounds the memory.
      let changed = false;
      const messages = session.messages.map((message) => {
        const settleAction = traceSettleAction(message, action.messageId);
        if (settleAction === "skip") return message;
        changed = true;
        if (settleAction === "keep") {
          const settled = settleMessageTrace(
            message.events ?? [],
            action.turnId,
            message.trace,
          );
          return {
            ...message,
            // Measured now, over the full stream, exactly as before 鈥?only the
            // events are kept. ``truncated`` describes the preview that was
            // not taken, so leaving it set would send the reader on a fetch
            // for rows already in hand.
            trace: { ...settled.trace, truncated: false },
          };
        }
        return {
          ...message,
          ...settleMessageTrace(
            message.events ?? [],
            message.trace?.turn_id ?? "",
            message.trace,
          ),
        };
      });
      if (!changed) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: { ...session, messages, updatedAt: Date.now() },
        },
      };
    }
    case "SET_SELECTED_BRANCH": {
      const session = state.sessions[action.key];
      if (!session) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            selectedBranches: {
              ...session.selectedBranches,
              [action.parentKey]: action.childId,
            },
            updatedAt: Date.now(),
          },
        },
      };
    }
    case "REPLACE_SELECTED_BRANCHES": {
      const session = state.sessions[action.key];
      if (!session) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            selectedBranches: { ...action.selectedBranches },
            updatedAt: Date.now(),
          },
        },
      };
    }
    case "DELETE_TURN": {
      const session = state.sessions[action.key];
      if (!session) return state;
      const left = withoutTurn(session, action.deleted);
      if (left.messages.length === session.messages.length) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [action.key]: {
            ...session,
            ...left,
            isStreaming: false,
            replyRecovery: undefined,
            status: "idle",
            updatedAt: Date.now(),
          },
        },
        sidebarRefreshToken: state.sidebarRefreshToken + 1,
      };
    }
    case "BUMP_SIDEBAR_REFRESH":
      return {
        ...state,
        sidebarRefreshToken: state.sidebarRefreshToken + 1,
      };
    case "NEW_SESSION":
      return selectFreshDraft(state, action.key, action.configuration);
    case "CONFIGURE_SESSION": {
      const key = action.key || state.selectedKey;
      if (!key) return state;
      const session = state.sessions[key];
      if (!session) return state;
      return {
        ...state,
        sessions: {
          ...state.sessions,
          [key]: applySessionConfiguration(session, action.configuration),
        },
      };
    }
    // A chat page's child effect can create and configure a draft before this
    // provider's mount effect runs. Hydrate that empty draft in place; never
    // replace its configuration or a URL-selected server session. Repeated
    // mount effects are harmless once the failed rows have been attached.
    case "ENSURE_DRAFT_SESSION": {
      const fresh = state.selectedKey && state.sessions[state.selectedKey]
        ? state
        : selectFreshDraft(state, action.key);
      const selectedKey = fresh.selectedKey;
      if (!selectedKey || !action.failedRecords?.length) return fresh;
      const selected = fresh.sessions[selectedKey];
      if (selected.sessionId || selected.messages.length) return fresh;
      const messages: MessageItem[] = [];
      for (const record of action.failedRecords) {
        messages.push(restoredFailedMessage(record, messages.at(-1)?.id ?? null));
      }
      return {
        ...fresh,
        sessions: {
          ...fresh.sessions,
          [selectedKey]: {
            ...selected,
            messages,
            status: "failed",
          },
        },
      };
    }
    default:
      return state;
  }
}

const initialState: ProviderState = {
  selectedKey: null,
  sessions: {},
  sidebarRefreshToken: 0,
};

/**
 * How long after DONE to refetch the sidebar so a post-turn title shows up.
 *
 * The title is written *after* the turn finishes (see `title_service`), so the
 * sidebar refresh that `STREAM_END` already triggers necessarily runs before
 * the title exists 鈥?it re-reads the list and gets the placeholder that was
 * there all along, which is why a finished conversation could sit on "New
 * conversation" forever.
 *
 * The backend publishes the title as a post-DONE `session_meta` frame and the
 * client holds the socket open for it (above), so that is the primary path 鈥? * it was broken until the subscription stopped closing itself on DONE
 * (`TurnApplication.subscribe_turn`). This refetch stays as the belt to that
 * brace: a socket dropped between DONE and the title would otherwise lose it
 * with no second chance, and the cost is one list fetch per turn.
 */
const POST_DONE_TITLE_REFRESH_MS = 5_000;
/** A background refresh right after a turn settles waits for the settled
 *  state to render; a refresh is dropped while the turn still reads live. */
const SETTLED_REFRESH_DELAY_MS = 250;

interface ChatContextValue {
  state: ChatState;
  setTools: (tools: string[]) => void;
  setCapability: (cap: string | null) => void;
  setKBs: (kbs: string[]) => void;
  setLLMSelection: (selection: LLMSelection | null) => void;
  setMasteryPathId: (masteryPathId: string | null) => void;
  /** What this mastery conversation is doing 鈥?see lib/mastery-mode. */
  setMasterySessionMode: (mode: string | null) => void;
  setCourseId: (courseId: string) => void;
  setPersonaSelection: (persona: string) => void;
  setResourceSelection: (selection: ResourceSelection) => void;
  /** Put back what was chosen for the next message, once the server's controls are known. */
  restoreUnsentControls: (sessionId: string, controls: UnsentControl[]) => void;
  setLanguage: (lang: string) => void;
  setReplyLanguageOverride: (language: string | null) => Promise<void>;
  /** Resolves to false when nothing was sent. */
  sendMessage: (
    content: string,
    attachments?: OutgoingAttachment[],
    config?: Record<string, unknown>,
    notebookReferences?: NotebookReferencePayload[],
    historyReferences?: HistoryReferencePayload,
    options?: SendMessageOptions,
    questionNotebookReferences?: QuestionNotebookReferencePayload,
    persona?: string,
    memoryReferences?: MemoryReferencePayload,
  ) => void | Promise<boolean>;
  cancelStreamingTurn: () => void;
  /**
   * Deliver the user's reply for a turn that is paused on an
   * ``ask_user`` tool call. Sends the reply via the unified WS so the
   * backend can substitute it into the matching ``role=tool`` message
   * and resume the agentic loop on the **same** turn.
   *
   * Resolves with whether the reply actually reached a turn that was
   * waiting for it. A question card outlives the turn that asked it 鈥?a
   * backend restart drops the waiter while the card stays on screen, fully
   * interactive 鈥?so "did this land?" has to be answerable by whoever is
   * showing the card, or the learner is left watching a spinner that will
   * never resolve.
   *
   * Accepts a plain string (legacy single-question reply) or a
   * structured object with ``answers`` (v2 multi-question reply).
   */
  submitUserReply: (
    reply:
      | string
      | {
          text?: string;
          answers?: Array<{ questionId: string; text: string }>;
          /** The waiting-state version and turn the answering card was
           *  rendered for (a later question can look identical). */
          waiting_version?: number;
          waiting_turn_id?: string;
        },
  ) => Promise<boolean>;
  /** Why the last submitUserReply returned false, read once (null if it
   *  did not refuse): the composer keeps text meant for a card it could not
   *  answer instead of sending it as a new message. */
  takeReplyRefusal: () => ReplyRefusal | null;
  regenerateLastMessage: () => void;
  /** Re-send the last user message after a failed turn, preserving the
   *  original request snapshot (attachments, capability, tools, KB, etc.)
   *  so the new turn runs with the same context as the failed one. */
  resendLastMessage: () => void;
  /** Remove the unsent message at the end of the conversation. */
  discardUnsentMessage: () => void;
  deleteTurn: (messageId: number) => Promise<void>;
  /** Re-send a user message under a new branch (sibling of the original).
   *  Uses the composer's current capability / refs 鈥?only the text is
   *  taken from ``newContent``. Re-runs the turn from the original's
   *  parent context. Resolves to false when the new version could not be
   *  sent: the words are still the learner's. */
  editMessage: (messageId: number, newContent: string) => Promise<boolean>;
  /** Switch which sibling is currently visible at a branch point. */
  switchBranch: (parentMessageId: number | null, childId: number) => void;
  renameSessionTitle: (title: string) => Promise<void>;
  newSession: (configuration?: SessionConfiguration) => string;
  /** Apply route-owned preferences to an explicit loaded session (or the
   * selected draft). Dispatching by key keeps this safe immediately after
   * LOAD_SESSION, before React has committed a new context render. */
  configureSession: (
    configuration: SessionConfiguration,
    sessionKey?: string,
  ) => void;
  /** Fetch a session and apply it. Pass ``revalidate`` when the session is
   *  already on screen (see ``showCachedSession``): the snapshot is then
   *  dropped rather than applied if a turn started meanwhile. */
  loadSession: (
    sessionId: string,
    options?: { signal?: AbortSignal; revalidate?: boolean },
  ) => Promise<MessageItem[] | undefined>;
  /** Select an already-loaded session without fetching. Returns false when
   *  it isn't in memory, i.e. the caller must load it. */
  showCachedSession: (sessionId: string) => boolean;
  /** Lazily fetch one persisted turn trace and retain its compact preview.
   *  Rejects when the trace could not be read. */
  loadMessageTrace: (sessionId: string, messageId: number) => Promise<void>;
  /** Restore the compact preview when a full trace is collapsed. */
  releaseMessageTrace: (sessionId: string, messageId: number) => void;
  selectedSessionId: string | null;
  sessionStatuses: Record<string, SessionStatusSnapshot>;
  sidebarRefreshToken: number;
}

const ChatCtx = createContext<ChatContextValue | null>(null);

export function hydrateMessageAttachments(
  attachments: SessionMessage["attachments"],
): MessageAttachment[] {
  return Array.isArray(attachments)
    ? attachments.map((item) => ({
        type: item.type,
        filename: item.filename,
        base64: item.base64,
        url: item.url,
        mime_type: item.mime_type,
        id: item.id,
        extracted_text: item.extracted_text,
        ...(item.embedded ? { embedded: true } : {}),
        generated: item.generated,
        size_bytes: item.size_bytes,
        origin: item.origin,
        workspace_id: item.workspace_id,
        workspace_item_id: item.workspace_item_id,
        relative_path: item.relative_path,
        sha256: item.sha256,
        title: item.title,
        caption: item.caption,
      }))
    : [];
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter(
        (item): item is string => typeof item === "string" && item.length > 0,
      )
    : [];
}

function asLLMSelection(value: unknown): LLMSelection | null {
  const record = asRecord(value);
  const profileId =
    typeof record?.profile_id === "string" ? record.profile_id.trim() : "";
  const modelId =
    typeof record?.model_id === "string" ? record.model_id.trim() : "";
  return profileId && modelId
    ? { profile_id: profileId, model_id: modelId }
    : null;
}

/** A conversation without a question and the answers that went with it. */
function withoutTurn(
  session: Pick<SessionEntry, "messages" | "selectedBranches">,
  deletedIds: readonly number[],
): Pick<SessionEntry, "messages" | "selectedBranches"> {
  const ids = new Set(deletedIds);
  const deleted = new Set<MessageItem>();
  for (const row of session.messages) {
    if (row.id === undefined) continue;
    // A report that failed at once is a row of this page only.
    const unsaved = row.role === "assistant" && row.id < 0 && ids.has(row.parentMessageId ?? 0);
    if (!unsaved && !ids.has(row.id)) continue;
    ids.add(row.id);
    deleted.add(row);
  }
  return withoutMessages(session.messages, session.selectedBranches, deleted);
}

function normalizeSelectedBranches(value: unknown): Record<string, number> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const result: Record<string, number> = {};
  for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
    const n = typeof v === "number" ? v : Number(v);
    if (Number.isInteger(n) && n > 0) result[k] = n;
  }
  return result;
}

function asMemoryReferences(value: unknown): MemoryReferencePayload {
  return asStringArray(value).filter(
    (item): item is "summary" | "profile" =>
      item === "summary" || item === "profile",
  );
}

function asNotebookReferences(value: unknown): NotebookReferencePayload[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    const ref = asRecord(item);
    const notebookId =
      typeof ref?.notebook_id === "string" ? ref.notebook_id : "";
    const recordIds = asStringArray(ref?.record_ids);
    return notebookId && recordIds.length
      ? [{ notebook_id: notebookId, record_ids: recordIds }]
      : [];
  });
}

function asQuestionReferences(
  value: unknown,
): QuestionNotebookReferencePayload {
  return Array.isArray(value)
    ? value
        .map((item) => (typeof item === "number" ? item : Number(item)))
        .filter((item) => Number.isInteger(item))
    : [];
}

function hydrateRequestSnapshot(
  message: SessionMessage,
  content: string,
  attachments: MessageAttachment[],
): MessageRequestSnapshot | undefined {
  const metadata = asRecord(message.metadata);
  const stored = asRecord(
    metadata?.request_snapshot ?? metadata?.requestSnapshot,
  );
  if (!stored) return undefined;

  // The server takes the embedded pictures out of its documents again.
  const sent = attachments.filter((item) => !item.embedded);
  const snapshot: MessageRequestSnapshot = {
    content: typeof stored.content === "string" ? stored.content : content,
    capability:
      typeof stored.capability === "string"
        ? stored.capability
        : message.capability || "",
    workspaceMode: normalizeWorkspaceMode(
      stored.workspaceMode ?? stored.workspace_mode,
      stored.capability ?? message.capability,
    ),
    enabledTools: asStringArray(stored.enabledTools),
    knowledgeBases: asStringArray(stored.knowledgeBases),
    language: typeof stored.language === "string" ? stored.language : "en",
    ...(sent.length ? { attachments: sent } : {}),
  };

  const config = {
    ...(asRecord(stored.config) ?? {}),
    ...(typeof stored.consultPartnerId === "string" ? { consult_partner_id: stored.consultPartnerId } : {}),
    ...(typeof stored.partnerDiscussionGroupId === "string" ? { partner_discussion_group_id: stored.partnerDiscussionGroupId } : {}),
  };
  const notebookReferences = asNotebookReferences(stored.notebookReferences);
  const historyReferences = asStringArray(stored.historyReferences);
  const questionNotebookReferences = asQuestionReferences(
    stored.questionNotebookReferences,
  );
  const persona =
    typeof stored.persona === "string" && stored.persona.length > 0
      ? stored.persona
      : "";
  const memoryReferences = asMemoryReferences(stored.memoryReferences);
  const bookReferences = normalizeBookReferences(stored.bookReferences);
  const readingReferences = normalizeReadingReferences(
    stored.readingReferences,
  );
  const llmSelection = asLLMSelection(stored.llmSelection);
  const masteryPathId =
    typeof (stored.masteryPathId ?? stored.mastery_path_id) === "string"
      ? String(stored.masteryPathId ?? stored.mastery_path_id).trim()
      : "";
  const readingMaterialId = normalizeReadingMaterialId(
    stored.readingMaterialId ?? stored.reading_material_id,
  );
  const readingMaterialRevision = normalizeReadingMaterialRevision(
    stored.readingMaterialRevision ?? stored.reading_material_revision,
  );
  const timedMediaId =
    typeof (stored.timedMediaId ?? stored.timed_media_id) === "string"
      ? String(stored.timedMediaId ?? stored.timed_media_id).trim()
      : "";
  const readingSelection = asReadingSelection(stored.readingSelection);

  if (config && Object.keys(config).length) snapshot.config = config;
  if (notebookReferences.length)
    snapshot.notebookReferences = notebookReferences;
  if (historyReferences.length) snapshot.historyReferences = historyReferences;
  if (questionNotebookReferences.length) {
    snapshot.questionNotebookReferences = questionNotebookReferences;
  }
  if (bookReferences.length) snapshot.bookReferences = bookReferences;
  if (readingReferences.length) {
    snapshot.readingReferences = readingReferences;
  }
  if (persona) snapshot.persona = persona;
  if (memoryReferences.length) snapshot.memoryReferences = memoryReferences;
  if (llmSelection) snapshot.llmSelection = llmSelection;
  if (masteryPathId) snapshot.masteryPathId = masteryPathId;
  const masteryAnswer = asRecord(stored.masteryAnswer);
  if (typeof masteryAnswer?.question_id === "string" &&
      typeof masteryAnswer.text === "string") {
    snapshot.masteryAnswer = {
      question_id: masteryAnswer.question_id,
      text: masteryAnswer.text,
    };
  }
  const masterySkip = asRecord(stored.masterySkip);
  if (typeof masterySkip?.question_id === "string") {
    snapshot.masterySkip = { question_id: masterySkip.question_id };
  }
  if (readingMaterialId) {
    snapshot.readingMaterialId = readingMaterialId;
    if (readingMaterialRevision) {
      snapshot.readingMaterialRevision = readingMaterialRevision;
    }
  }
  if (timedMediaId) snapshot.timedMediaId = timedMediaId;
  if (readingSelection) snapshot.readingSelection = readingSelection;
  if (stored.capabilityOnce === true) snapshot.capabilityOnce = true;
  return snapshot;
}

function asReadingSelection(
  value: unknown,
): ReadingSelectionSnapshot | undefined {
  const record = asRecord(value);
  const quote = typeof record?.quote === "string" ? record.quote.trim() : "";
  if (!quote) return undefined;
  const locator = Number(record?.locator);
  return {
    quote,
    locator: Number.isSafeInteger(locator) && locator > 0 ? locator : 0,
  };
}

export type ReplyRefusal =
  | "no_question"
  | typeof QUESTION_OPEN
  | "stopping"
  | "stale_card"
  | "answered"
  | "permission_review";

/** The waiting version of the question on a conversation's visible tip. */
function waitingVersionForView(
  view: { messages: MessageItem[]; selectedBranches: Record<string, number>; activeTurnId: string | null } | undefined,
  checkPermission = false,
): number | null {
  if (!view?.activeTurnId) return null;
  const tip = buildVisiblePath(view.messages, view.selectedBranches).messages.at(-1);
  return waitingVersionOf(tip?.events, view.activeTurnId, checkPermission);
}

/** Wait a moment for the end of a turn that no longer takes replies. */
async function turnHasEnded(
  session: () => { activeTurnId: string | null; isStreaming: boolean } | undefined,
  turnId: string,
): Promise<boolean> {
  const running = () => {
    const now = session();
    return now?.isStreaming === true && now.activeTurnId === turnId;
  };
  for (const until = Date.now() + 5_000; running() && Date.now() < until;) {
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  return !running();
}

/** One turn's connection and what this tab knows about that turn. */
interface TurnRunner extends StartWatchHolder {
  key: string;
  client: UnifiedTurnClient;
  replyCommand?: {
    fingerprint: string;
    /** The question the delivery answers (pendingAskUserKeyInMessages). */
    question?: string | null;
    commandId: string;
    /** The in-flight delivery; a second click joins it. */
    pending?: Promise<boolean> | null;
  };
  /** The server turn this connection follows (set by its first event). */
  turn: string | null;
  /** Turns this connection followed before; their late events are dropped. */
  retiredTurns: Set<string>;
  /** A start/regenerate is waiting for its SESSION event. */
  starting?: boolean;
  /** That start actually left this tab. */
  sent?: boolean;
  /** Stop was pressed before the server named the turn. */
  cancelOnStart?: boolean;
  /** Stop is waiting for its acknowledgement. */
  stopping?: boolean;
  /** One idempotency key for every delivery of this turn's Stop. */
  cancelId?: string;
  /** DONE arrived; the socket lingers only for the generated title. */
  completed?: boolean;
  /** The title when DONE arrived; a later rename wins over a late title. */
  oldTitle?: string;
  /** The draft key this connection started under (before SESSION moved it). */
  initialKey: string;
  /** A regeneration resumed after reconnect waits for this proof. */
  checkReceipt?: RegenerateReceipt | null;
  /** The receipt (client_submission_id) of the start this connection sent. */
  startId?: string | null;
  /** A newer start replaced this one before the server named its turn. The
   *  connection only stops that turn and closes; nothing reaches the view. */
  retired?: boolean;
  /** The retired start's Stop has been sent. */
  stopSent?: boolean;
}

/** How long a retired start's connection waits for its turn to be named,
 *  stopped and finished before it simply closes. */
const RETIRED_START_LINGER_MS = 5 * 60_000;

/** A start superseded before the server named its turn: stop that turn the
 *  moment it is named, close once it is over, and show none of it. */
function settleRetiredStart(record: TurnRunner, event: StreamEvent): void {
  const action = retiredStartAction(record, event);
  if (action === "close") {
    record.client.disconnect();
    return;
  }
  if (action !== "cancel" || !event.turn_id) return;
  record.turn = event.turn_id;
  record.stopSent = true;
  record.cancelId ??= newCommandId();
  record.client.sendAwaitingAck({
    type: "cancel_turn",
    turn_id: event.turn_id,
    command_id: record.cancelId,
    protocol_version: "2.0",
  } as unknown as ClientCommand).catch(() => false);
}

/** A subscription names the turn this connection follows from now on, so a
 *  stale resume cursor cannot make it adopt an older turn's replay. */
function followSubscribedTurn(runner: TurnRunner, command: ClientCommand): void {
  const record = command as unknown as { type?: string; turn_id?: unknown };
  if (record.type !== "subscribe_turn" && record.type !== "resume_from") return;
  if (typeof record.turn_id !== "string" || !record.turn_id) return;
  if (runner.turn === record.turn_id) return;
  if (runner.turn) runner.retiredTurns.add(runner.turn);
  runner.retiredTurns.delete(record.turn_id);
  runner.turn = record.turn_id;
  runner.client.setResumeState(record.turn_id, 0);
}


export function ChatStateAdapterProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  const [state, dispatchAction] = useReducer(reducer, initialState);
  const stateRef = useRef(initialState);
  // A single React batch can create a chat, configure it and send. Mirror
  // selection and configuration actions into the ref at once, so the send
  // reads them (see MIRRORED_CONTROL_ACTIONS). Message actions are not
  // mirrored; the layout effect below catches the ref up after render.
  const dispatch = useCallback((action: Action) => {
    if (isMirroredControlAction(action.type)) {
      stateRef.current = reducer(stateRef.current, action);
    }
    dispatchAction(action);
  }, []);
  // The state as last rendered: an answer belongs to the question the
  // learner saw, which can trail the live ref by one event.
  const renderedStateRef = useRef(state);
  renderedStateRef.current = state;
  const replyRefusalRef = useRef<ReplyRefusal | null>(null);
  const runtimeGeneration = useRef(0);
  // Bumped by every explicit navigation. A transcript read that finishes
  // after a newer navigation must not select its conversation.
  const navigationRef = useRef(0);
  const runnersRef = useRef<Map<string, TurnRunner>>(new Map());
  /** Starts superseded before they were named; closed on unmount. */
  const retiredRunnersRef = useRef<Set<TurnRunner>>(new Set());
  const draftCounterRef = useRef(0);
  const retryTimersRef = useRef<Set<ReturnType<typeof setTimeout>>>(new Set());
  // Tracks in-flight regenerate requests so we can restore the popped
  // assistant message if the server rejects the request (e.g. ``regenerate_busy``
  // or ``nothing_to_regenerate``). Keyed by session entry key.
  const pendingRegenerateRef = useRef<Map<string, MessageItem>>(new Map());
  /** Where each displaced branch answer stood (see DISPLACE_BRANCH_ANSWER). */
  const displacedPlacementRef = useRef<
    Map<string, { restoreAt: number; priorChoice?: number; question: number | null }>
  >(new Map());
  const pendingResendRef = useRef<Map<string, MessageItem>>(new Map());
  const pendingSubmissionIdsRef = useRef<
    Map<string, { storageKey: string; sourceStorageKey?: string; submissionId: string; visibleSubmissionIds: string[] }>
  >(new Map());
  const resolvingResendRef = useRef<Set<string>>(new Set());
  // Silent one-shot recovery of failures seen live in this tab
  // (lib/turn-recovery-policy.ts). The Resend path does the actual work, so
  // ADR 0015's client_submission_id idempotency covers every retry.
  const resendRef = useRef<(() => Promise<void>) | null>(null);
  const autoRetriedSnapshotsRef = useRef<WeakSet<object>>(new WeakSet());
  const lastAutoRetryAtRef = useRef<Map<string, number>>(new Map());
  const autoRetryInFlightRef = useRef<Set<string>>(new Set());
  /** One pending re-read of a transcript Resend could not read, per key. */
  const resendRecheckRef = useRef<Map<string, () => void>>(new Map());
  /** Keys whose Resend is that one re-check (it never schedules another). */
  const recheckingResendRef = useRef<Set<string>>(new Set());
  /** The send that is still starting, to drop its double-click duplicate. */
  const pendingSendRef = useRef<PendingSend | null>(null);
  /** Live failures whose one silent retry waits for the network to return. */
  const awaitingOnlineRef = useRef<Set<string>>(new Set());
  const stalledTicksRef = useRef<Map<string, number>>(new Map());
  const [autoRetryView, setAutoRetryView] = useState<{
    retrying: Record<string, boolean>;
    retried: Record<string, boolean>;
  }>({ retrying: {}, retried: {} });
  const markAutoRetry = useCallback(
    (key: string, field: "retrying" | "retried", value: boolean) => {
      setAutoRetryView((previous) => {
        if (Boolean(previous[field][key]) === value) return previous;
        const next = { ...previous[field] };
        if (value) next[key] = true;
        else delete next[key];
        return { ...previous, [field]: next };
      });
    },
    [],
  );
  // Parked (``waiting_input``) turns already resubscribed to on load, keyed
  // ``<sessionKey>:<turnId>``. A parked turn keeps the conversation's lease
  // while it waits, and its ask_user card exists only in the live event
  // stream (no assistant row is persisted until the turn settles), so opening
  // the conversation must replay that stream or the card is unreachable.
  const resumedParkedTurnsRef = useRef<Set<string>>(new Set());
  const traceCacheRef = useRef<TraceCache>(new TraceCache());
  const traceRequestsRef = useRef<Map<string, AbortController>>(new Map());
  // Forward-declared so ``handleRunnerEvent`` (created above
  // ``loadSession`` in source order) can trigger a server refresh after
  // a turn finishes without taking a stale closure of ``loadSession``.
  const loadSessionRef = useRef<
    ((
      sessionId: string,
      options?: { signal?: AbortSignal; revalidate?: boolean; preserveVisibleUnsent?: boolean },
    ) => Promise<MessageItem[] | undefined>) | null
  >(null);

  // Declared here, assigned once their callbacks exist (they need the
  // runner helpers, which in turn need handleRunnerEvent).
  const recoverInterruptedRef = useRef<
    ((record: TurnRunner, confirmed?: boolean) => void) | null
  >(null);
  const requestStopRef = useRef<((record: TurnRunner, turnId: string) => void) | null>(null);

  useLayoutEffect(() => {
    stateRef.current = state;
  }, [state]);

  // Lets the desktop verifier and scripts/patch_chat_controls.py recognise a
  // build that contains these controls in source.
  useEffect(() => {
    (globalThis as Record<string, unknown>).__deepSteamChatControls =
      CHAT_CONTROLS_SOURCE_MARKER;
  }, []);

  useEffect(() => {
    if (!state.selectedKey) return;
    for (const [key, controller] of traceRequestsRef.current) {
      if (key.startsWith(`${state.selectedKey}:`)) continue;
      controller.abort();
      traceRequestsRef.current.delete(key);
    }
    const released = traceCacheRef.current.releaseExcept(state.selectedKey);
    for (const [key, snapshot] of released) {
      const [sessionId, messageId] = key.split(":");
      dispatch({
        type: "SET_MESSAGE_TRACE",
        key: sessionId,
        messageId: Number(messageId),
        events: snapshot.events,
        trace: snapshot.metadata ?? {},
      });
    }
  }, [state.selectedKey]);

  useEffect(
    () => () => {
      runtimeGeneration.current += 1;
      runnersRef.current.forEach(({ client }) => client.disconnect());
      runnersRef.current.clear();
      retiredRunnersRef.current.forEach(({ client }) => client.disconnect());
      retiredRunnersRef.current.clear();
      retryTimersRef.current.forEach((id) => clearTimeout(id));
      retryTimersRef.current.clear();
      resendRecheckRef.current.forEach((cancel) => cancel());
      resendRecheckRef.current.clear();
      traceRequestsRef.current.forEach((controller) => controller.abort());
      traceRequestsRef.current.clear();
    },
    [],
  );

  const makeDraftKey = useCallback(() => {
    draftCounterRef.current += 1;
    return `draft_${Date.now()}_${draftCounterRef.current}`;
  }, []);

  const hydrateMessages = useCallback(
    (messages: SessionMessage[]): MessageItem[] => {
      return messages
        .filter((message) => message.role !== "system")
        // A row with no text, no attachments and no events has nothing to
        // render 鈥?it comes out as an empty bubble. Worse, it still counts as
        // a message, so a conversation holding only such a row shows neither
        // a transcript nor the surface's own empty state: the reading
        // companion went blank, the chat page lost its opening suggestions.
        // A turn interrupted before its first token leaves exactly this
        // behind. A streaming assistant message is not affected: it is built
        // locally as events arrive, never hydrated from the server.
        .filter(
          (message) =>
            normalizeMessageContent(message.content as unknown).trim() !== "" ||
            (message.attachments?.length ?? 0) > 0 ||
            (Array.isArray(message.events) && message.events.length > 0),
        )
        .map((message) => {
          const raw = normalizeMessageContent(message.content as unknown);
          const attachments = hydrateMessageAttachments(message.attachments);
          const requestSnapshot = hydrateRequestSnapshot(
            message,
            raw,
            attachments,
          );
          return {
            id: message.id,
            role: message.role,
            content:
              message.role === "assistant"
                ? normalizeMarkdownForDisplay(raw)
                : raw,
            capability: message.capability || "",
            events: Array.isArray(message.events) ? message.events : [],
            attachments,
            trace: message.trace,
            resolvedModel: publicResolvedModel(message.metadata?.resolved_model),
            parentMessageId:
              message.parent_message_id === undefined
                ? null
                : message.parent_message_id,
            ...(requestSnapshot ? { requestSnapshot } : {}),
            ...(message.role === "user" && message.metadata?.orphaned_failed_turn
              ? { orphanedFailedTurn: message.metadata.orphaned_failed_turn }
              : {}),
            ...(message.role === "assistant" && message.metadata?.unfinished_replacement
              ? { unfinishedReplacement: message.metadata.unfinished_replacement }
              : {}),
          };
        });
    },
    [],
  );

  const moveRunner = useCallback((oldKey: string, newKey: string) => {
    if (oldKey === newKey) return;
    const runner = runnersRef.current.get(oldKey);
    if (!runner) return;
    runnersRef.current.delete(oldKey);
    runner.key = newKey;
    runnersRef.current.set(newKey, runner);
  }, []);

  /** After a live failure, retry the turn once, silently, when that cannot
   *  lose anything; otherwise leave the calm failure line in place. */
  const scheduleAutoRetry = useCallback((key: string) => {
    if (autoRetryInFlightRef.current.has(key)) return;
    markAutoRetry(key, "retrying", true);
    const timerId = setTimeout(() => {
      retryTimersRef.current.delete(timerId);
      void (async () => {
        try {
          const live = stateRef.current;
          const session = live.sessions[key];
          if (!session) return;
          // Only a tail that visibly failed is retried, never a good answer.
          const failed = inspectFailedTail(session.messages, hasVisibleMarkdownContent);
          if (!failed) return;
          const failure = classifyTurnFailure(failed.failureInput);
          const snapshot = failed.snapshot as object | undefined;
          const now = Date.now();
          const decision = decideAutoRetry({
            failureAllowsAutoRetry: failure.autoRetry,
            hasRequestSnapshot: Boolean(snapshot),
            alreadyRetried:
              Boolean(snapshot && autoRetriedSnapshotsRef.current.has(snapshot)) ||
              withinCooldown(lastAutoRetryAtRef.current.get(key), now),
            hasPartialContent: failed.partial,
            hasSideEffects: failed.sideEffects,
            isSelected: live.selectedKey === key,
            isStreaming: session.isStreaming,
            hasPendingUserInput: hasPendingAskUserInMessages(
              session.messages,
              session.activeTurnId,
            ),
            cancelled: session.status === "cancelled",
            online: typeof navigator === "undefined" || navigator.onLine !== false,
          });
          // Offline: the same one retry runs when the browser is back online.
          if (decision === "wait_online") awaitingOnlineRef.current.add(key);
          const allowed = decision === "retry";
          if (!allowed || !snapshot) return;
          autoRetriedSnapshotsRef.current.add(snapshot);
          lastAutoRetryAtRef.current.set(key, now);
          autoRetryInFlightRef.current.add(key);
          markAutoRetry(key, "retried", true);
          await resendRef.current?.();
        } catch {
          /* recovery is best effort; the calm failure line stays */
        } finally {
          autoRetryInFlightRef.current.delete(key);
          markAutoRetry(key, "retrying", false);
        }
      })();
    }, AUTO_RETRY_DELAY_MS);
    retryTimersRef.current.add(timerId);
  }, [markAutoRetry]);

  // Back online: run the one silent retry that waited for the network. The
  // per-request guards in scheduleAutoRetry still apply, so this cannot loop.
  useEffect(() => {
    if (typeof window === "undefined") return;
    const onOnline = () => {
      const keys = [...awaitingOnlineRef.current];
      awaitingOnlineRef.current.clear();
      for (const key of keys) scheduleAutoRetry(key);
    };
    window.addEventListener("online", onOnline);
    return () => window.removeEventListener("online", onOnline);
  }, [scheduleAutoRetry]);

  // A due task started a turn of its own (ADR 0041). A conversation that is
  // open here shows it as if it had been sent here; the list is read again
  // either way, and a learner who is elsewhere gets a short line.
  useEffect(() => subscribeScheduledTurns((turn) => {
    const open = () => window.location.href.includes(turn.session_id);
    const names = { name: turn.name, title: displaySessionTitle(turn.title, i18n.t("New conversation")) };
    if (turn.waiting) {
      tellWhenSeen(i18n.t("Your scheduled task “{{name}}” is due. It starts once you have answered the question in “{{title}}”.", names));
      return;
    }
    if (turn.workspace_id === activeWorkspaceId() && stateRef.current.sessions[turn.session_id]) {
      loadSessionRef.current?.(turn.session_id, { revalidate: true }).catch(() => {
        /* non-fatal: the turn is there when the conversation is opened */
      });
    }
    notifySessionsChanged();
    // The open conversation shows the question itself.
    tellWhenSeen(i18n.t("Your scheduled task “{{name}}” has started in “{{title}}”.", names), { unless: open });
  }), []);

  /** End a regeneration that brought no answer: the reply it was to replace
   *  goes back to its place. False when the attempt replaced nothing. */
  const giveBackAnswer = useCallback((key: string, attempt?: UnfinishedReplacement): boolean => {
    const stash = pendingRegenerateRef.current.get(key);
    if (!stash) return false;
    const placement = displacedPlacementRef.current.get(key);
    pendingRegenerateRef.current.delete(key);
    displacedPlacementRef.current.delete(key);
    const failed = (stash.events ?? []).some(
      (item) => item.type === "error" && Boolean(item.metadata?.turn_terminal),
    );
    dispatch({ type: "STREAM_END", key, status: failed ? "failed" : "completed" });
    dispatch({
      type: "RESTORE_ASSISTANT",
      key,
      message: attempt ? { ...stash, unfinishedReplacement: attempt } : stash,
      ...(placement ? { restoreAt: placement.restoreAt, priorChoice: placement.priorChoice } : {}),
    });
    return true;
  }, [dispatch]);

  /** Read the transcript again once the server has settled the turn. */
  const refreshSettled = useCallback((key: string, sessionId: string, preserveVisibleUnsent = false) => {
    window.setTimeout(() => {
      if (runnersRef.current.has(key)) return;
      loadSessionRef.current?.(sessionId, { revalidate: true, preserveVisibleUnsent }).catch(() => {
        /* non-fatal: what is on screen stays usable */
      });
    }, SETTLED_REFRESH_DELAY_MS);
  }, []);

  const handleRunnerEvent = useCallback(
    (record: TurnRunner, event: StreamEvent) => {
      if (record.retired) {
        settleRetiredStart(record, event);
        return;
      }
      const effectiveKey = record.key;
      // A retired connection (its turn ended, or it was replaced) can never
      // act on a later turn. A finished socket stays open briefly for the
      // post-turn metadata of its own turn and for what is added below its
      // answer; that is all it may still deliver.
      const lateMeta = runnersRef.current.get(record.key) !== record;
      if (lateMeta && !(
        record.completed &&
        (event.type === "session_meta" || addedToMessage(event) !== null) &&
        (!event.turn_id || event.turn_id === record.turn)
      )) return;
      if (record.checkReceipt) {
        // A regeneration resumed after a reconnect. Another window may have
        // taken the slot: nothing, a queued Stop included, is forwarded until
        // the SESSION receipt proves this is our request.
        if (!regenerateReceiptMatches(event, record.checkReceipt)) {
          recoverInterruptedRef.current?.(record);
          return;
        }
        record.checkReceipt = null;
      }
      if (event.turn_id) {
        if (record.retiredTurns.has(event.turn_id)) return;
        if (record.turn && event.turn_id !== record.turn) return;
        record.turn = event.turn_id;
        record.starting = false;
        // The start is named: its reconnect checks are over.
        clearStartWatches(record);
        if (record.cancelOnStart && event.type !== "done") {
          requestStopRef.current?.(record, event.turn_id);
        }
      }
      if (addedToMessage(event) !== null) {
        dispatch({ type: "ADD_TO_ANSWER", key: effectiveKey, event });
        return;
      }
      // Reading tools ask the reader to act (scroll to a locator, show a mark
      // they just made) by tagging their result metadata. Re-broadcast it as a
      // DOM event so the reader pane can listen without the chat knowing it
      // exists 鈥?the same pattern the visualize prompt bridge uses. Only for
      // the conversation on screen: a hidden stream must not move the reader.
      const selectedKey = stateRef.current.selectedKey;
      if (selectedKey === effectiveKey || selectedKey === record.initialKey) {
        forwardReaderAction(event);
      }
      if (event.type === "session") {
        const sessionId =
          (event.metadata as { session_id?: string } | undefined)?.session_id ||
          event.session_id ||
          "";
        const turnId =
          (event.metadata as { turn_id?: string } | undefined)?.turn_id ||
          event.turn_id ||
          null;
        if (sessionId) {
          const pendingSubmission = pendingSubmissionIdsRef.current.get(effectiveKey);
          const draftSession = stateRef.current.sessions[effectiveKey];
          const movedIds = pendingSubmission && !draftSession?.sessionId
            ? moveFailedSubmissions(
                pendingSubmission.storageKey,
                sessionId,
                pendingSubmission.visibleSubmissionIds,
              )
            : [];
          if (pendingSubmission && !draftSession?.sessionId &&
              movedIds.length < new Set(pendingSubmission.visibleSubmissionIds).size) {
            notify(i18n.t(
              "Some unsent messages could not be moved into this conversation. Open a new chat to recover them.",
            ), { tone: "error", durationMs: 10_000 });
          }
          if (pendingSubmission) {
            pendingSubmissionIdsRef.current.delete(effectiveKey);
            pendingSubmissionIdsRef.current.set(sessionId, movedIds.includes(pendingSubmission.submissionId)
              ? {
                  ...pendingSubmission,
                  sourceStorageKey: pendingSubmission.storageKey,
                  storageKey: sessionId,
                }
              : pendingSubmission);
          }
          dispatch({
            type: "BIND_SERVER_SESSION",
            key: effectiveKey,
            sessionId,
            turnId,
            continues: (event.metadata as { continuation?: { capability?: string } } | undefined)
              ?.continuation?.capability,
          });
          moveRunner(effectiveKey, sessionId);
        }
        return;
      }
      if (event.type === "session_meta") {
        // Post-turn metadata push: session state the backend settled during
        // the turn. It writes each value to its store *before* sending this,
        // so applying it here only catches the open client up to what a
        // reload would already show.
        const meta = event.metadata as
          | {
              title?: string;
              mastery_path_id?: string;
              mastery_session_mode?: string;
            }
          | undefined;
        // The tutor can move a conversation between mastery paths mid-turn;
        // without this the composer would keep naming the path it started on.
        if (typeof meta?.mastery_path_id === "string") {
          dispatch({
            type: "SET_MASTERY_PATH_ID",
            key: effectiveKey,
            masteryPathId: meta.mastery_path_id.trim() || null,
          });
        }
        // 鈥nd it can change what the conversation is doing. The three mode
        // buttons above the transcript are the learner's only sign of which
        // tools the tutor may reach for, so a switch the tutor made itself has
        // to move them: "I've switched to outline mode" over a header still
        // reading "Study" is the product contradicting itself out loud.
        if (typeof meta?.mastery_session_mode === "string") {
          dispatch({
            type: "SET_MASTERY_SESSION_MODE",
            key: effectiveKey,
            mode: meta.mastery_session_mode.trim() || null,
          });
        }
        const title = String(meta?.title || "").trim();
        // A late title never overwrites a rename made after the turn ended.
        if (title && lateMeta &&
            stateRef.current.sessions[effectiveKey]?.sessionTitle !== record.oldTitle) {
          return;
        }
        if (title) {
          dispatch({
            type: "SET_SESSION_TITLE",
            key: effectiveKey,
            title,
          });
        } else if (!meta?.mastery_path_id) {
          dispatch({ type: "BUMP_SIDEBAR_REFRESH" });
        }
        return;
      }
      if (event.type === "done") {
        const status = String(
          (event.metadata as { status?: string } | undefined)?.status ||
            "completed",
        );
        // DONE identifies a persisted user row. Clear only this submission;
        // earlier failed sends in the same conversation remain recoverable.
        const pendingSubmission = pendingSubmissionIdsRef.current.get(effectiveKey);
        const doneUserMessageId = (event.metadata as {
          user_message_id?: number | string | null;
        } | undefined)?.user_message_id;
        // Stop and a terminal error let go of the pending id before DONE; the
        // runner still knows which submission it carried.
        const submissionId = pendingSubmission?.submissionId ?? record.startId;
        if (submissionId && doneUserMessageId != null) {
          for (const storageKey of new Set([
            pendingSubmission?.storageKey,
            pendingSubmission?.sourceStorageKey,
            event.session_id,
          ])) {
            if (storageKey) clearFailedSubmission(storageKey, submissionId);
          }
        }
        pendingSubmissionIdsRef.current.delete(effectiveKey);
        stalledTicksRef.current.delete(effectiveKey);
        const doneMetadata = (event.metadata ?? {}) as Record<string, unknown>;
        const recovery = {
          ...(doneMetadata.auto_retry === false ? { auto_retry: false as const } : {}),
          ...(doneMetadata.side_effects === true ? { side_effects: true as const } : {}),
        };
        // A finished answer is only replaced by a finished one. The server
        // gave it back; show it, with what happened, instead of the attempt.
        const replaced = pendingRegenerateRef.current.get(effectiveKey);
        const unanswered = status !== "completed" || doneMetadata.kept_answer_id != null;
        const kept = unanswered && replaced !== undefined && isFinishedAnswer(replaced) &&
          giveBackAnswer(effectiveKey, {
            turn_id: event.turn_id || "",
            status,
            failure_code: String(doneMetadata.error_code ?? ""),
            cause_code: String(doneMetadata.cause_code ?? ""),
            retryable: doneMetadata.retryable !== false,
          });
        if (!kept) {
          dispatch({
            type: "STREAM_END",
            key: effectiveKey,
            status: (status as SessionRuntimeStatus) || "completed",
            turnId: event.turn_id || null,
            ...(Object.keys(recovery).length ? { recovery } : {}),
            ...(hasOpenQuestion([event]) ? { openQuestion: event } : {}),
          });
        }
        if (kept) markAutoRetry(effectiveKey, "retried", false);
        else if (status === "failed") scheduleAutoRetry(effectiveKey);
        else if (status === "completed") markAutoRetry(effectiveKey, "retried", false);
        // A regenerated answer became the question's selected branch; keep
        // that choice on the server too, so a reload shows the same answer.
        const replacedQuestion = displacedPlacementRef.current.get(effectiveKey)?.question;
        const replacementId = (event.metadata as { assistant_message_id?: unknown } | undefined)
          ?.assistant_message_id;
        if (replacedQuestion != null && typeof replacementId === "number") {
          window.setTimeout(() => {
            const session = stateRef.current.sessions[effectiveKey];
            if (!session?.sessionId ||
                session.selectedBranches[String(replacedQuestion)] !== replacementId) return;
            updateBranchSelection(
              session.sessionId,
              persistedBranchSelections(session.selectedBranches),
            ).catch(() => undefined);
          }, 0);
        }
        displacedPlacementRef.current.delete(effectiveKey);
        pendingRegenerateRef.current.delete(effectiveKey);
        pendingResendRef.current.delete(effectiveKey);
        const runner = runnersRef.current.get(effectiveKey);
        // Hold the WS open briefly so a correction below the answer (ADR
        // 0098) and post-turn ``session_meta`` events
        // (e.g. the LLM-generated title for the first user/assistant
        // pair) can still reach us. The backend generates the title
        // before its finally block sends the subscriber sentinel, but
        // the title model can take a couple of seconds 鈥?disconnecting
        // synchronously on ``done`` would race that publish.
        if (runner) {
          runner.completed = true;
          runner.oldTitle = stateRef.current.sessions[effectiveKey]?.sessionTitle ?? "";
          runnersRef.current.delete(effectiveKey);
          window.setTimeout(() => {
            runner.client.disconnect();
          }, AFTER_ANSWER_MS);
        }
        // Pick up a title written after this point 鈥?see
        // POST_DONE_TITLE_REFRESH_MS.
        window.setTimeout(() => {
          dispatch({ type: "BUMP_SIDEBAR_REFRESH" });
        }, POST_DONE_TITLE_REFRESH_MS);
        // Reconcile optimistic client-side message ids with the
        // server's real ids after the turn finishes. Without this the
        // Edit button (which needs a real id to attach the new branch
        // under) and branch navigation (which keys off real ids) would
        // stay disabled until the user navigates away and back. The
        // backend attaches the persisted ids to the ``done`` event, so
        // this is an in-place swap 鈥?refetching the whole session here
        // (the previous approach) re-downloaded, re-normalized, and
        // re-rendered the entire transcript after every turn, freezing
        // the tab for seconds on long conversations.
        const doneMeta = event.metadata as {
          user_message_id?: number;
          assistant_message_id?: number;
        } | null;
        const settledSessionId = stateRef.current.sessions[effectiveKey]?.sessionId;
        if (unanswered && settledSessionId && (kept || doneMetadata.kept_answer_id != null)) {
          // What the attempt wrote is saved as another version of the answer.
          refreshSettled(effectiveKey, settledSessionId);
        }
        if (kept) return;
        const userMessageId = doneMeta?.user_message_id ?? null;
        const assistantMessageId = doneMeta?.assistant_message_id ?? null;
        // A failed turn can still have persisted its user row. Reconcile its
        // id too, or Resend would treat it as an unsaved optimistic row and
        // submit a duplicate user message on the next attempt.
        if (assistantMessageId != null || userMessageId != null) {
          dispatch({
            type: "RECONCILE_TURN",
            key: effectiveKey,
            turnId: event.turn_id || null,
            userMessageId,
            assistantMessageId,
          });
          if (assistantMessageId != null) {
            // Compact the trace from the reducer, which sees the just-arrived
            // events that stateRef has not observed yet.
            dispatch({
              type: "SETTLE_MESSAGE_TRACE",
              key: effectiveKey,
              messageId: assistantMessageId,
              turnId: event.turn_id || null,
            });
          }
        } else if (status === "completed") {
          // Older backend without ids on ``done`` 鈥?fall back to a refetch.
          // A background refresh: it must not take focus from a chat the
          // learner opened meanwhile, nor undo a control changed since.
          if (settledSessionId) refreshSettled(effectiveKey, settledSessionId);
        }
        return;
      }
      const eventReason = String(
        (event.metadata as { reason?: string } | undefined)?.reason || "",
      );
      // A protocol error while a start is still unanswered (no turn yet) has
      // no DONE behind it: it ends the start like an admission rejection.
      const startLost = event.type === "error" && event.source === "transport" &&
        eventReason === "internal_error" && Boolean(record.starting) && !record.turn;
      const terminalError = startLost || (event.type === "error" &&
        Boolean((event.metadata as { turn_terminal?: boolean } | undefined)?.turn_terminal));
      const reason = terminalError ? (startLost ? "start_turn_rejected" : eventReason) : "";
      if (reason === "start_turn_rejected" && event.source === "transport" &&
          event.metadata?.rejection_reason === "mastery_answer_stale") {
        // A different submission already settled this question (ADR 0126).
        // There is no DONE. Retire only the rejected start, never a live
        // turn or the next start, and never put this answer back on retry.
        const pending = pendingSubmissionIdsRef.current.get(effectiveKey);
        const submissionId = record.startId;
        if (record.turn || !submissionId || (pending && pending.submissionId !== submissionId)) return;
        const session = stateRef.current.sessions[effectiveKey];
        runnersRef.current.delete(effectiveKey);
        clearStartWatches(record);
        record.client.disconnect();
        pendingSubmissionIdsRef.current.delete(effectiveKey);
        pendingResendRef.current.delete(effectiveKey);
        stalledTicksRef.current.delete(effectiveKey);
        awaitingOnlineRef.current.delete(effectiveKey);
        markAutoRetry(effectiveKey, "retried", false);
        const storageKey = pending?.storageKey ?? session?.sessionId ??
          (session && draftFailedSubmissionKey(session.workspaceId));
        if (storageKey) clearFailedSubmission(storageKey, submissionId);
        dispatch({ type: "DISCARD_STALE_MASTERY", key: effectiveKey, submissionId });
        notify(event.content, { tone: "info" });
        if (session?.sessionId) refreshSettled(effectiveKey, session.sessionId, true);
        return;
      }
      const submissionRejected = new Set([
        "start_turn_rejected", "invalid_command", "invalid_json",
        "unsupported_protocol_version", "unknown_message_type",
      ]).has(reason);
      // An admission rejection is not an assistant reply. Keep the
      // placeholder empty so STREAM_END can flag the optimistic user row.
      if (!submissionRejected) {
        dispatch({ type: "STREAM_EVENT", key: effectiveKey, event });
      }
      // The turn was regenerating a finished answer. Its DONE, right behind
      // this error, decides which of the two stays.
      const regenerating = pendingRegenerateRef.current.get(effectiveKey);
      if (terminalError && !reason && event.source !== "transport" &&
          regenerating && isFinishedAnswer(regenerating)) return;
      if (terminalError) {
        let restoredStatus: SessionRuntimeStatus | null = null;
        // Pre-flight regenerate rejections never mutate server state, so we
        // roll back the optimistic POP_LAST_ASSISTANT/STREAM_START placeholder
        // to keep the transcript in sync with the server.
        if (
          reason === "regenerate_busy" ||
          reason === "regenerate_rejected" ||
          reason === "nothing_to_regenerate" ||
          reason === "start_turn_rejected"
        ) {
          const stash =
            pendingRegenerateRef.current.get(effectiveKey) ??
            pendingResendRef.current.get(effectiveKey);
          if (stash) {
            const placement = displacedPlacementRef.current.get(effectiveKey);
            dispatch({
              type: "RESTORE_ASSISTANT",
              key: effectiveKey,
              message: stash,
              ...(placement
                ? { restoreAt: placement.restoreAt, priorChoice: placement.priorChoice }
                : {}),
            });
            // The previous answer is back exactly as it was: a good answer
            // must not gain a failure line because a new one was declined.
            if (reason !== "start_turn_rejected") {
              restoredStatus = (stash.events ?? []).some(
                (item) => item.type === "error" && Boolean(item.metadata?.turn_terminal),
              ) ? "failed" : "completed";
            }
            if (reason !== "start_turn_rejected" &&
                !autoRetryInFlightRef.current.has(effectiveKey)) {
              notify(learnerNotice("regenerate_declined", i18n.language), { tone: "info" });
            }
          }
        }
        pendingRegenerateRef.current.delete(effectiveKey);
        pendingResendRef.current.delete(effectiveKey);
        // start_turn_rejected happens before the server creates a turn or
        // user row. Other terminal errors are not causal proof that the user
        // row was persisted either; transcript reconciliation uses the
        // client_submission_id stored on that row.
        const pendingSubmission = pendingSubmissionIdsRef.current.get(effectiveKey);
        pendingSubmissionIdsRef.current.delete(effectiveKey);
        // An admission rejection only says "start_turn_rejected"; the
        // cause (changed source, changed binding) is in its prose. Keep
        // the specific code when there is one, so the learner is not told
        // to resend something that cannot succeed unchanged.
        const cause = classifyTurnFailure(failureInputFromEvent(event));
        const specificCause = isSpecificSubmissionKind(cause.kind);
        if (submissionRejected && specificCause && pendingSubmission) {
          noteFailedSubmissionRefusal(
            pendingSubmission.storageKey, pendingSubmission.submissionId, cause.code,
          );
        }
        const status = restoredStatus ?? String(
          (event.metadata as { status?: string } | undefined)?.status ||
            "failed",
        );
        dispatch({
          type: "STREAM_END",
          key: effectiveKey,
          status: status as SessionRuntimeStatus,
          turnId: event.turn_id || null,
          submissionFailed: submissionRejected,
          failureCode: specificCause ? cause.code : reason || undefined,
        });
        displacedPlacementRef.current.delete(effectiveKey);
        if (event.source === "transport") {
          // A protocol rejection has no sequenced DONE. Retire this
          // connection now, so a reconnect cannot resend the command the
          // server explicitly rejected from its outbox.
          runnersRef.current.delete(effectiveKey);
          record.client.disconnect();
        }
        if (status === "failed" && !reason.startsWith("regenerate") &&
            reason !== "nothing_to_regenerate") {
          scheduleAutoRetry(effectiveKey);
        }
      }
    },
    [moveRunner, scheduleAutoRetry, markAutoRetry, giveBackAnswer, refreshSettled, dispatch],
  );

  const ensureRunner = useCallback(
    (key: string) => {
      const existing = runnersRef.current.get(key);
      if (existing) {
        const session = stateRef.current.sessions[key];
        // Never point a connection at a turn other than the one it follows.
        if (session && (!existing.turn || !session.activeTurnId ||
            session.activeTurnId === existing.turn)) {
          existing.client.setResumeState(session.activeTurnId, session.lastSeq);
        }
        if (!existing.client.connected) existing.client.connect();
        return existing;
      }
      const record: TurnRunner = {
        key,
        initialKey: key,
        // Learned from the first event: a stored turn id can be stale.
        turn: null,
        retiredTurns: new Set(),
        client: new UnifiedTurnClient(
          (event) => handleRunnerEvent(record, event),
          () => {
            if (runnersRef.current.get(record.key) !== record) return;
            const session = stateRef.current.sessions[record.key];
            if (session?.isStreaming) {
              if (
                hasPendingAskUserInMessages(
                  session.messages,
                  session.activeTurnId,
                )
              ) {
                return;
              }
              // No toast: the turn ends with a calm inline line, and the
              // silent one-shot retry reconnects and replays the request
              // under its original client_submission_id.
              dispatch({
                type: "STREAM_END",
                key: record.key,
                status: "failed",
                failureCode: "connection_lost",
              });
              scheduleAutoRetry(record.key);
            }
          },
        ),
      };
      runnersRef.current.set(key, record);
      // One observer for the lifetime of this runner, independent of the
      // short-lived start watches. Only the transport sends resume_from.
      record.client.onConnectionState((connection) => {
        if (connection !== "recovering" && connection !== "connected") return;
        if (!record.turn || record.completed || record.retired ||
            runnersRef.current.get(record.key) !== record) return;
        dispatch({ type: "STREAM_CONNECTION", key: record.key, turnId: record.turn, connection });
      });
      const session = stateRef.current.sessions[key];
      if (session?.activeTurnId) {
        record.client.setResumeState(session.activeTurnId, session.lastSeq);
      }
      record.client.connect();
      return record;
    },
    [handleRunnerEvent, scheduleAutoRetry, dispatch],
  );

  /** Computer access for a start, narrowed to what the visible selectors and
   *  the stored draft (when this start replays one) allow right now. */
  const narrowStartAccess = useCallback(
    (key: string, command: ClientCommand): ClientCommand => {
      const record = command as unknown as Record<string, unknown>;
      if (record.type === "regenerate") {
        const overrides = (record.overrides ?? {}) as Record<string, unknown>;
        return {
          ...record,
          overrides: {
            ...overrides,
            workspace_access: draftAccess(overrides.workspace_access ?? "full"),
          },
        } as unknown as ClientCommand;
      }
      const id = typeof record.client_submission_id === "string"
        ? record.client_submission_id
        : undefined;
      const pending = pendingSubmissionIdsRef.current.get(key);
      const storageKey = id && id === pending?.submissionId ? pending.storageKey : null;
      const stored = storageKey
        ? readFailedSubmissions(storageKey).find((row) => row.submissionId === id)
        : undefined;
      const storedAccess = (stored?.requestSnapshot as MessageRequestSnapshot | undefined)
        ?.workspaceAccess;
      const level = rememberSubmissionAccess(
        id,
        draftAccess(record.workspace_access, storageKey ? { named: true, access: storedAccess } : undefined),
      );
      if (storageKey && stored && storedAccess === "full" && level !== "full") {
        // Persist a reduction made while connecting, so a reload cannot
        // widen the draft again. Never resurrect a cleared draft.
        storeFailedSubmission(storageKey, {
          content: stored.content,
          capability: stored.capability,
          requestSnapshot: {
            ...(stored.requestSnapshot as MessageRequestSnapshot),
            workspaceAccess: level,
          },
          submissionId: id,
        });
      }
      return { ...record, workspace_access: level } as unknown as ClientCommand;
    },
    [],
  );

  /** End a start that cannot be resumed after its connection dropped. The
   *  displaced answer comes back; the transcript is re-read in the background
   *  and shows whatever the server actually did. No toast: the turn's calm
   *  line (or the restored answer) is the whole story. */
  const recoverInterrupted = useCallback((record: TurnRunner, confirmed = false) => {
    if (runnersRef.current.get(record.key) !== record) return;
    const key = record.key;
    const sessionId = stateRef.current.sessions[key]?.sessionId ?? null;
    runnersRef.current.delete(key);
    clearStartWatches(record);
    record.client.disconnect();
    pendingResendRef.current.delete(key);
    const unsent = pendingSubmissionIdsRef.current.has(key);
    pendingSubmissionIdsRef.current.delete(key);
    if (!giveBackAnswer(key)) {
      displacedPlacementRef.current.delete(key);
      dispatch({
        type: "STREAM_END",
        key,
        status: confirmed ? "completed" : "failed",
        ...(confirmed ? {} : {
          submissionFailed: unsent,
          failureCode: "connection_lost",
          // Whether the server ran it is unknown: never repeat it silently.
          recovery: { auto_retry: false as const },
        }),
      });
    }
    if (sessionId) refreshSettled(key, sessionId);
  }, [giveBackAnswer, refreshSettled, dispatch]);
  recoverInterruptedRef.current = recoverInterrupted;

  /** Take a start the server has not named off this conversation. Its
   *  connection stays open only to stop that turn once named (see
   *  settleRetiredStart); a fresh connection carries the next start. */
  const retireStart = useCallback((record: TurnRunner) => {
    if (runnersRef.current.get(record.key) === record) {
      runnersRef.current.delete(record.key);
    }
    record.retired = true;
    record.starting = false;
    record.cancelOnStart = false;
    clearStartWatches(record);
    if (!record.sent) {
      // Nothing left this tab: there is no turn to stop.
      record.client.disconnect();
      return;
    }
    retiredRunnersRef.current.add(record);
    const timerId = setTimeout(() => {
      retryTimersRef.current.delete(timerId);
      retiredRunnersRef.current.delete(record);
      record.client.disconnect();
    }, RETIRED_START_LINGER_MS);
    retryTimersRef.current.add(timerId);
  }, []);

  /** Send a start the server cannot deduplicate (a regeneration, or a start
   *  without a submission receipt) exactly once. After a reconnect, ask the
   *  server which turn owns it instead of replaying it. */
  const sendOnce = useCallback((record: TurnRunner, original: ClientCommand) => {
    let command = original as unknown as Record<string, unknown>;
    let requestId: string | undefined;
    if (command.type === "regenerate") {
      // Two windows can regenerate the same answer; the question alone
      // cannot prove which request owns a turn found after reconnecting.
      try {
        requestId = globalThis.crypto?.randomUUID?.();
      } catch {
        requestId = undefined;
      }
      if (requestId) {
        command = {
          ...command,
          overrides: {
            ...((command.overrides ?? {}) as Record<string, unknown>),
            regeneration_request_id: requestId,
          },
        };
      }
    }
    // Removed once the turn is named or a new start begins (see
    // clearStartWatches), so it never acts on a later start.
    let stopWatching = () => {};
    const unsubscribe = record.client.onConnectionState((connection) => {
      if (connection !== "connected") return;
      stopWatching();
      if (record.retired || record.turn || record.client.cursorTurnId ||
          runnersRef.current.get(record.key) !== record) return;
      const question = displacedPlacementRef.current.get(record.key)?.question;
      const sessionId = stateRef.current.sessions[record.key]?.sessionId;
      if (command.type !== "regenerate" || question == null || !requestId || !sessionId) {
        recoverInterrupted(record);
        return;
      }
      const priorAnswer = ((command.overrides ?? {}) as { target_assistant_id?: number })
        .target_assistant_id;
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 15_000);
      getSession(sessionId, controller.signal).then((snapshot) => {
        if (runnersRef.current.get(record.key) !== record || record.turn) return;
        const row = snapshot.active_turns?.[0] as { turn_id?: string; id?: string } | undefined;
        const turnId = row?.turn_id || row?.id;
        const snapshotId = (snapshot as { session_id?: string }).session_id;
        if (!turnId || (snapshotId && snapshotId !== sessionId)) {
          recoverInterrupted(
            record,
            regenerationReplaced(
              (snapshot.messages ?? []) as Array<{ id?: unknown; role?: unknown; parent_message_id?: unknown }>,
              priorAnswer,
              question,
            ),
          );
          return;
        }
        record.checkReceipt = { turn: turnId, question, requestId: requestId! };
        record.client.setResumeState(turnId, 0);
        record.client.send(buildResumeTurn({ turnId, afterSeq: 0 }));
      }).catch(() => recoverInterrupted(record)).finally(() => clearTimeout(timeout));
    });
    stopWatching = addStartWatch(record, unsubscribe);
    record.client.send(command as unknown as ClientCommand, { durable: false });
  }, [recoverInterrupted]);

  const sendThroughRunner = useCallback(
    function dispatchToRunner(
      key: string,
      msg: ChatMessage | ClientCommand,
      options: { awaitAck?: boolean; attempt?: number; owner?: TurnRunner } = {},
    ): Promise<boolean> {
      const attempt = options.attempt ?? 0;
      if (attempt > 0 && !stateRef.current.sessions[key]?.isStreaming) {
        return Promise.resolve(false);
      }
      // A Stop before the connection opened retired this start's retries.
      if (options.owner && runnersRef.current.get(key) !== options.owner) {
        return Promise.resolve(false);
      }
      const type = (msg as { type?: string }).type;
      const start = !options.awaitAck &&
        (type === "start_turn" || type === "message" || type === "regenerate");
      const nextStartId =
        (msg as { client_submission_id?: unknown }).client_submission_id;
      if (start && attempt === 0) {
        // An earlier start the server has not named yet (Stop pressed before
        // its SESSION, say) must not hand its turn to this one.
        const previous = runnersRef.current.get(key);
        if (previous && supersedesUnnamedStart(
          previous,
          typeof nextStartId === "string" ? nextStartId : null,
        )) {
          retireStart(previous);
        }
      }
      const runner = ensureRunner(key);
      // The transport owns reconnection and queues durable replies. Local
      // connection retries must not end this already-running turn (#1648).
      if (options.awaitAck) {
        return runner.client.sendAwaitingAck(msg as ClientCommand);
      }
      let command = msg as ClientCommand;
      followSubscribedTurn(runner, command);
      if (type === "subscribe_turn" || type === "resume_from") {
        // The server owns this turn, so reading it has no time limit. A
        // connection that opens later resumes it from the cursor by itself.
        runner.client.send(command, { durable: false });
        return Promise.resolve(true);
      }
      if (start && attempt === 0) {
        // A new turn on this connection. The previous turn's late events
        // (a DONE after a Stop, say) must never end or fill this one.
        if (runner.turn) runner.retiredTurns.add(runner.turn);
        runner.turn = null;
        runner.completed = false;
        runner.cancelOnStart = false;
        runner.stopping = false;
        runner.cancelId = undefined;
        runner.checkReceipt = null;
        runner.sent = false;
        runner.stopSent = false;
        runner.startId = typeof nextStartId === "string" ? nextStartId : null;
        // The previous start's reconnect checks must not act on this one.
        clearStartWatches(runner);
        runner.client.setResumeState(null, 0);
      }
      // Narrow on every attempt: a selector can change while connecting.
      if (start) command = narrowStartAccess(key, command);
      if (start && attempt === 0) {
        const submissionId = (command as { client_submission_id?: string }).client_submission_id;
        if (type === "start_turn" && submissionId) {
          // The outbox retransmits a keyed start after a reconnect. Recheck
          // its access just before that flush; never widen it.
          let stopWatching = () => {};
          const unsubscribe = runner.client.onConnectionState((connection) => {
            if (runner.turn || runner.client.cursorTurnId ||
                runnersRef.current.get(runner.key) !== runner) {
              stopWatching();
              return;
            }
            if (connection !== "connected") return;
            runner.client.rewritePending((queued) =>
              queued.type === "start_turn" &&
              (queued as { client_submission_id?: string }).client_submission_id === submissionId
                ? narrowStartAccess(runner.key, queued)
                : queued);
          });
          stopWatching = addStartWatch(runner, unsubscribe);
        }
      }
      if (start) runner.starting = true;
      if (!runner.client.connected) {
        if (attempt >= SUBMIT_CONNECT_RETRY_LIMIT) {
          console.error("WebSocket failed to connect after retries");
          runner.starting = false;
          dispatch({
            type: "STREAM_END",
            key,
            status: "failed",
            // The start_turn command never left this tab: mark the turn
            // as an unsent submission rather than a failed assistant
            // reply (#1594). The calm line next to the composer replaces
            // the former error toast.
            submissionFailed: true,
            failureCode: "connection_unavailable",
          });
          scheduleAutoRetry(key);
          return Promise.resolve(false);
        }
        return new Promise<boolean>((resolve) => {
          let timerId: ReturnType<typeof setTimeout>;
          const tryAgainIn = (delay: number) => {
            timerId = setTimeout(() => {
              stopWaiting();
              retryTimersRef.current.delete(timerId);
              resolve(
                dispatchToRunner(key, command, { ...options, owner: runner, attempt: attempt + 1 }),
              );
            }, delay);
            retryTimersRef.current.add(timerId);
          };
          // A connection opens within some milliseconds. The question leaves
          // then, not at the end of the interval. The client says "connected"
          // before it empties its queue, so this waits until that is done.
          const stopWaiting = runner.client.onConnectionState((connection) => {
            if (connection !== "connected") return;
            clearTimeout(timerId);
            retryTimersRef.current.delete(timerId);
            tryAgainIn(0);
          });
          tryAgainIn(SUBMIT_CONNECT_RETRY_INTERVAL_MS);
        });
      }
      if (start) {
        runner.sent = true;
        if (needsSingleDelivery(command as { type?: string })) {
          sendOnce(runner, command);
          return Promise.resolve(true);
        }
      }
      runner.client.send(command);
      return Promise.resolve(true);
    },
    [ensureRunner, retireStart, scheduleAutoRetry, narrowStartAccess, sendOnce, dispatch],
  );

  /** Stop a turn the server named, acknowledged and idempotent: every
   *  delivery (also after a reconnect) carries the same command id. */
  const requestStop = useCallback((record: TurnRunner, turnId: string) => {
    if (runnersRef.current.get(record.key) !== record || record.stopping || !turnId) return;
    record.stopping = true;
    record.cancelOnStart = false;
    record.cancelId ??= newCommandId();
    if (!record.client.connected) record.client.connect();
    record.client.sendAwaitingAck({
      type: "cancel_turn",
      turn_id: turnId,
      command_id: record.cancelId,
      protocol_version: "2.0",
    } as unknown as ClientCommand).then((accepted) => {
      if (accepted || runnersRef.current.get(record.key) !== record) return;
      // Declined: the turn may already be over. Re-read its stream for DONE.
      record.stopping = false;
      record.client.send(buildResumeTurn({
        turnId,
        afterSeq: stateRef.current.sessions[record.key]?.lastSeq || 0,
      }));
    }).catch(() => {
      // Unconfirmed. The HTTP cancel sent with it still stops the session's
      // turns, and the learner already sees the turn stopped: stay quiet,
      // and let a second Stop try again.
      if (runnersRef.current.get(record.key) === record) record.stopping = false;
    });
  }, []);
  requestStopRef.current = requestStop;

  /** Select a session we already hold in memory, if we do.
   *
   *  Lets a caller paint a previously-opened conversation immediately and
   *  refresh it in the background (``loadSession`` with ``revalidate``),
   *  rather than blanking the view behind a spinner for a round-trip whose
   *  result it usually already has. */
  const showCachedSession = useCallback((sessionId: string) => {
    const cached = stateRef.current.sessions[sessionId];
    if (!cached?.messages.length) return false;
    navigationRef.current += 1;
    dispatch({ type: "SELECT_SESSION", key: sessionId });
    return true;
  }, []);

  const releaseMessageTrace = useCallback((sessionId: string, messageId: number) => {
    const key = `${sessionId}:${messageId}`;
    traceRequestsRef.current.get(key)?.abort();
    traceRequestsRef.current.delete(key);
    const preview = traceCacheRef.current.release(key);
    if (!preview) return;
    dispatch({
      type: "SET_MESSAGE_TRACE",
      key: sessionId,
      messageId,
      events: preview.events,
      trace: preview.metadata ?? {},
    });
  }, []);

  const loadMessageTrace = useCallback(
    async (sessionId: string, messageId: number) => {
      const key = `${sessionId}:${messageId}`;
      if (traceCacheRef.current.has(key) || traceRequestsRef.current.has(key)) return;
      const session = stateRef.current.sessions[sessionId];
      if (!session || session.isStreaming || session.status === "running") return;
      const message = session.messages.find(
        (item) => item.id === messageId && item.role === "assistant",
      );
      if (!message?.trace) return;
      // Already holding the whole thing 鈥?the turn that just finished keeps
      // its events. Fetching would replace them with an identical list and
      // repaint the trace for nothing.
      if (!hasStoredTrace(message)) return;

      const controller = new AbortController();
      traceRequestsRef.current.set(key, controller);
      try {
        const events: StreamEvent[] = [];
        let afterSeq = 0;
        let page: MessageTracePage | null = null;
        for (let pageCount = 0; pageCount < 1000; pageCount += 1) {
          page = await getMessageTrace(
            sessionId,
            messageId,
            afterSeq,
            controller.signal,
          );
          if (controller.signal.aborted) return;
          events.push(...page.events);
          if (page.complete || page.next_seq == null) break;
          if (page.next_seq <= afterSeq) return;
          afterSeq = page.next_seq;
        }
        if (!page || controller.signal.aborted) return;
        const metadata: MessageTraceMetadata = {
          turn_id: page.turn_id,
          total: page.total,
          last_seq: page.last_seq,
          truncated: false,
          tool_calls: message.trace.tool_calls,
          // The turn's span is measured over the whole stream and the trace
          // pages do not carry it, so dropping it here left the duration to be
          // re-derived from whatever events came back 鈥?and a turn that read
          // "11s" while collapsed read "12s" the moment it was opened.
          ...(typeof message.trace.started_at === "number"
            ? { started_at: message.trace.started_at }
            : {}),
          ...(typeof message.trace.ended_at === "number"
            ? { ended_at: message.trace.ended_at }
            : {}),
        };
        const preview = compactTracePreview(message.events ?? []);
        const evicted = traceCacheRef.current.retain(key, {
          events: preview.events,
          metadata: message.trace,
        });
        for (const [evictedKey, snapshot] of evicted) {
          const [evictedSession, evictedMessage] = evictedKey.split(":");
          dispatch({
            type: "SET_MESSAGE_TRACE",
            key: evictedSession,
            messageId: Number(evictedMessage),
            events: snapshot.events,
            trace: snapshot.metadata ?? {},
          });
        }
        dispatch({
          type: "SET_MESSAGE_TRACE",
          key: sessionId,
          messageId,
          events,
          trace: metadata,
        });
      } catch (reason) {
        // The open record says so and offers to load it again.
        if (!(reason instanceof DOMException && reason.name === "AbortError")) throw reason;
      } finally {
        if (traceRequestsRef.current.get(key) === controller) {
          traceRequestsRef.current.delete(key);
        }
      }
    },
    [],
  );

  /** This tab follows a live (or starting) turn of the conversation. */
  const ownsStream = useCallback((key: string) => {
    const runner = runnersRef.current.get(key);
    if (!runner) return false;
    const session = stateRef.current.sessions[key];
    return Boolean(session?.isStreaming || session?.activeTurnId);
  }, []);

  const unsentOnLoadRef = useRef(new Map<string, UnsentControl[]>());
  const loadSession = useCallback(
    async (
      sessionId: string,
      options?: { signal?: AbortSignal; revalidate?: boolean; preserveVisibleUnsent?: boolean },
    ) => {
      const generation = runtimeGeneration.current;
      // An explicit open takes a navigation ticket; a newer navigation (or
      // a new chat) while this read runs means it must not take focus.
      const ticket = options?.revalidate ? null : ++navigationRef.current;
      const modelRevision = modelSaveVersions.current.get(sessionId);
      const modelPending = modelSaveQueues.current.has(sessionId);
      const controlsAtRead = stateRef.current.sessions[sessionId];
      const messagesAtRead = controlsAtRead?.messages;
      const session = await getSession(sessionId, options?.signal);
      if (options?.signal?.aborted || generation !== runtimeGeneration.current) return;
      if (ticket !== null && navigationRef.current !== ticket) return;
      const key = session.session_id || session.id;
      // A background refresh is stale once the transcript moved on locally.
      if (options?.revalidate && messagesAtRead !== stateRef.current.sessions[key]?.messages) {
        return;
      }
      // This tab already streams the conversation: show it, never replace
      // the live transcript with an older snapshot.
      if (ownsStream(key)) {
        if (!options?.revalidate) dispatch({ type: "SELECT_SESSION", key });
        return;
      }
      const activeTurn = Array.isArray(session.active_turns)
        ? session.active_turns[0]
        : undefined;
      if (options?.revalidate) {
        // Background refresh of a session already on screen. Drop the whole
        // snapshot 鈥?data *and* the re-subscribe below 鈥?once a turn is live
        // locally: this tab is already receiving that turn's events, so
        // re-subscribing from ``after_seq: 0`` would replay them on top of
        // what we have, and the snapshot predates the turn anyway.
        const local = stateRef.current.sessions[key];
        if (!local || local.isStreaming || local.status === "running") return;
      }
      traceCacheRef.current.clear();
      const messages = hydrateMessages(session.messages ?? []);
      const loadedWorkspaceMode = normalizeWorkspaceMode(
        session.preferences?.workspace_mode,
        session.preferences?.capability,
      );
      const replyLanguageOverride = isResponseLanguage(
        session.preferences?.reply_language_override,
      )
        ? session.preferences.reply_language_override
        : null;
      // A stored `running` is only believable while it is recent 鈥?see
      // `resolveLoadedRunStatus`. A turn the backend never got to close out
      // (crash, restart) would otherwise open the conversation into a
      // permanent "answering" state: Stop instead of Send, with no stream to
      // stop and no way back except starting a new conversation.
      // A turn the server still lists is live whatever its timestamp says
      // (the coordinator forgets turns it no longer owns); a parked question
      // keeps waiting for its answer.
      const listedStatus = listedTurnStatus({
        hasActiveTurn: Boolean(activeTurn),
        activeTurnStatus: (activeTurn as { status?: string } | undefined)?.status,
        sessionStatus: session.status,
      });
      const loadedStatus: SessionRuntimeStatus = listedStatus === "running"
        ? "running"
        : listedStatus === "waiting_input"
          ? ("waiting_input" as SessionRuntimeStatus)
          : resolveLoadedRunStatus(
              (session.status as SessionRuntimeStatus | undefined) || "idle",
              Number(session.updated_at) > 0 ? Number(session.updated_at) * 1000 : 0,
              Date.now(),
              readStoredChatResponseTimeout() * 1000,
            );
      // Restore every pending submission. A matching client_submission_id on
      // a persisted user row is the only evidence that this particular send
      // was accepted; equal text from another tab is not enough.
      let restoredMessages = messages;
      let restoredStatus = loadedStatus;
      // The tab may have closed after the server accepted a first send but
      // before its session-binding event reached the browser. Reconcile that
      // still-unbound draft by submission ID when opening its real history.
      // Equal text, other drafts and genuinely unsent messages remain intact.
      const unboundDraftKey = draftFailedSubmissionKey(session.preferences?.workspace_id);
      for (const draftRecord of readFailedSubmissions(unboundDraftKey)) {
        if (serverContainsFailedSubmission(session.messages ?? [], draftRecord)) {
          clearFailedSubmission(unboundDraftKey, draftRecord.submissionId);
        }
      }
      const showsUnsent = !options?.revalidate && loadedStatus !== "running";
      for (const failedRecord of readFailedSubmissions(key)) {
        if (serverContainsFailedSubmission(session.messages ?? [], failedRecord)) {
          clearFailedSubmission(key, failedRecord.submissionId);
        } else if (showsUnsent) {
          restoredMessages = [
            ...restoredMessages,
            restoredFailedMessage(
              failedRecord,
              tipMessageId(buildVisiblePath(
                restoredMessages,
                normalizeSelectedBranches(session.preferences?.selected_branches),
              ).messages),
            ),
          ];
          restoredStatus = "failed";
        }
      }
      // A stale-card refresh must keep earlier unsent rows in this tab,
      // including ones that could not be saved. Never import another tab's
      // drafts or put an unsent row on top of a live turn.
      if (options?.revalidate && options.preserveVisibleUnsent && !activeTurn &&
          loadedStatus !== "running" && messagesAtRead?.some((row) => row.failedSubmission)) {
        const visible = buildVisiblePath(messagesAtRead, controlsAtRead?.selectedBranches).messages;
        const refreshed = buildVisiblePath(
          messages, normalizeSelectedBranches(session.preferences?.selected_branches),
        ).messages;
        let parentMessageId = tipMessageId(refreshed);
        for (const row of visible) {
          if (!row.failedSubmission || !row.failedSubmissionId ||
              session.messages?.some((message) => message.role === "user" &&
                message.metadata?.client_submission_id === row.failedSubmissionId)) continue;
          if (row.parentMessageId != null && row.parentMessageId > 0 &&
              !refreshed.some((message) => message.id === row.parentMessageId)) break;
          restoredMessages = [...restoredMessages, { ...row, parentMessageId }];
          parentMessageId = row.id ?? parentMessageId;
          restoredStatus = "failed";
        }
      }
      const snapshot: Action & SessionSnapshot = {
        type: options?.revalidate ? "REVALIDATE_SESSION" : "LOAD_SESSION",
        key,
        sessionId: key,
        title: session.title || "",
        messages: restoredMessages,
        activeTurnId: activeTurn?.turn_id || activeTurn?.id || null,
        status: restoredStatus,
        tools: Array.isArray(session.preferences?.tools)
          ? session.preferences.tools
          : [],
        // Old sessions stored Reading/Mastery as the capability itself. Once
        // promoted to a workspace mode, that value means the default Chat
        // action rather than a hidden legacy entry in the action picker.
        capability:
          session.preferences?.capability === loadedWorkspaceMode
            ? null
            : session.preferences?.capability || null,
        workspaceMode: loadedWorkspaceMode,
        knowledgeBases: Array.isArray(session.preferences?.knowledge_bases)
          ? session.preferences.knowledge_bases
          : [],
        // A model choice saved (or changed) while this read ran is newer
        // than the snapshot.
        llmSelection:
          modelPending || modelSaveQueues.current.has(key) ||
          modelSaveVersions.current.get(key) !== modelRevision
            ? stateRef.current.sessions[key]?.llmSelection ?? null
            : asLLMSelection(session.preferences?.llm_selection),
        masteryPathId:
          typeof session.preferences?.mastery_path_id === "string"
            ? session.preferences.mastery_path_id
            : null,
        masterySessionMode:
          typeof session.preferences?.mastery_session_mode === "string"
            ? session.preferences.mastery_session_mode
            : null,
        // The server is the truth for which course a conversation belongs to:
        // it is set from the launch URL, from the composer's pill, and from the
        // sidebar's "move to course", and every one of those writes here.
        workspaceId: session.preferences?.workspace_id || null,
        courseId:
          typeof session.preferences?.course_id === "string"
            ? session.preferences.course_id
            : "",
        personaSelection:
          typeof session.preferences?.persona === "string"
            ? session.preferences.persona
            : "",
        resourceSelection: {
          skills: asStringArray(session.preferences?.skills),
          mcp: asStringArray(session.preferences?.mcp),
        },
        // Historical `preferences.language` is only the last turn's account
        // default. The dedicated selector is the durable conversation choice.
        language: replyLanguageOverride ?? readStoredResponseLanguage(),
        replyLanguageOverride,
        selectedBranches: normalizeSelectedBranches(
          session.preferences?.selected_branches,
        ),
      };
      const loaded = {
        ...snapshot,
        serverControls: messageControls({
          activeCapability: snapshot.capability,
          knowledgeBases: snapshot.knowledgeBases,
          personaSelection: snapshot.personaSelection,
          resourceSelection: snapshot.resourceSelection,
        }),
      };
      // Controls the learner changed since the server last heard of them keep
      // their new value.
      const merged = mergeChangedControls(
        loaded,
        controlsKnownToServer(controlsAtRead),
        stateRef.current.sessions[key],
      );
      dispatch(merged);
      const activeTurnId = activeTurn?.turn_id || activeTurn?.id || "";
      if (activeTurnId && loadedStatus === "running") {
        // Reached on a revalidate too, when the turn is live on the server but
        // not in this tab (started in another tab, or our socket dropped) 鈥?        // that is exactly the case that still needs a subscribe. A turn we
        // just judged stale is not one of them: subscribing would open a
        // socket for a turn that will never speak again.
        sendThroughRunner(key, {
          type: "subscribe_turn",
          turn_id: activeTurnId,
          after_seq: 0,
        });
      } else if (activeTurnId && (listedStatus === "waiting_input" ||
          String(session.status || "") === "waiting_input")) {
        // A parked turn still owns the conversation's lease, and its ask_user
        // card only lives in the live event stream: nothing about the pause is
        // persisted as a message until the turn settles. Without a
        // resubscribe, a reload loses the card while the turn keeps waiting 鈥?        // the user can neither answer nor send, and only a backend restart
        // recovers the conversation. Send through the client's durable queue
        // rather than ``sendThroughRunner``: its retry gate drops a command
        // for a session that is not streaming, and a parked turn is exactly
        // that. Once per turn per tab is enough; the reducer de-duplicates a
        // replayed stream anyway.
        const resumeKey = `${key}:${activeTurnId}`;
        if (!resumedParkedTurnsRef.current.has(resumeKey)) {
          resumedParkedTurnsRef.current.add(resumeKey);
          const parked = ensureRunner(key);
          const subscribe = {
            type: "subscribe_turn",
            turn_id: activeTurnId,
            after_seq: 0,
          } as unknown as ClientCommand;
          followSubscribedTurn(parked, subscribe);
          parked.client.send(subscribe);
        }
      }
      // Subscribed first, then mirrored: an immediate send targets this
      // conversation without the new socket also resuming the turn above.
      stateRef.current = reducer(stateRef.current, merged);
      const unsent = unsentOnLoadRef.current.get(key);
      if (unsent) {
        unsentOnLoadRef.current.delete(key);
        dispatch({ type: "SET_UNSENT_CONTROLS", key, controls: unsent });
      }
      return messages;
    },
    [ensureRunner, hydrateMessages, sendThroughRunner, ownsStream, dispatch],
  );

  useLayoutEffect(() => {
    loadSessionRef.current = loadSession;
  }, [loadSession]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const current = state.selectedKey
      ? state.sessions[state.selectedKey]
      : null;
    writeStoredActiveSessionId(current?.sessionId ?? null);
  }, [state.selectedKey, state.sessions]);

  useEffect(() => {
    if (typeof window === "undefined") return;

    const syncLanguage = (language: string | null | undefined) => {
      dispatch({
        type: "SET_LANGUAGE",
        lang: resolveResponseLanguage(language, readStoredResponseLanguage()),
      });
    };
    const onResponseLanguage = (event: Event) => {
      const detail = (event as CustomEvent<{ language?: string }>).detail;
      syncLanguage(detail?.language);
    };
    const onStorage = (event: StorageEvent) => {
      if (event.key === RESPONSE_LANGUAGE_STORAGE_KEY)
        syncLanguage(event.newValue);
    };

    window.addEventListener(RESPONSE_LANGUAGE_EVENT, onResponseLanguage);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener(RESPONSE_LANGUAGE_EVENT, onResponseLanguage);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  // URL is now the source of truth for session loading.
  // Initialize a draft session, restoring first-message failures before a
  // server session ID exists. A page with a URL-selected session still wins.
  //
  // React flushes a child's effects before its parent's, so any page under
  // this provider has already picked and configured its session by the time
  // this runs 鈥?a plain NEW_SESSION here would throw that away (it is what
  // used to silently drop ``/chat?capability=鈥?mastery_path_id=鈥`). The
  // reducer decides on live state; this only supplies the key it may need.
  useEffect(() => {
    if (typeof window === "undefined") return;
    dispatch({
      type: "ENSURE_DRAFT_SESSION",
      key: makeDraftKey(),
      failedRecords: draftFailedSubmissions(),
    });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Idle recovery: if a streaming session receives no events for the
  // configured window (default 180s, set in Settings > Network), re-subscribe
  // from the last sequence. A quiet stream is not terminal: long research
  // calls can emit nothing for minutes, while a dropped browser connection
  // leaves the backend turn alive with replayable events.
  useEffect(() => {
    const CHECK_INTERVAL_MS = 10_000;

    const timer = setInterval(() => {
      const timeoutSeconds = readStoredChatResponseTimeout();
      const idleTimeoutMs = timeoutSeconds * 1000;
      const current = stateRef.current;
      for (const [key, session] of Object.entries(current.sessions)) {
        const decision = decideIdleTurnRecovery({
          isStreaming: session.isStreaming,
          hasPendingUserInput: hasPendingAskUserInMessages(
            session.messages,
            session.activeTurnId,
          ),
          activeTurnId: session.activeTurnId,
          lastSeq: session.lastSeq,
          updatedAt: session.updatedAt,
          now: Date.now(),
          idleTimeoutMs,
        });
        if (decision.kind === "none") {
          if (!session.isStreaming) stalledTicksRef.current.delete(key);
          continue;
        }

        if (decision.kind === "resubscribe") {
          // Avoid retrying on every watchdog tick while the re-subscription is
          // opening. The next event will replace this timestamp naturally.
          dispatch({ type: "STREAM_TOUCH", key });
          sendThroughRunner(key, decision.message);
          continue;
        }

        // A start that never produced a server turn id. A local timeout
        // cannot invent a terminal state, so ask the server (saved
        // conversation) or, for a draft, release the composer after a
        // second quiet window instead of leaving it "answering" forever.
        dispatch({ type: "STREAM_TOUCH", key });
        const idleTicks = (stalledTicksRef.current.get(key) ?? 0) + 1;
        stalledTicksRef.current.set(key, idleTicks);
        const stalled = decideStalledTurn({
          idleWithoutTurnId: true,
          hasSessionId: Boolean(session.sessionId),
          idleTicks,
        });
        if (stalled.kind === "release_unsent") {
          stalledTicksRef.current.delete(key);
          pendingSubmissionIdsRef.current.delete(key);
          dispatch({
            type: "STREAM_END",
            key,
            status: "failed",
            submissionFailed: true,
            failureCode: "turn_lost",
          });
          scheduleAutoRetry(key);
        } else if (stalled.kind === "reconcile" && session.sessionId) {
          const sessionId = session.sessionId;
          void getSession(sessionId).then((remote) => {
            const live = stateRef.current.sessions[key];
            if (!live?.isStreaming || live.activeTurnId) return;
            const activeTurn = remote.active_turns?.find((turn) => turn.turn_id);
            if (decideReconcileOutcome(Boolean(activeTurn)) === "reload" && activeTurn) {
              // The server owns a live turn this tab never heard about:
              // subscribe to it from the beginning instead of failing it.
              runnersRef.current.get(key)?.client.setResumeState(activeTurn.turn_id, 0);
              void sendThroughRunner(key, buildResumeTurn({ turnId: activeTurn.turn_id, afterSeq: 0 }));
              return;
            }
            stalledTicksRef.current.delete(key);
            dispatch({ type: "STREAM_END", key, status: "failed", failureCode: "turn_lost" });
            scheduleAutoRetry(key);
          }).catch(() => {
            /* unreachable server: the next quiet window asks again */
          });
        }
      }
    }, CHECK_INTERVAL_MS);

    return () => clearInterval(timer);
  }, [sendThroughRunner, scheduleAutoRetry]);

  const sendMessage = useCallback(
    (
      content: string,
      attachments?: OutgoingAttachment[],
      config?: Record<string, unknown>,
      notebookReferences?: NotebookReferencePayload[],
      historyReferences?: HistoryReferencePayload,
      options?: SendMessageOptions,
      questionNotebookReferences?: QuestionNotebookReferencePayload,
      persona?: string,
      memoryReferences?: MemoryReferencePayload,
    ) => {
      const currentState = stateRef.current;
      // A double click / double Enter delivers the same send twice before
      // React re-renders; the second copy is dropped (lib/chat-send-guard.ts).
      const sendNow = Date.now();
      const fingerprint = sendFingerprint(content, attachments, {
        config, notebookReferences, historyReferences, questionNotebookReferences,
        persona, memoryReferences,
        book: options?.bookReferences, reading: options?.readingReferences,
        parent: options?.parentMessageId, answer: options?.masteryAnswer,
        skip: options?.masterySkip, capability: options?.capability,
      });
      const replayAttempt = Boolean(
        options?.requestSnapshotOverride || options?.retrySubmissionId,
      );
      if (isDuplicateSend(pendingSendRef.current, {
        selectedKey: currentState.selectedKey,
        fingerprint,
        now: sendNow,
        replay: replayAttempt,
        frame: currentState,
        liveStreaming: currentState.selectedKey
          ? currentState.sessions[currentState.selectedKey]?.isStreaming === true
          : false,
      })) return Promise.resolve(false);
      const msgAttachments = attachments?.map((a) => ({
        type: a.type,
        filename: a.filename,
        base64: a.base64,
        url: a.url,
        mime_type: a.mime_type,
      }));
      let key = currentState.selectedKey;
      if (!key) {
        key = makeDraftKey();
        dispatch({ type: "NEW_SESSION", key });
      }
      if (!replayAttempt) {
        pendingSendRef.current = { key, fingerprint, at: sendNow, frame: currentState };
      }
      const session = currentState.sessions[key] ?? createSessionEntry(key);
      const replaySnapshot = options?.requestSnapshotOverride;
      // A draft's unsent turn belongs to the workspace it was written in.
      // Never replay it into a new chat of another workspace.
      if (replaySnapshot && !session.sessionId && replaySnapshot.workspaceId !== undefined &&
          draftFailedSubmissionKey(replaySnapshot.workspaceId) !==
            draftFailedSubmissionKey(session.workspaceId)) {
        // Say why nothing was sent, so Resend never looks like a dead button.
        notify(learnerNotice("draft_other_workspace", i18n.language), { tone: "info" });
        return Promise.resolve(false);
      }
      if (!replaySnapshot) markAutoRetry(key, "retried", false);
      const exactReplay = Boolean(options?.retrySubmissionId && replaySnapshot);
      const effectiveCapability =
        exactReplay ? (replaySnapshot?.capability ?? null) :
        replaySnapshot?.capability ??
        options?.capability ??
        session.activeCapability;
      const capabilityOnce = replaySnapshot
        ? replaySnapshot.capabilityOnce === true
        : Boolean(options?.capability);
      const effectiveWorkspaceMode =
        exactReplay ? (replaySnapshot?.workspaceMode ?? null) :
        replaySnapshot?.workspaceMode ?? session.workspaceMode;
      const effectiveTools =
        replaySnapshot?.enabledTools ?? options?.chatToolSelection ?? session.enabledTools;
      const effectiveKnowledgeBases =
        replaySnapshot?.knowledgeBases ?? session.knowledgeBases;
      const effectiveLLMSelection =
        exactReplay ? (replaySnapshot?.llmSelection ?? null) :
        replaySnapshot && "llmSelection" in replaySnapshot
          ? (replaySnapshot.llmSelection ?? null)
          : session.llmSelection;
      const effectiveMasteryPathId =
        exactReplay ? (replaySnapshot?.masteryPathId ?? null) :
        replaySnapshot?.masteryPathId ?? session.masteryPathId;
      const effectiveMasterySessionMode =
        exactReplay ? (replaySnapshot?.masterySessionMode ?? null) :
        replaySnapshot?.masterySessionMode ?? session.masterySessionMode;
      const effectiveLanguage =
        replaySnapshot?.language ??
        session.replyLanguageOverride ??
        readStoredResponseLanguage();
      // Persona resolution: replay snapshot wins; then an explicit per-call
      // persona (quiz follow-up surface); then the session-level preference.
      // Always a string 鈥?"" means Default / no persona.
      const effectivePersona =
        exactReplay ? (replaySnapshot?.persona ?? "") :
        replaySnapshot?.persona ?? persona ?? session.personaSelection ?? "";
      // Replays retain the original resource selection, including one-turn choices.
      const effectiveResources =
        exactReplay ? (replaySnapshot?.resourceSelection ?? emptyResourceSelection()) :
        replaySnapshot?.resourceSelection ?? session.resourceSelection ?? emptyResourceSelection();
      const effectiveMemoryReferences =
        exactReplay ? replaySnapshot?.memoryReferences :
        replaySnapshot?.memoryReferences ?? memoryReferences;
      const effectiveBookReferences =
        exactReplay ? replaySnapshot?.bookReferences :
        replaySnapshot?.bookReferences ?? options?.bookReferences;
      const effectiveReadingReferences =
        exactReplay ? replaySnapshot?.readingReferences :
        replaySnapshot?.readingReferences ?? options?.readingReferences;
      const effectiveAttachments =
        replaySnapshot?.attachments?.map((a) => ({
          type: a.type,
          filename: a.filename,
          base64: a.base64,
          url: a.url,
          mime_type: a.mime_type,
        })) ?? (exactReplay ? undefined : msgAttachments);
      const effectiveConfig = exactReplay ? replaySnapshot?.config : config ?? replaySnapshot?.config;
      const effectiveNotebookReferences =
        exactReplay ? replaySnapshot?.notebookReferences :
        replaySnapshot?.notebookReferences ?? notebookReferences;
      const effectiveHistoryReferences =
        exactReplay ? replaySnapshot?.historyReferences :
        replaySnapshot?.historyReferences ?? historyReferences;
      const effectiveQuestionNotebookReferences =
        exactReplay ? replaySnapshot?.questionNotebookReferences :
        replaySnapshot?.questionNotebookReferences ??
        questionNotebookReferences;
      const liveReadingFields = exactReplay ? {} : readingTurnFields(effectiveWorkspaceMode);
      const replaySelection = replaySnapshot?.readingSelection;
      const effectiveReadingTurnFields = exactReplay
        ? (replaySnapshot?.readingTurnFields ?? (replaySnapshot?.readingMaterialId
          ? {
              reading_material_id: replaySnapshot.readingMaterialId,
              ...(replaySnapshot.readingMaterialRevision
                ? { reading_material_revision: replaySnapshot.readingMaterialRevision }
                : {}),
              ...(replaySelection
                ? { reading_viewport: { selection: replaySelection.quote,
                    locator: replaySelection.locator } }
                : {}),
            }
          : {}))
        : replaySnapshot?.readingMaterialId
        ? {
            reading_material_id: replaySnapshot.readingMaterialId,
            ...(replaySnapshot.readingMaterialRevision
              ? {
                  reading_material_revision:
                    replaySnapshot.readingMaterialRevision,
                }
              : {}),
            // A regenerate answers the same passage, not whatever the reader
            // happens to have selected now.
            ...(replaySelection
              ? {
                  reading_viewport: {
                    selection: replaySelection.quote,
                    ...(replaySelection.locator
                      ? { locator: replaySelection.locator }
                      : {}),
                  },
                }
              : {}),
          }
        : liveReadingFields;
      const liveViewport = liveReadingFields.reading_viewport;
      const effectiveReadingSelection: ReadingSelectionSnapshot | undefined =
        replaySelection ??
        (liveReadingFields.reading_material_id && liveViewport?.selection
          ? {
              quote: liveViewport.selection,
              locator: liveViewport.locator ?? 0,
            }
          : undefined);
      const effectiveReadingMaterialId =
        effectiveReadingTurnFields.reading_material_id;
      const effectiveReadingMaterialRevision =
        effectiveReadingTurnFields.reading_material_revision;
      const effectiveTimedMediaId = replaySnapshot?.timedMediaId;
      const effectiveWatchingTurnFields = replaySnapshot?.watchingTurnFields ??
        (effectiveTimedMediaId ? { timed_media_id: effectiveTimedMediaId } : {});
      // Unsent first turns are filed under the draft's own workspace.
      const submissionStorageKey =
        session.sessionId ?? draftFailedSubmissionKey(session.workspaceId);
      // Computer access is fixed at the first send; a replay can only narrow
      // it (its stored record must still grant it, too).
      const storedReplayAccess = options?.retrySubmissionId
        ? (readFailedSubmissions(submissionStorageKey)
            .find((row) => row.submissionId === options.retrySubmissionId)
            ?.requestSnapshot as MessageRequestSnapshot | undefined)?.workspaceAccess
        : undefined;
      const workspaceAccess = replaySnapshot
        ? draftAccess(
            replaySnapshot.workspaceAccess,
            options?.retrySubmissionId ? { named: true, access: storedReplayAccess } : undefined,
          )
        : draftAccess("full");
      const requestSnapshot: MessageRequestSnapshot = replaySnapshot ?? {
        workspaceAccess,
        resourceSelection: {skills:[...effectiveResources.skills],mcp:[...effectiveResources.mcp]},
        content,
        capability: effectiveCapability,
        workspaceMode: effectiveWorkspaceMode,
        workspaceId: session.workspaceId ?? null,
        courseId: session.courseId.trim() || null,
        replyLanguageOverride: session.replyLanguageOverride ?? null,
        enabledTools: [...effectiveTools],
        knowledgeBases: [...effectiveKnowledgeBases],
        language: effectiveLanguage,
        ...(effectiveAttachments?.length
          ? { attachments: effectiveAttachments }
          : {}),
        ...(effectiveConfig && Object.keys(effectiveConfig).length > 0
          ? { config: effectiveConfig }
          : {}),
        ...(effectiveNotebookReferences?.length
          ? { notebookReferences: effectiveNotebookReferences }
          : {}),
        ...(effectiveHistoryReferences?.length
          ? { historyReferences: [...effectiveHistoryReferences] }
          : {}),
        ...(effectiveQuestionNotebookReferences?.length
          ? {
              questionNotebookReferences: [
                ...effectiveQuestionNotebookReferences,
              ],
            }
          : {}),
        ...(effectiveBookReferences?.length
          ? { bookReferences: effectiveBookReferences }
          : {}),
        ...(effectiveReadingReferences?.length
          ? { readingReferences: effectiveReadingReferences }
          : {}),
        ...(effectiveMasteryPathId
          ? { masteryPathId: effectiveMasteryPathId }
          : {}),
        ...(effectiveMasterySessionMode
          ? { masterySessionMode: effectiveMasterySessionMode }
          : {}),
        ...(options?.masteryAnswer ? { masteryAnswer: options.masteryAnswer } : {}),
        ...(options?.masterySkip ? { masterySkip: options.masterySkip } : {}),
        ...(effectivePersona ? { persona: effectivePersona } : {}),
        ...(effectiveMemoryReferences?.length
          ? { memoryReferences: [...effectiveMemoryReferences] }
          : {}),
        ...(effectiveLLMSelection
          ? { llmSelection: effectiveLLMSelection }
          : {}),
        ...(effectiveReadingMaterialId
          ? { readingMaterialId: effectiveReadingMaterialId }
          : {}),
        ...(effectiveReadingMaterialId && effectiveReadingMaterialRevision
          ? { readingMaterialRevision: effectiveReadingMaterialRevision }
          : {}),
        ...(effectiveReadingSelection
          ? { readingSelection: effectiveReadingSelection }
          : {}),
        ...(Object.keys(effectiveReadingTurnFields).length
          ? { readingTurnFields: effectiveReadingTurnFields }
          : {}),
        ...(capabilityOnce ? { capabilityOnce: true } : {}),
        ...(effectiveTimedMediaId
          ? { timedMediaId: effectiveTimedMediaId }
          : {}),
        ...(Object.keys(effectiveWatchingTurnFields).length
          ? { watchingTurnFields: effectiveWatchingTurnFields }
          : {}),
      };
      // Default the new message's parent to the tip of the currently-
      // visible path so the local chat tree stays connected during
      // streaming. The wire-level ``parent_message_id`` is computed
      // separately further down: only persisted (positive) ids or an
      // explicit ``null`` (root edit) are sent 鈥?optimistic negative ids
      // would be meaningless to the server.
      const visible = buildVisiblePath(
        session.messages,
        session.selectedBranches,
      ).messages;
      const tipId = tipMessageId(visible);
      const localParentId =
        options?.parentMessageId !== undefined
          ? options.parentMessageId
          : tipId;
      const wireParentId: number | null | undefined =
        options?.parentMessageId !== undefined
          ? options.parentMessageId
          : tipId !== null && tipId > 0
            ? tipId
            : undefined;
      const trackNewSubmission =
        options?.displayUserMessage !== false &&
        (content.trim() !== "" || Boolean(effectiveAttachments?.length));
      const submissionId = options?.retrySubmissionId ??
        (trackNewSubmission ? randomUuid() : undefined);
      const persistSubmission = Boolean(submissionId) &&
        (trackNewSubmission || Boolean(options?.retrySubmissionId));
      if (options?.displayUserMessage !== false) {
        dispatch({
          type: "ADD_USER_MSG",
          key,
          content,
          capability: effectiveCapability,
          attachments: effectiveAttachments,
          requestSnapshot,
          parentMessageId: localParentId,
          failedSubmissionId: submissionId,
        });
      }
      dispatch({
        type: "STREAM_START",
        key,
        startedAt: Date.now() / 1000,
        capability: effectiveCapability ?? "",
      });
      const {
        _persist_user_message: legacyPersistUserMessage,
        _course_id: _legacyCourseId,
        followup_question_context: followupQuestionContext,
        selection_tutor_context: selectionTutorContext,
        subagent_consult_budget: subagentConsultBudget,
        consult_partner_id: consultPartnerId,
        partner_discussion_group_id: partnerDiscussionGroupId,
        auto_route: autoRoute,
        ...finalTurnConfig
      } = effectiveConfig ?? {};
      const persistUserMessage =
        options?.persistUserMessage === false ||
        legacyPersistUserMessage === false
          ? false
          : undefined;
      // Persist before attempting the socket, including a first turn that
      // has no server session yet. Replays reuse their original identity.
      if (persistSubmission && submissionId) {
        const saved = storeFailedSubmission(submissionStorageKey, {
          content,
          capability: effectiveCapability,
          requestSnapshot,
          submissionId,
        });
        dispatch({
          type: "SET_SUBMISSION_PERSISTENCE", key, submissionId,
          saved: saved !== null,
        });
        if (!saved) {
          notify(i18n.t(
            "This unsent message could not be saved in your browser. Copy it before leaving this page.",
          ), { tone: "error", durationMs: 10_000 });
        }
      }
      if (submissionId) {
        pendingSubmissionIdsRef.current.set(key, {
          storageKey: submissionStorageKey,
          submissionId,
          visibleSubmissionIds: [
            ...session.messages
              .map((message) => message.failedSubmissionId)
              .filter((id): id is string => Boolean(id)),
            submissionId,
          ],
        });
      }
      return sendThroughRunner(
        key,
        buildStartTurnInput({
        content,
        clientSubmissionId: submissionId,
        // While the page's tool settings are unread, the backend resolves
        // them within the scope carried in the config.
        tools: hasOptionalToolScope(finalTurnConfig) ? null : effectiveTools,
        workspaceAccess,
        capability: effectiveCapability,
        workspaceMode: effectiveWorkspaceMode ?? "",
        knowledgeBases: effectiveKnowledgeBases,
        skills: effectiveResources.skills,
        mcp: effectiveResources.mcp,
        sessionId: session.sessionId,
        // Existing sessions inherit server ownership; new drafts declare it once.
        ...(!session.sessionId ? {
          workspaceId: exactReplay
            ? (replaySnapshot?.workspaceId ?? null)
            : (session.workspaceId ?? null),
        } : {}),
        courseId: exactReplay
          ? (replaySnapshot?.courseId ?? null)
          : (session.courseId.trim() || null),
        persistUserMessage,
        followupQuestionContext:
          followupQuestionContext && typeof followupQuestionContext === "object"
            ? (followupQuestionContext as Record<string, unknown>)
            : null,
        selectionTutorContext:
          selectionTutorContext && typeof selectionTutorContext === "object"
            ? (selectionTutorContext as Record<string, unknown>)
            : null,
        consultPartnerId: typeof consultPartnerId === "string" ? consultPartnerId : null,
        partnerDiscussionGroupId: typeof partnerDiscussionGroupId === "string" ? partnerDiscussionGroupId : null,
        subagentConsultBudget:
          typeof subagentConsultBudget === "number"
            ? subagentConsultBudget
            : null,
        autoRoute: typeof autoRoute === "boolean" ? autoRoute : null,
        capabilityOnce,
        attachments: effectiveAttachments,
        language: effectiveLanguage,
        // A draft has no session to PATCH yet. Persist its selector with the
        // first turn; existing sessions use their server-side preference.
        ...(!session.sessionId && (exactReplay
          ? replaySnapshot?.replyLanguageOverride
          : session.replyLanguageOverride)
          ? { replyLanguageOverride: exactReplay
              ? replaySnapshot?.replyLanguageOverride
              : session.replyLanguageOverride }
          : {}),
        notebookReferences: effectiveNotebookReferences,
        historyReferences: effectiveHistoryReferences,
        questionNotebookReferences: effectiveQuestionNotebookReferences,
        bookReferences: effectiveBookReferences,
        readingReferences: effectiveReadingReferences,
        masteryPathId: effectiveMasteryPathId || null,
        masterySessionMode: effectiveMasterySessionMode || null,
        masteryAnswer: options?.masteryAnswer ?? replaySnapshot?.masteryAnswer ?? null,
        masterySkip: options?.masterySkip ?? replaySnapshot?.masterySkip ?? null,
        // Immersive reading. Gated on the stable workspace mode as well as on
        // an open document: the reader outlives action switches and new
        // sessions, so Home must never inherit its source context.
        // Read from a module cell rather than context state so scrolling the
        // reader never re-renders the chat.
        readingWorkspaceId:
          effectiveReadingTurnFields.reading_workspace_id ?? null,
        readingMaterialId:
          effectiveReadingTurnFields.reading_material_id ?? null,
        readingMaterialRevision:
          effectiveReadingTurnFields.reading_material_revision ?? null,
        readingViewport: effectiveReadingTurnFields.reading_viewport ?? null,
        timedMediaId: effectiveTimedMediaId ?? null,
        timedMediaViewport: null,
        // Always sent (possibly ""): an explicit key is the backend's signal
        // to persist the value into session.preferences 鈥?"" clears back to
        // Default. Omitting the key would make the backend fall back to the
        // stored preference, so a clear could never propagate.
        persona: effectivePersona,
        memoryReferences: effectiveMemoryReferences,
        llmSelection: effectiveLLMSelection,
        capabilityConfig: finalTurnConfig,
        // Send ``parent_message_id`` only when we have a real (positive)
        // server id to chain under, or when the caller explicitly pinned
        // a parent (incl. ``null`` for editing the session's first
        // message). When the visible tip is still an optimistic
        // negative id, omit the key and let the backend auto-append to
        // the latest persisted row.
        parentMessageId: wireParentId,
        }),
      );
    },
    [makeDraftKey, sendThroughRunner, markAutoRetry],
  );

  const cancelStreamingTurn = useCallback(() => {
    // Stop must work even when the adapter state no longer carries the active
    // session (reload, draft handoff, stale key). The URL is the last known
    // conversation identity, so cancel that session directly.
    if (typeof window !== "undefined") {
      const segments = window.location.pathname.split("/").filter(Boolean);
      const urlSessionId = segments[segments.length - 1] || "";
      if (urlSessionId && urlSessionId !== "chat") {
        cancelSessionTurns(urlSessionId);
      }
    }
    const currentState = stateRef.current;
    const key = currentState.selectedKey;
    if (!key) return;
    const session = currentState.sessions[key];
    if (!session) return;
    const turnId = session.activeTurnId;
    const runner = runnersRef.current.get(key);
    const fallbackSessionId = session.sessionId || key;
    if (fallbackSessionId) {
      // A websocket send can be lost if the client disconnects right after
      // Stop, and after a reload the turn id may be gone entirely. The HTTP
      // endpoint cancels every active turn in this session, so the backend
      // cannot be left running with no subscriber.
      cancelSessionTurns(fallbackSessionId);
    }
    if (runner) {
      const turn = runner.turn || turnId;
      if (turn) {
        // Acknowledged and idempotent; survives a reconnect.
        requestStop(runner, turn);
      } else if (runner.sent) {
        // The start left this tab but the server has not named its turn
        // yet. Stop it the moment it does (see handleRunnerEvent).
        runner.cancelOnStart = true;
      } else {
        // Nothing left this tab: retire only this start's connection and
        // its pending connection retries.
        runner.client.disconnect();
        runnersRef.current.delete(key);
        if (giveBackAnswer(key)) return;
      }
    }
    if (session.isStreaming) {
      // Stop is not proof that the server accepted the user row. In
      // particular, before a turn ID exists another tab may have stored a
      // newer attempt with this same logical submission ID. Keep the record
      // until a server transcript or DONE proves acceptance.
      const pendingSubmission = pendingSubmissionIdsRef.current.get(key);
      if (pendingSubmission) pendingSubmissionIdsRef.current.delete(key);
      dispatch({
        type: "STREAM_END", key,
        status: pendingSubmission && !turnId ? "failed" : "cancelled",
        submissionFailed: Boolean(pendingSubmission && !turnId),
      });
    }
  }, [requestStop, giveBackAnswer]);

  const submitUserReply = useCallback(
    async (
      reply:
        | string
        | {
            text?: string;
            answers?: Array<{ questionId: string; text: string }>;
            /** The waiting-state version and turn the answering card was
             *  rendered for (a later question can look identical). */
            waiting_version?: number;
            waiting_turn_id?: string;
          },
    ): Promise<boolean> => {
      const currentState = stateRef.current;
      const key = currentState.selectedKey;
      const refuse = (reason: ReplyRefusal) => {
        replyRefusalRef.current = reason;
        return false;
      };
      replyRefusalRef.current = null;
      if (!key) return refuse("no_question");
      // The app was closed while a question waited: its card sends the answer
      // as the next message. Typed text goes the composer's own way, which
      // also carries what the learner attached to it.
      const sendAsNextMessage = async (): Promise<boolean> => {
        const view = stateRef.current.sessions[key];
        if (!view || view.isStreaming || stateRef.current.selectedKey !== key) return refuse("no_question");
        const tip = buildVisiblePath(view.messages, view.selectedBranches).messages.at(-1);
        const cardTurn = typeof reply === "string" ? null : reply.waiting_turn_id;
        if (!hasOpenQuestion(tip?.events) ||
            (cardTurn && !tip?.events?.some((event) => event.turn_id === cardTurn))) {
          return refuse("no_question");
        }
        const answers = typeof reply === "string" ? undefined : reply.answers;
        const text = answers &&
          openQuestionAnswer(tip?.events, answers, i18n.t("Skip this question and go on."));
        if (!text) return refuse(QUESTION_OPEN);
        return (await sendMessage(text)) !== false;
      };
      const session = currentState.sessions[key];
      const turnId = session?.activeTurnId;
      const pendingAskUser = session
        ? hasPendingAskUserInMessages(session.messages, turnId)
        : false;
      // Only meaningful while a turn is live. A paused ask_user turn can be
      // silent long enough for the socket to reconnect, so allow submission
      // whenever the unresolved card and active turn id are still present.
      if (!session || !turnId || (!session.isStreaming && !pendingAskUser)) {
        return sendAsNextMessage();
      }
      const existingRunner = runnersRef.current.get(key);
      // A Stop is on its way: an answer must not race it.
      if (existingRunner?.stopping || existingRunner?.cancelOnStart) return refuse("stopping");
      // The answer is bound to the question the learner saw (the rendered
      // state), and that question must still be the one waiting now.
      const rendered = ensureSelectedSession(renderedStateRef.current);
      const structured = typeof reply === "string" ? null : reply;
      if (rendered.key !== key || rendered.activeTurnId !== turnId) return refuse("stale_card");
      const gate = gateUserReply({
        activeTurnId: turnId,
        liveVersion: waitingVersionForView(session),
        livePermission: waitingVersionForView(session, true) === WAITING_PERMISSION,
        cardVersion: structured?.waiting_version ?? waitingVersionForView(rendered),
        cardTurnId: structured?.waiting_turn_id ?? null,
        hasAnswers: Boolean(structured?.answers?.length),
      });
      if (!gate.ok) return refuse(gate.reason);
      const message: import("@/features/chat/model/protocol").SubmitUserReplyMessage =
        {
          type: "submit_user_reply",
          turn_id: turnId,
        };
      if (typeof reply === "string") {
        message.text = reply;
      } else {
        if (typeof reply.text === "string") message.text = reply.text;
        if (Array.isArray(reply.answers)) message.answers = reply.answers;
      }
      if (gate.waitingVersion !== null) {
        (message as Record<string, unknown>).waiting_version = gate.waitingVersion;
      }
      const runner = ensureRunner(key);
      const question = pendingAskUserKeyInMessages(session.messages, turnId);
      const fingerprint = JSON.stringify([message, question]);
      // Retrying an unconfirmed answer reuses its idempotency key. The server
      // may already have accepted it even if its ACK was lost (#1648).
      // One delivery at a time: a second click joins the first, a different
      // answer waits its turn (the card re-enables when this settles).
      // A delivery for an earlier question does not hold up this one: the
      // server already settled that question and asked the next.
      if (runner.replyCommand?.pending && runner.replyCommand.question === question) {
        return runner.replyCommand.fingerprint === fingerprint
          ? runner.replyCommand.pending
          : refuse("stale_card");
      }
      const commandId = runner.replyCommand?.fingerprint === fingerprint
        ? runner.replyCommand.commandId
        : newCommandId();
      message.command_id = commandId;
      const delivery: NonNullable<TurnRunner["replyCommand"]> = { fingerprint, question, commandId };
      runner.replyCommand = delivery;
      delivery.pending = sendThroughRunner(key, message, { awaitAck: true });
      let accepted: boolean;
      try {
        accepted = await delivery.pending;
      } finally {
        delivery.pending = null;
      }
      if (accepted) return true;
      // Nobody waits any more. If the backend was started again, it is just
      // ending that turn, and only then can anything else be sent.
      if (!(await turnHasEnded(() => stateRef.current.sessions[key], turnId))) return refuse("stale_card");
      return sendAsNextMessage();
    },
    [ensureRunner, i18n, sendMessage, sendThroughRunner],
  );

  const takeReplyRefusal = useCallback(() => {
    const reason = replyRefusalRef.current;
    replyRefusalRef.current = null;
    return reason;
  }, []);

  const regenerateLastMessage = useCallback((replaySnapshot = false) => {
    const currentState = stateRef.current;
    const key = currentState.selectedKey;
    if (!key) return;
    const session = currentState.sessions[key];
    if (!session || !session.sessionId) return;
    if (session.isStreaming) return;
    // Two clicks before a re-render would pop two replies and start two turns.
    const regenerateNow = Date.now();
    if (isDuplicateSend(pendingSendRef.current, {
      selectedKey: key,
      fingerprint: REGENERATE_FINGERPRINT,
      now: regenerateNow,
      frame: currentState,
    })) return;
    // The flat list holds every sibling: regenerate the answer the learner
    // is looking at (the rendered tip), not the row appended last.
    const target = regenerateTarget(
      session.messages,
      buildVisiblePath(session.messages, session.selectedBranches).messages,
    );
    if (!target) return;
    pendingSendRef.current = {
      key, fingerprint: REGENERATE_FINGERPRINT, at: regenerateNow, frame: currentState,
    };
    // Both answer with the model the conversation has now (null included):
    // after a failure the learner is asked to choose another one and retry. A
    // replay takes everything else from the saved request, a fresh regeneration
    // the current language.
    const overrides: Record<string, unknown> = {
      llm_selection: session.llmSelection ?? null,
      ...(replaySnapshot
        ? { replay_snapshot: true }
        : { language: session.replyLanguageOverride ?? readStoredResponseLanguage() }),
    };
    // A research report follows its confirmed outline, not a question.
    const question = typeof target.replyTo === "number" ? target.replyTo : null;
    if (target.answer) {
      // The server replaces exactly this answer (never a newer sibling).
      if (target.targetAssistantId) overrides.target_assistant_id = target.targetAssistantId;
      // Kept with events and attachments so a rejection restores it exactly,
      // at its place and with the branch choice it had.
      pendingRegenerateRef.current.set(key, { ...target.answer });
      const priorChoice = question == null ? undefined : session.selectedBranches[String(question)];
      displacedPlacementRef.current.set(key, {
        restoreAt: target.restoreAt,
        ...(priorChoice !== undefined ? { priorChoice } : {}),
        question,
      });
      dispatch({ type: "DISPLACE_BRANCH_ANSWER", key, answer: target.answer });
    } else {
      pendingRegenerateRef.current.delete(key);
      displacedPlacementRef.current.set(key, { restoreAt: -1, question });
    }
    dispatch({
      type: "STREAM_START",
      key,
      startedAt: Date.now() / 1000,
      capability:
        (target.answer?.capability || target.question.capability) ??
        session.activeCapability ??
        "",
      replyParent: question,
    });
    void sendThroughRunner(key, {
      type: "regenerate",
      session_id: session.sessionId,
      overrides,
    });
  }, [sendThroughRunner, dispatch]);

  /** Re-read a transcript Resend could not read, once: on the next `online`
   *  event or after RESEND_RECHECK_DELAY_MS, whichever comes first, and only
   *  while that conversation is still on screen and still ends on the same
   *  failed message (any new send, regenerate or reply cancels it). */
  const scheduleResendRecheck = useCallback((key: string, failedTail: unknown) => {
    resendRecheckRef.current.get(key)?.();
    let settled = false;
    let timerId: ReturnType<typeof setTimeout> | null = null;
    const onOnline = () => run();
    const cancel = () => {
      settled = true;
      if (timerId !== null) {
        clearTimeout(timerId);
        retryTimersRef.current.delete(timerId);
      }
      if (typeof window !== "undefined") window.removeEventListener("online", onOnline);
      if (resendRecheckRef.current.get(key) === cancel) resendRecheckRef.current.delete(key);
    };
    function run() {
      if (settled) return;
      cancel();
      const live = stateRef.current;
      const liveSession = live.sessions[key];
      if (
        live.selectedKey !== key ||
        !liveSession ||
        liveSession.isStreaming ||
        liveSession.messages[liveSession.messages.length - 1] !== failedTail
      ) return;
      recheckingResendRef.current.add(key);
      void (async () => {
        try {
          await resendRef.current?.();
        } catch {
          /* best effort; the calm line and manual Retry stay */
        } finally {
          recheckingResendRef.current.delete(key);
        }
      })();
    }
    timerId = setTimeout(run, RESEND_RECHECK_DELAY_MS);
    retryTimersRef.current.add(timerId);
    if (typeof window !== "undefined") window.addEventListener("online", onOnline);
    resendRecheckRef.current.set(key, cancel);
  }, []);

  const resendLastMessage = useCallback(async () => {
    const currentState = stateRef.current;
    const key = currentState.selectedKey;
    if (!key) return;
    const session = currentState.sessions[key];
    if (!session) return;
    if (!isFailedTurnVisible(
      session.messages,
      session.selectedBranches,
      session.status,
      session.isStreaming,
    )) return;
    const lastUser = [...session.messages]
      .reverse()
      .find((m) => m.role === "user" && m.requestSnapshot);
    if (!lastUser?.requestSnapshot) return;
    // Retry the failed tail as a new turn, keeping the existing optimistic
    // user row visible (its snapshot is replayed verbatim).
    const retryUnsavedTail = () => {
      const live = stateRef.current;
      const liveSession = live.sessions[key];
      if (
        live.selectedKey !== key ||
        !liveSession ||
        !isFailedTurnVisible(
          liveSession.messages,
          liveSession.selectedBranches,
          liveSession.status,
          liveSession.isStreaming,
        )
      ) return;
      const liveLastUser = [...liveSession.messages]
        .reverse()
        .find((message) => message.role === "user" && message.requestSnapshot);
      if (!liveLastUser?.requestSnapshot) return;
      const lastMessage =
        liveSession.messages[liveSession.messages.length - 1];
      if (lastMessage?.role === "assistant") {
        pendingResendRef.current.set(key, { ...lastMessage });
      }
      // Remove the trailing failed assistant bubble so the new turn's
      // STREAM_START placeholder replaces it rather than stacking below.
      dispatch({ type: "POP_LAST_ASSISTANT", key });
      const snapshot = resendSnapshot(
        liveLastUser.requestSnapshot, liveLastUser.failedSubmissionCode, liveSession.llmSelection,
      );
      void sendMessage(
        snapshot.content,
        undefined,
        undefined,
        undefined,
        undefined,
        {
          displayUserMessage: false,
          requestSnapshotOverride: snapshot,
          retrySubmissionId: liveLastUser.failedSubmissionId,
          parentMessageId:
            typeof liveLastUser.parentMessageId === "number" &&
            liveLastUser.parentMessageId <= 0
              ? undefined
              : liveLastUser.parentMessageId,
        },
      ).then((sent) => {
        if (sent) return;
        const stash = pendingResendRef.current.get(key);
        pendingResendRef.current.delete(key);
        // A submission failure settles the tail itself (pops the
        // placeholder, flags the user row) 鈥?restoring the stash then
        // would resurrect an empty assistant bubble (#1594).
        const tail = stateRef.current.sessions[key]?.messages.at(-1);
        if (!stash || tail?.role === "user") return;
        dispatch({ type: "RESTORE_ASSISTANT", key, message: stash });
      });
    };
    // A draft has no server session to reconcile against 鈥?nothing was
    // persisted, so retry directly (#1594).
    if (!session.sessionId) {
      retryUnsavedTail();
      return;
    }
    // A dropped socket can hide a successfully persisted user row before its
    // DONE ids reach this tab. Query the server before deciding whether this
    // is a regenerate or a genuinely unsaved first attempt.
    if (resolvingResendRef.current.has(key)) return;
    resolvingResendRef.current.add(key);
    let remote: Awaited<ReturnType<typeof getSession>>;
    try {
      remote = await getSession(session.sessionId);
    } catch {
      resolvingResendRef.current.delete(key);
      // The transcript could not be read. Never answer the learner's click
      // with an error. An unsaved question is resent under its original
      // client_submission_id (ADR 0015), which the server deduplicates. A
      // saved one is never regenerated blind: the server may already hold
      // its answer, and a regenerate would replace it and bill a second
      // turn. It is re-read once (back online, or after a short wait); if it
      // still cannot be read, the calm line and the manual Retry stay.
      const unsaved = [...session.messages]
        .reverse()
        .find((message) => message.role === "user" && message.requestSnapshot);
      const outcome = decideUnreadableTranscript({
        savedUserRow: typeof unsaved?.id === "number" && unsaved.id > 0,
        isRecheck: recheckingResendRef.current.has(key),
      });
      if (outcome === "resend_unsaved") {
        retryUnsavedTail();
        return;
      }
      // Nothing was retried, so the calm line must not say it was.
      if (autoRetryInFlightRef.current.has(key)) markAutoRetry(key, "retried", false);
      if (outcome === "recheck_later") {
        const liveMessages = stateRef.current.sessions[key]?.messages ?? [];
        scheduleResendRecheck(key, liveMessages[liveMessages.length - 1]);
      }
      return;
    } finally {
      resolvingResendRef.current.delete(key);
    }
    const live = stateRef.current;
    const liveSession = live.sessions[key];
    if (
      live.selectedKey !== key ||
      !liveSession ||
      !isFailedTurnVisible(
        liveSession.messages,
        liveSession.selectedBranches,
        liveSession.status,
        liveSession.isStreaming,
      )
    ) return;
    const liveLastUser = [...liveSession.messages]
      .reverse()
      .find((message) => message.role === "user" && message.requestSnapshot);
    if (!liveLastUser?.requestSnapshot) return;
    const decision = decideFailedTurnReplay(
      liveSession.messages,
      { ...liveLastUser, requestSnapshot: liveLastUser.requestSnapshot },
      remote,
    );
    if (decision.kind === "refresh") {
      void loadSessionRef.current?.(session.sessionId);
      return;
    }
    if (decision.kind === "reconcile_regenerate") {
      dispatch({
        type: "RECONCILE_TURN",
        key,
        turnId: null,
        // Runtime storage can return PocketBase string IDs; the existing
        // reconciliation path preserves them despite its numeric legacy type.
        userMessageId: decision.userId as number,
        assistantMessageId: null,
      });
    }
    if (decision.kind === "regenerate" || decision.kind === "reconcile_regenerate") {
      regenerateLastMessage(true);
      return;
    }
    // The first attempt failed before the user row reached storage.
    retryUnsavedTail();
  }, [regenerateLastMessage, sendMessage, markAutoRetry, scheduleResendRecheck]);
  resendRef.current = resendLastMessage;

  const discardUnsentMessage = useCallback(() => {
    const key = stateRef.current.selectedKey;
    const session = key ? stateRef.current.sessions[key] : undefined;
    const tail = session?.messages.at(-1);
    if (!key || !session || session.isStreaming || !tail?.failedSubmission ||
        !tail.failedSubmissionId) return;
    clearFailedSubmission(
      session.sessionId ?? draftFailedSubmissionKey(session.workspaceId), tail.failedSubmissionId,
    );
    dispatch({ type: "DISCARD_UNSENT", key, submissionId: tail.failedSubmissionId });
  }, []);

  const derivedState = useMemo<ChatState>(() => {
    const current = ensureSelectedSession(state);
    return {
      sessionKey: current.key,
      sessionId: current.sessionId,
      sessionTitle: current.sessionTitle,
      enabledTools: current.enabledTools,
      activeCapability: current.activeCapability,
      workspaceMode: current.workspaceMode,
      knowledgeBases: current.knowledgeBases,
      llmSelection: current.llmSelection,
      masteryPathId: current.masteryPathId,
      masterySessionMode: current.masterySessionMode,
      workspaceId: current.workspaceId,
      courseId: current.courseId,
      personaSelection: current.personaSelection,
      resourceSelection: current.resourceSelection,
      serverControls: current.serverControls,
      messages: current.messages,
      isStreaming: current.isStreaming,
      replyRecovery: current.replyRecovery,
      currentStage: current.currentStage,
      language: current.language,
      replyLanguageOverride: current.replyLanguageOverride,
      selectedBranches: current.selectedBranches,
      lastTurnFailed: isFailedTurnVisible(
        current.messages,
        current.selectedBranches,
        current.status,
        current.isStreaming,
      ),
      submissionFailed: (() => {
        if (current.isStreaming) return false;
        const tail = current.messages[current.messages.length - 1];
        return (
          (current.status === "failed" || current.status === "rejected") &&
          tail?.role === "user" &&
          tail.failedSubmission === true
        );
      })(),
      submissionNeedsReview: (() => {
        const tail = current.messages[current.messages.length - 1];
        return tail?.role === "user" && tail.failedSubmissionNeedsReview === true;
      })(),
      submissionNotSaved: (() => {
        const tail = current.messages[current.messages.length - 1];
        return tail?.role === "user" && tail.failedSubmissionNotSaved === true;
      })(),
      submissionFailureCode: (() => {
        const tail = current.messages[current.messages.length - 1];
        return tail?.role === "user" ? tail.failedSubmissionCode ?? null : null;
      })(),
      autoRetriedFailure: Boolean(autoRetryView.retried[current.key]),
      retryingSilently: Boolean(autoRetryView.retrying[current.key]),
    };
  }, [state, autoRetryView]);

  const sessionStatuses = useMemo<Record<string, SessionStatusSnapshot>>(() => {
    const entries: Record<string, SessionStatusSnapshot> = {};
    for (const session of Object.values(state.sessions)) {
      if (!session.sessionId || session.status !== "running") continue;
      entries[session.sessionId] = {
        sessionId: session.sessionId,
        status: session.status,
        activeTurnId: session.activeTurnId,
        updatedAt: session.updatedAt,
      };
    }
    return entries;
  }, [state.sessions]);

  const setTools = useCallback((tools: string[]) => {
    dispatch({ type: "SET_TOOLS", tools });
  }, []);

  const setCapability = useCallback((cap: string | null) => {
    dispatch({ type: "SET_CAPABILITY", cap });
  }, []);

  const setKBs = useCallback((kbs: string[]) => {
    dispatch({ type: "SET_KB", kbs });
  }, []);

  const modelSaveQueues = useRef(new Map<string, Promise<unknown>>());
  const modelSaveVersions = useRef(new Map<string, number>());
  const modelSavedSelections = useRef(new Map<string, LLMSelection | null>());
  const setLLMSelection = useCallback((selection: LLMSelection | null) => {
    const current = stateRef.current;
    const key = current.selectedKey;
    if (!key) return;
    const session = current.sessions[key];
    const previous = session?.llmSelection ?? null;
    dispatch({ type: "SET_LLM_SELECTION", key, selection });
    if (!session?.sessionId) return;
    if (!modelSaveQueues.current.has(key)) modelSavedSelections.current.set(key, previous);
    const version = (modelSaveVersions.current.get(key) ?? 0) + 1;
    modelSaveVersions.current.set(key, version);
    const task = (modelSaveQueues.current.get(key) ?? Promise.resolve()).catch(() => undefined).then(() =>
      saveSessionModel(session.sessionId!, selection, session.workspaceId ?? undefined)
    ).then(() => { modelSavedSelections.current.set(key, selection); }).catch(() => {
      if (modelSaveVersions.current.get(key) === version) {
        dispatch({ type: "SET_LLM_SELECTION", key, selection: modelSavedSelections.current.get(key) ?? null });
        notify(learnerNotice("model_save", i18n.language), { tone: "info" });
      }
    }).finally(() => { if (modelSaveQueues.current.get(key) === task) modelSaveQueues.current.delete(key); });
    modelSaveQueues.current.set(key, task);
  }, []);

  const setMasteryPathId = useCallback((masteryPathId: string | null) => {
    const normalized = masteryPathId?.trim() || null;
    dispatch({ type: "SET_MASTERY_PATH_ID", masteryPathId: normalized });
  }, []);

  const setMasterySessionMode = useCallback((mode: string | null) => {
    dispatch({
      type: "SET_MASTERY_SESSION_MODE",
      mode: mode?.trim() || null,
    });
  }, []);

  const setCourseId = useCallback((courseId: string) => {
    dispatch({ type: "SET_COURSE_ID", courseId: courseId.trim() });
  }, []);

  const setPersonaSelection = useCallback((persona: string) => {
    dispatch({ type: "SET_PERSONA_SELECTION", persona });
  }, []);

  const setResourceSelection = useCallback((selection: ResourceSelection) => {
    dispatch({ type: "SET_RESOURCE_SELECTION", selection });
  }, []);

  const restoreUnsentControls = useCallback((key: string, controls: UnsentControl[]) => {
    if (stateRef.current.sessions[key]?.serverControls) {
      dispatch({ type: "SET_UNSENT_CONTROLS", key, controls });
    } else unsentOnLoadRef.current.set(key, controls);
  }, []);

  const setLanguage = useCallback((lang: string) => {
    dispatch({ type: "SET_LANGUAGE", lang });
  }, []);

  const setReplyLanguageOverride = useCallback(async (language: string | null) => {
    if (language !== null && !isResponseLanguage(language)) {
      throw new Error("Unsupported reply language");
    }
    const currentState = stateRef.current;
    const key = currentState.selectedKey;
    if (!key) return;
    const session = currentState.sessions[key];
    if (!session) return;
    if (!session.sessionId) {
      dispatch({ type: "SET_REPLY_LANGUAGE_OVERRIDE", key, language });
      return;
    }
    const updated = await updateSessionReplyLanguage(
      session.sessionId,
      language,
      session.workspaceId ?? undefined,
    );
    const saved = updated.preferences?.reply_language_override;
    dispatch({
      type: "SET_REPLY_LANGUAGE_OVERRIDE",
      key,
      language: isResponseLanguage(saved) ? saved : null,
    });
  }, []);

  const renameSessionTitle = useCallback(async (title: string) => {
    const trimmed = title.trim();
    if (!trimmed) return;
    const currentState = stateRef.current;
    const key = currentState.selectedKey;
    if (!key) return;
    const session = currentState.sessions[key];
    const sessionId = session?.sessionId;
    if (!sessionId) return;
    const updated = await updateSessionTitle(sessionId, trimmed);
    dispatch({
      type: "SET_SESSION_TITLE",
      key,
      title: updated.title || trimmed,
    });
  }, []);

  const newSession = useCallback(
    (configuration?: SessionConfiguration) => {
      const key = makeDraftKey();
      navigationRef.current += 1;
      dispatch({ type: "NEW_SESSION", key, configuration });
      // The provider stays mounted while /chat pages come and go. Restore
      // unsent first turns every time a page creates a fresh draft, too,
      // from the draft's own workspace.
      dispatch({
        type: "ENSURE_DRAFT_SESSION",
        key,
        failedRecords: draftFailedSubmissions(
          configuration?.workspaceId ?? stateRef.current.sessions[key]?.workspaceId,
        ),
      });
      return key;
    },
    [makeDraftKey],
  );

  const configureSession = useCallback(
    (configuration: SessionConfiguration, sessionKey?: string) => {
      dispatch({
        type: "CONFIGURE_SESSION",
        key: sessionKey,
        configuration,
      });
    },
    [],
  );

  const editMessage = useCallback(
    async (messageId: number, newContent: string): Promise<boolean> => {
      const generation = runtimeGeneration.current;
      const trimmed = newContent.trim();
      const currentState = stateRef.current;
      const key = currentState.selectedKey;
      const session = key ? currentState.sessions[key] : undefined;
      if (!trimmed || !key || !session) return false;
      // Edits create a new branch via a fresh turn 鈥?block while one is
      // already running so we don't queue against an in-flight stream
      // (matches the delete-turn guard).
      if (session.isStreaming) {
        notify(i18n.t(
          "An answer is still being written. Wait for it or press Stop, then send your change.",
        ), { tone: "info" });
        return false;
      }
      let original: MessageItem | undefined;
      try {
        original = await resolvePersistedMessage(
          session.messages,
          messageId,
          "user",
          async () =>
            session.sessionId
              ? await loadSession(session.sessionId)
              : undefined,
        );
      } catch (error) {
        console.error("Failed to edit message:", error);
      }
      // The learner may have opened another conversation meanwhile.
      if (generation !== runtimeGeneration.current || stateRef.current.selectedKey !== key) {
        return false;
      }
      if (!original) {
        notify(calmActionNotice(), { tone: "error" });
        return false;
      }
      // Only the words are edited: the files and references of the question stay.
      // The server takes the embedded pictures out of its documents again.
      const asked = original.requestSnapshot;
      sendMessage(
        trimmed,
        original.attachments?.filter((item) => !item.embedded),
        (asked?.capability || "chat") === (session.activeCapability || "chat")
          ? asked?.config
          : undefined,
        asked?.notebookReferences,
        asked?.historyReferences,
        {
          parentMessageId: original.parentMessageId ?? null,
          bookReferences: asked?.bookReferences,
          readingReferences: asked?.readingReferences,
        },
        asked?.questionNotebookReferences,
        undefined,
        asked?.memoryReferences,
      );
      return true;
    },
    [loadSession, sendMessage],
  );

  const switchBranch = useCallback(
    (parentMessageId: number | null, childId: number) => {
      const currentState = stateRef.current;
      const key = currentState.selectedKey;
      if (!key) return;
      const session = currentState.sessions[key];
      if (!session) return;
      const parentKey =
        parentMessageId == null ? "null" : String(parentMessageId);
      dispatch({
        type: "SET_SELECTED_BRANCH",
        key,
        parentKey,
        childId,
      });
      const sessionId = session.sessionId;
      if (!sessionId || childId < 0) return;
      const nextSelections = persistedBranchSelections({
        ...session.selectedBranches,
        [parentKey]: childId,
      });
      if (Object.keys(nextSelections).length === 0) return;
      // Fire-and-forget 鈥?local state is the source of truth for the UI;
      // the server copy only matters for reload-time hydration.
      updateBranchSelection(sessionId, nextSelections).catch((err) => {
        console.warn("Failed to persist branch selection:", err);
      });
    },
    [],
  );

  const deleteTurn = useCallback(
    async (messageId: number) => {
      const generation = runtimeGeneration.current;
      const currentState = stateRef.current;
      const key = currentState.selectedKey;
      if (!key) return;
      const session = currentState.sessions[key];
      if (!session || !session.sessionId) return;
      if (session.isStreaming) {
        notify(i18n.t(
          "An answer is still being written. Wait for it or press Stop, then delete.",
        ), { tone: "info" });
        return;
      }
      // Same optimistic-id race as editMessage (#739): after loadSession
      // dispatches, stateRef can still hold the negative sentinel until
      // React commits. Resolve from the returned snapshot instead.
      let target: MessageItem | undefined;
      try {
        target = await resolvePersistedMessage(
          session.messages,
          messageId,
          "user",
          async () =>
            session.sessionId
              ? await loadSession(session.sessionId)
              : undefined,
        );
      } catch {
        return;
      }
      if (!target || typeof target.id !== "number" || target.id < 0 || generation !== runtimeGeneration.current) return;
      const effectiveId = target.id;
      try {
        const deleted = [effectiveId, ...await deleteMessage(session.sessionId, effectiveId)];
        const shown = stateRef.current.sessions[key];
        dispatch({ type: "DELETE_TURN", key, deleted });
        const chosen = shown && withoutTurn(shown, deleted).selectedBranches;
        if (!chosen || chosen === shown.selectedBranches) return;
        updateBranchSelection(session.sessionId, persistedBranchSelections(chosen)).catch(
          (err) => console.warn("Failed to persist branch selection:", err),
        );
      } catch (err) {
        console.error("Failed to delete turn:", err);
        tellFailure(err, "delete");
      }
    },
    [loadSession],
  );

  // Memoize the context value so consumers don't re-render on every render of
  // this provider. Without this wrap, every stream-event-driven reducer
  // dispatch produced a fresh object identity, cascading a re-render through
  // every adapter consumer (chat page, composer, sidebar) on each
  // token. The callbacks below are already stable via useCallback; the only
  // things that should change identity are derivedState, sessionStatuses,
  // and sidebarRefreshToken.
  const value = useMemo<ChatContextValue>(
    () => ({
      state: derivedState,
      setTools,
      setCapability,
      setKBs,
      setLLMSelection,
      setMasteryPathId,
      setMasterySessionMode,
      setCourseId,
      setPersonaSelection,
      setResourceSelection,
      restoreUnsentControls,
      setLanguage,
      setReplyLanguageOverride,
      sendMessage,
      cancelStreamingTurn,
      submitUserReply,
      takeReplyRefusal,
      regenerateLastMessage,
      resendLastMessage,
      discardUnsentMessage,
      deleteTurn,
      editMessage,
      switchBranch,
      renameSessionTitle,
      newSession,
      configureSession,
      loadSession,
      showCachedSession,
      loadMessageTrace,
      releaseMessageTrace,
      selectedSessionId: derivedState.sessionId,
      sessionStatuses,
      sidebarRefreshToken: state.sidebarRefreshToken,
    }),
    [
      derivedState,
      setTools,
      setCapability,
      setKBs,
      setLLMSelection,
      setMasteryPathId,
      setMasterySessionMode,
      setCourseId,
      setPersonaSelection,
      setResourceSelection,
      restoreUnsentControls,
      setLanguage,
      setReplyLanguageOverride,
      sendMessage,
      cancelStreamingTurn,
      submitUserReply,
      takeReplyRefusal,
      regenerateLastMessage,
      resendLastMessage,
      discardUnsentMessage,
      deleteTurn,
      editMessage,
      switchBranch,
      renameSessionTitle,
      newSession,
      configureSession,
      loadSession,
      showCachedSession,
      loadMessageTrace,
      releaseMessageTrace,
      sessionStatuses,
      state.sidebarRefreshToken,
    ],
  );

  return <ChatCtx.Provider value={value}>{children}</ChatCtx.Provider>;
}

/** Transitional state adapter for surfaces that have not moved to store selectors yet. */
export function useChatStateAdapter() {
  const ctx = useContext(ChatCtx);
  if (!ctx)
    throw new Error(
      "useChatStateAdapter must be inside ChatStateAdapterProvider",
    );
  return ctx;
}

