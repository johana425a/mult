import { buildCancelTurn, buildResumeTurn, newCommandId } from "@/contracts/parse/turn-command";
import type { MessageAttachment } from "@/features/chat/ChatStateAdapter";
import { gateUserReply, WAITING_PERMISSION, waitingVersionOf } from "@/features/chat/model/chat-controls";
import type { MessageTraceMetadata } from "@/features/chat/trace/memory";
import { UnifiedTurnClient } from "@/features/chat/transport/UnifiedTurnClient";
import { addedToMessage, addToAnswer, AFTER_ANSWER_MS } from "@/lib/answer-addition";
import { apiFetch } from "@/lib/api";
import { hasOpenQuestion } from "@/lib/ask-user-state";
import {
  classifyTurnFailure,
  failureInputFromEvent,
  type LearnerFailureKind,
} from "@/lib/learner-failure";
import { buildVisiblePath } from "@/lib/message-branches";
import { publicResolvedModel } from "@/lib/resolved-model";
import type { SessionDetail } from "@/lib/session-api";
import {
  isRetractionMarker,
  recomputeAnswerContent,
  shouldAppendEventContent,
} from "@/lib/stream";

import type { LLMSelection, StartTurnMessage, StreamEvent, SubmitUserReplyMessage } from "../model/protocol";

/**
 * One conversation beside the main chat: the Little Tutor, a quiz follow-up,
 * the questions about a book page (ADR 0048).
 *
 * This is the one owner of how such a conversation runs a turn: it follows the
 * answer through a lost connection, stops it, passes a reply to a question,
 * and says how it ended. A panel only draws `SideChatState`.
 */
export interface SideChatMessage {
  /** The saved row, once the server named it. */
  id?: number;
  role: "user" | "assistant" | "system";
  content: string;
  /** Everything the turn reported, so that the panel can show its activity. */
  events?: StreamEvent[];
  /** When a saved turn ran: its saved events are only a preview. */
  trace?: MessageTraceMetadata;
  attachments?: MessageAttachment[];
  resolvedModel?: unknown;
}

/** How the last turn ended, when it did not end with a complete answer. */
export type SideChatEnd =
  | { kind: "stopped" }
  | { kind: "failed"; failure: LearnerFailureKind; partial: boolean; empty: boolean };

export interface SideChatState {
  messages: SideChatMessage[];
  isStreaming: boolean;
  currentStage: string;
  sessionId: string | null;
  activeTurnId: string | null;
  /** The model that writes the current answer, once the server named it. */
  resolvedModel: unknown;
  /** The model chosen for this chat, null for the default one. Not known
   *  before its first question. */
  llmSelection?: LLMSelection | null;
  /** Counts once `isStreaming` is false. */
  end: SideChatEnd | null;
}

export function emptySideChat(): SideChatState {
  return {
    messages: [],
    isStreaming: false,
    currentStage: "",
    sessionId: null,
    activeTurnId: null,
    resolvedModel: null,
    end: null,
  };
}

/** The parts of a saved session that a panel restores. */
export interface SavedSideChat {
  sessionId: string;
  messages: SideChatMessage[];
  llmSelection?: LLMSelection | null;
  /** The turn that is still running, if any. Its answer is not saved yet. */
  activeTurnId?: string | null;
}

export function savedSideChat(sessionId: string, session: SessionDetail): SavedSideChat {
  // A question that was asked again replaced its failed attempt, which the
  // server keeps as another branch.
  const rows = (session.messages ?? []).map((message) => ({ ...message, parentMessageId: message.parent_message_id }));
  return {
    sessionId,
    messages: buildVisiblePath(rows, session.preferences?.selected_branches).messages.map((message) => ({
      id: message.id,
      role: message.role,
      content: message.content || "",
      attachments: message.attachments ?? [],
      events: message.events ?? [],
      trace: message.trace,
      resolvedModel: message.metadata?.resolved_model,
    })),
    llmSelection: session.preferences?.llm_selection ?? null,
    activeTurnId: session.active_turns?.[0]?.turn_id,
  };
}

/** A typed reply, or the answers of a card with the question they belong to. */
export type SideChatReply = Pick<SubmitUserReplyMessage, "text" | "answers"> & {
  waiting_version?: number;
  waiting_turn_id?: string;
};

/** How long a Stop may stay unconfirmed before the panel ends the turn itself. */
const STOP_TIMEOUT_MS = 8_000;

function isTurnError(event: StreamEvent): boolean {
  return event.type === "error" && event.metadata?.turn_terminal === true;
}

/** The server did not take a command. Only a refused question ends anything. */
function isRefusal(event: StreamEvent): boolean {
  return isTurnError(event) && event.source === "transport";
}

/** Nothing follows: DONE, or a refusal of the question, which never got a turn. */
function isLast(event: StreamEvent): boolean {
  return event.type === "done" || isRefusal(event);
}

function withEvent(messages: SideChatMessage[], event: StreamEvent, resolvedModel: unknown): SideChatMessage[] {
  const last = messages[messages.length - 1];
  const ends = event.type === "done" || isTurnError(event);
  if (last?.role !== "assistant" && ends) return messages;
  const answer: SideChatMessage = last?.role === "assistant" ? last : { role: "assistant", content: "" };
  const events = [...(answer.events ?? []), event];
  const next: SideChatMessage = {
    ...answer,
    events,
    content: isRetractionMarker(event)
      ? recomputeAnswerContent(events)
      : shouldAppendEventContent(event)
        ? answer.content + event.content
        : answer.content,
    resolvedModel: resolvedModel ?? answer.resolvedModel,
  };
  return last?.role === "assistant" ? [...messages.slice(0, -1), next] : [...messages, next];
}

/** DONE names the rows that the turn saved. */
function withSavedIds(messages: SideChatMessage[], event: StreamEvent): SideChatMessage[] {
  const saved = { user: event.metadata?.user_message_id, assistant: event.metadata?.assistant_message_id };
  const question = messages.map((message) => message.role).lastIndexOf("user");
  return messages.map((message, index) => {
    const id = index >= question && message.role !== "system" ? saved[message.role] : undefined;
    return typeof id === "number" ? { ...message, id } : message;
  });
}

function endOf(messages: SideChatMessage[], event: StreamEvent, previous: SideChatEnd | null): SideChatEnd | null {
  const last = messages[messages.length - 1];
  const written = last?.role === "assistant" && last.content.trim().length > 0;
  const status = event.metadata?.status;
  if (status === "cancelled") return { kind: "stopped" };
  if (event.type === "error" || status === "failed" || status === "rejected") {
    // DONE follows the error that explains it and says less.
    if (event.type === "done" && previous) return previous;
    return {
      kind: "failed",
      failure: classifyTurnFailure(failureInputFromEvent(event)).kind,
      partial: written,
      empty: false,
    };
  }
  return written || hasOpenQuestion([event]) ? null : { kind: "failed", failure: "incomplete", partial: false, empty: true };
}

/** What one stream event changes in a side conversation. */
export function applySideChatEvent(previous: SideChatState, event: StreamEvent): SideChatState {
  // The turn runs on: what was refused is a reply or a Stop.
  if (previous.activeTurnId && isRefusal(event)) return previous;
  const resolvedModel = publicResolvedModel(event.metadata?.resolved_model) ?? previous.resolvedModel;
  const state = { ...previous, resolvedModel };
  if (event.type === "session" || event.type === "session_meta") {
    const sessionId = event.metadata?.session_id || event.session_id;
    const turnId = event.metadata?.turn_id || event.turn_id;
    return {
      ...state,
      sessionId: typeof sessionId === "string" && sessionId ? sessionId : state.sessionId,
      activeTurnId: state.isStreaming && typeof turnId === "string" && turnId ? turnId : state.activeTurnId,
    };
  }
  const messages = withSavedIds(withEvent(state.messages, event, resolvedModel), event);
  if (isLast(event)) {
    return {
      ...state,
      messages,
      isStreaming: false,
      currentStage: "",
      activeTurnId: null,
      end: endOf(messages, event, state.end),
    };
  }
  return {
    ...state,
    messages,
    end: isTurnError(event) ? endOf(messages, event, null) : state.end,
    activeTurnId: event.turn_id || state.activeTurnId,
    currentStage: event.type === "stage_start" ? event.stage
      : event.type === "stage_end" ? "" : state.currentStage,
  };
}

export class SideChatRunner {
  private current = emptySideChat();
  private client: UnifiedTurnClient | null = null;
  private request: { message: StartTurnMessage; receipt: string } | null = null;
  private replied: { fingerprint: string; commandId: string } | null = null;
  private stopping: { commandId: string; sent: boolean; timer: ReturnType<typeof setTimeout> } | null = null;
  private listening: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly options: {
      onChange: (state: SideChatState) => void;
      /** The server created the conversation, or continued it. */
      onSession?: (sessionId: string) => void;
    },
  ) {}

  get state(): SideChatState {
    return this.current;
  }

  /** The failed or stopped question can be asked again as it was. */
  get canRetry(): boolean {
    return !this.current.isStreaming && this.current.end !== null && this.request !== null;
  }

  /** Show a saved conversation, and follow the answer that is still written. */
  restore(saved: SavedSideChat): void {
    if (this.current.messages.length > 0 || this.current.isStreaming) return;
    const turnId = saved.activeTurnId || null;
    this.set({
      ...emptySideChat(),
      sessionId: saved.sessionId,
      messages: saved.messages,
      llmSelection: saved.llmSelection,
      isStreaming: turnId !== null,
      activeTurnId: turnId,
    });
    if (!turnId) return;
    const client = this.open();
    client.setResumeState(turnId, 0);
    client.connect();
  }

  /** False: an answer is still being written, so this was not sent. */
  ask(message: StartTurnMessage, question: SideChatMessage): boolean {
    if (this.current.isStreaming) return false;
    this.request = { message, receipt: newCommandId() };
    this.start([...this.current.messages, question]);
    return true;
  }

  /** Ask the last question again. What its failed attempt wrote is replaced. */
  retry(): void {
    if (!this.canRetry || !this.request) return;
    const { end, messages } = this.current;
    const question = messages.map((message) => message.role).lastIndexOf("user");
    // An unconfirmed message keeps its receipt: if the server did get it, its
    // answer is shown instead of a second one being written.
    if (end?.kind !== "failed" || end.failure !== "unsent") {
      const before = question > 0 ? messages[question - 1]!.id : null;
      this.request = {
        receipt: newCommandId(),
        message: {
          ...this.request.message,
          // Beside the failed attempt, not after it: the model and the saved
          // conversation would otherwise have the question twice.
          ...(before === undefined ? {} : { parent_message_id: before }),
        },
      };
    }
    this.start(messages.slice(0, question + 1));
  }

  /** Pass a reply to the question the turn waits on. False: it no longer waits. */
  async reply({ waiting_version, waiting_turn_id, ...reply }: SideChatReply): Promise<boolean> {
    const { activeTurnId, messages } = this.current;
    if (!this.client || !activeTurnId || this.stopping) return false;
    const events = messages[messages.length - 1]?.events;
    const liveVersion = waitingVersionOf(events, activeTurnId);
    const gate = gateUserReply({
      activeTurnId,
      liveVersion,
      livePermission: waitingVersionOf(events, activeTurnId, true) === WAITING_PERMISSION,
      cardVersion: waiting_version,
      cardTurnId: waiting_turn_id,
      hasAnswers: Boolean(reply.answers?.length),
    });
    if (!gate.ok) return false;
    const message: SubmitUserReplyMessage = {
      type: "submit_user_reply",
      turn_id: activeTurnId,
      ...reply,
      ...(gate.waitingVersion === null ? {} : { waiting_version: gate.waitingVersion }),
    };
    // An unconfirmed reply that is sent again counts once.
    const fingerprint = JSON.stringify(message);
    if (this.replied?.fingerprint !== fingerprint) this.replied = { fingerprint, commandId: newCommandId() };
    return this.client.sendAwaitingAck({ ...message, command_id: this.replied.commandId });
  }

  stop(): void {
    if (!this.current.isStreaming || this.stopping) return;
    // The server ends the turn and reports it. Without an answer from it, the
    // learner still gets the box back.
    this.stopping = {
      commandId: newCommandId(),
      sent: false,
      timer: setTimeout(() => this.finish({ kind: "stopped" }), STOP_TIMEOUT_MS),
    };
    this.sendStop();
  }

  dispose(): void {
    this.close();
  }

  private set(next: SideChatState): void {
    this.current = next;
    this.options.onChange(next);
  }

  private start(messages: SideChatMessage[]): void {
    if (!this.request) return;
    const client = this.open();
    const { llm_selection: llmSelection = this.current.llmSelection } = this.request.message;
    this.set({
      ...this.current,
      messages,
      llmSelection,
      isStreaming: true,
      currentStage: "",
      activeTurnId: null,
      resolvedModel: null,
      end: null,
    });
    // The receipt lets the server answer once, however often a broken
    // connection makes the browser deliver this message.
    client.send({
      ...this.request.message,
      session_id: this.current.sessionId,
      client_submission_id: this.request.receipt,
    });
    client.connect();
  }

  private open(): UnifiedTurnClient {
    this.close();
    const client = new UnifiedTurnClient(
      (event) => { if (this.client === client) this.receive(event); },
      // The transport gave up. It only does so while no turn is running.
      () => { if (this.client === client) this.finish({ kind: "failed", failure: "unsent", partial: false, empty: false }); },
    );
    this.client = client;
    return client;
  }

  private receive(event: StreamEvent): void {
    if (!this.current.isStreaming) {
      // After DONE come the title and what is added below the answer. Nothing
      // else may change a finished answer.
      if (addedToMessage(event) !== null) {
        this.set({ ...this.current, messages: addToAnswer(this.current.messages, event) });
      }
      return;
    }
    const sessionId = this.current.sessionId;
    this.set(applySideChatEvent(this.current, event));
    if (event.type === "session" && this.current.sessionId) {
      if (sessionId !== this.current.sessionId) this.options.onSession?.(this.current.sessionId);
    }
    if (this.current.isStreaming) {
      if (this.stopping) this.sendStop();
      return;
    }
    if (event.type === "done" && this.current.end === null) {
      this.forgetStop();
      this.listening = setTimeout(() => this.close(), AFTER_ANSWER_MS);
    } else this.close();
  }

  private sendStop(): void {
    const stopping = this.stopping;
    const turnId = this.current.activeTurnId;
    // Not named yet: its first event sends this Stop.
    if (!stopping || stopping.sent || !turnId || !this.client) return;
    stopping.sent = true;
    const client = this.client;
    client.sendAwaitingAck(buildCancelTurn(turnId, stopping.commandId)).then((accepted) => {
      // Declined: the turn is already over. Read how it ended.
      if (!accepted && this.client === client) client.send(buildResumeTurn({ turnId }), { durable: false });
    }).catch(() => undefined);
    if (this.current.sessionId) {
      // Also over HTTP, for a connection that is just being restored.
      void apiFetch(`/api/sessions/${encodeURIComponent(this.current.sessionId)}/cancel`, {
        method: "POST",
        skipAuthRedirect: true,
      }).catch(() => undefined);
    }
  }

  private finish(end: SideChatEnd): void {
    this.close();
    if (!this.current.isStreaming) return;
    this.set({ ...this.current, isStreaming: false, currentStage: "", activeTurnId: null, end });
  }

  private forgetStop(): void {
    if (this.stopping) clearTimeout(this.stopping.timer);
    this.stopping = null;
  }

  private close(): void {
    this.forgetStop();
    if (this.listening) clearTimeout(this.listening);
    this.listening = null;
    const client = this.client;
    this.client = null;
    client?.disconnect();
  }
}
