/**
 * The one owner of what a learner is told when a conversation turn fails.
 *
 * DeepSteam rule: no failure may interrupt a chat, and the learner never sees
 * an error code, a stack trace, a provider's English log sentence or a raw
 * i18n key. Every chat surface (chat, guided learning / mastery, reading,
 * book and partner chats all render through ChatMessageList) asks this module
 * two questions:
 *
 *   1. What kind of failure is this?  (`classifyTurnFailure`)
 *   2. What calm sentence do I show?  (`learnerFailureCopy`)
 *
 * and the recovery policy asks a third:
 *
 *   3. May I retry it once, silently?  (`shouldAutoRetryFailedTurn`)
 *
 * The copy lives here in both languages instead of the locale catalogs on
 * purpose: a missing catalog entry must never be able to put a key such as
 * `guidedLearning.errors.generic` on screen. Do not add a second mapping from
 * backend codes to text anywhere else; extend `CODE_KINDS` instead.
 *
 * This file is dependency-free so `node --test` can load it directly
 * (tests/learner-failure.test.mjs).
 */

export type LearnerFailureKind =
  /** The socket dropped, the worker or its lease was lost, the server restarted. */
  | "connection"
  /** The model provider or the shared execution service was briefly unavailable. */
  | "busy"
  /** The turn ended without a complete answer (internal error, budget, card missing). */
  | "incomplete"
  /** The provider refused this exact request; repeating it unchanged will not help. */
  | "rejected"
  /** The video/document revision the question referred to changed. */
  | "source_changed"
  /** The learning binding (mastery path, tool surface, workspace) changed mid-turn. */
  | "setup_changed"
  /** A model account / credential must be set up before any reply can work. */
  | "setup_needed"
  /** The message never reached the server; its text is kept as an unsent row. */
  | "unsent";

export interface TurnFailureInput {
  /** `metadata.error_code` of a terminal error / DONE event (TurnFailureCode etc.). */
  code?: unknown;
  /** `metadata.reason` of a transport/protocol error (start_turn_rejected, ...). */
  reason?: unknown;
  /** The event's `content`: server prose. Used only to recognise codes, never shown. */
  content?: unknown;
  /** `metadata.retryable` as the server reported it. */
  retryable?: unknown;
}

export interface TurnFailure {
  kind: LearnerFailureKind;
  /** May the client retry this turn once on its own, without asking? */
  autoRetry: boolean;
  /** Normalised code that decided the kind, for diagnostics only. */
  code: string;
}

/**
 * Backend failure codes, matched case-insensitively. Python TurnFailureCode,
 * orchestrator codes, Harness execution codes (integration/harness/*.mjs) and
 * DeepSteam RuntimeError prefixes all land here.
 */
const CODE_KINDS: Record<string, LearnerFailureKind> = {
  // TurnFailureCode (contracts/generated/turn-protocol.ts)
  worker_lost: "connection",
  lease_lost: "connection",
  coordination_unavailable: "busy",
  provider_error: "busy",
  internal_error: "incomplete",
  rejected: "rejected",
  server_shutdown: "connection",
  // Orchestrator / provider wrappers
  provider_unavailable: "busy",
  provider_transport: "connection",
  provider_rejected: "rejected",
  // Client-side transport outcomes (ChatStateAdapter)
  connection_lost: "connection",
  connection_unavailable: "connection",
  turn_lost: "connection",
  subscription_failed: "connection",
  // Admission rejections: the turn never started on the server
  start_turn_rejected: "unsent",
  invalid_command: "unsent",
  invalid_json: "unsent",
  unknown_message_type: "unsent",
  unsupported_protocol_version: "unsent",
  // Regenerate pre-flight rejections
  regenerate_rejected: "incomplete",
  regenerate_busy: "busy",
  nothing_to_regenerate: "incomplete",
  // DeepSteam Harness bridge (integration/harness_turn.py, harness/*.mjs)
  harness_unavailable: "busy",
  capability_finish_rejected: "incomplete",
  no_card: "incomplete",
  tool_budget: "incomplete",
  mastery_binding_changed: "setup_changed",
  surface_tool_unavailable: "setup_changed",
  surface_tool_arguments_required: "incomplete",
  model_overloaded: "busy",
  model_connection_failed: "connection",
  model_stream_incomplete: "incomplete",
  model_output_limit: "incomplete",
  malformed_response: "incomplete",
  structured_output_invalid: "incomplete",
  tool_stream_invalid: "incomplete",
  tool_choice_not_satisfied: "incomplete",
  execution_failed: "incomplete",
  process_timeout: "incomplete",
  operation_outcome_uncertain: "connection",
  missing_credential: "setup_needed",
  account_sign_in_required: "setup_needed",
  account_token_invalid: "setup_needed",
  unsupported_reasoning_effort: "setup_changed",
  // Backend turn recovery (deeptutor/services/llm/turn_recovery.py)
  transport: "connection",
  model_connection_interrupted: "connection",
  execution_connection_interrupted: "connection",
  execution_interrupted: "connection",
  execution_turn_incomplete: "incomplete",
  model_request_rejected: "rejected",
  invalid_request: "rejected",
  invalid_request_error: "rejected",
  context_length_exceeded: "rejected",
  model_authentication_required: "setup_needed",
  provider_auth_required: "setup_needed",
  authentication_error: "setup_needed",
  model_rate_or_quota_limit: "setup_needed",
  insufficient_quota: "setup_needed",
  insufficient_balance: "setup_needed",
  billing_hard_limit_reached: "setup_needed",
  econnreset: "connection",
  etimedout: "connection",
  econnrefused: "connection",
  // Reading/video source revision (deeptutor/reading/source_revision.py)
  execution_source_context_changed: "source_changed",
  source_changed: "source_changed",
  source_version_required: "source_changed",
  readingrevisionconflict: "source_changed",
};

/** Kinds the client may retry once without asking (ADR 0015: retry of a failed turn). */
const AUTO_RETRY_KINDS = new Set<LearnerFailureKind>([
  "connection",
  "busy",
  "incomplete",
]);

const CODE_TOKEN = /\b([A-Z][A-Z0-9_]{3,}|[a-z]+(?:_[a-z0-9]+)+)\b/g;

function normalize(value: unknown): string {
  return typeof value === "string" ? value.trim().toLowerCase() : "";
}

function lookup(value: unknown): [string, LearnerFailureKind] | null {
  const code = normalize(value);
  if (!code) return null;
  const kind = CODE_KINDS[code];
  return kind ? [code, kind] : null;
}

/** Codes embedded in server prose, e.g. "MASTERY_BINDING_CHANGED: ...". */
function codeInText(text: string): [string, LearnerFailureKind] | null {
  for (const match of text.matchAll(CODE_TOKEN)) {
    const found = lookup(match[1]);
    if (found) return found;
  }
  if (text.includes("ReadingRevisionConflict")) {
    return ["readingrevisionconflict", "source_changed"];
  }
  return null;
}

/** Known English/Chinese server sentences that carry no code. */
function kindFromProse(text: string): [string, LearnerFailureKind] | null {
  const lower = text.toLowerCase();
  if (lower.includes("rejected this request as invalid")) return ["provider_rejected", "rejected"];
  if (lower.includes("did not complete this request")) return ["provider_unavailable", "busy"];
  if (
    lower.includes("material has changed") ||
    lower.includes("source changed during this answer") ||
    text.includes("资料已更新")
  ) {
    return ["execution_source_context_changed", "source_changed"];
  }
  if (
    lower.includes("worker executing this turn was lost") ||
    lower.includes("connection lost") ||
    lower.includes("couldn't reach the server") ||
    lower.includes("failed to fetch") ||
    lower.includes("network")
  ) {
    return ["connection_lost", "connection"];
  }
  return null;
}

/** Decide the kind of a failed turn from whatever the backend supplied. */
export function classifyTurnFailure(input: TurnFailureInput = {}): TurnFailure {
  const text = typeof input.content === "string" ? input.content : "";
  const found =
    lookup(input.code) ??
    lookup(input.reason) ??
    codeInText(text) ??
    kindFromProse(text);
  const [code, kind] = found ?? ["unknown", "incomplete" as LearnerFailureKind];
  // The server's explicit `retryable: false` always wins over our table, so a
  // retry can never repeat a turn the backend said must not be repeated.
  const autoRetry = AUTO_RETRY_KINDS.has(kind) && input.retryable !== false;
  return { kind, autoRetry, code };
}

/**
 * The kind to describe for a message that never became a turn. Connection
 * trouble and plain admission rejections read as "not sent yet"; a changed
 * source or setup keeps its own explanation, since resending alone won't help.
 */
export function submissionFailureKind(code: unknown): LearnerFailureKind {
  const { kind } = classifyTurnFailure({ code });
  return kind === "source_changed" || kind === "setup_changed" ||
    kind === "setup_needed" || kind === "rejected"
    ? kind
    : "unsent";
}

export type LearnerLanguage = "zh" | "en";

export function learnerLanguage(language: unknown): LearnerLanguage {
  return typeof language === "string" && language.toLowerCase().startsWith("zh")
    ? "zh"
    : "en";
}

type Pair = Record<LearnerLanguage, string>;

const LEAD: Record<LearnerFailureKind, Pair> = {
  connection: {
    zh: "网络刚才断开了一下，这次回复没完成。",
    en: "The connection dropped for a moment, so this reply didn't finish.",
  },
  busy: {
    zh: "模型服务这会儿有点忙，这次回复没完成。",
    en: "The model service was busy for a moment, so this reply didn't finish.",
  },
  incomplete: {
    zh: "这次回复没完成。",
    en: "This reply didn't finish.",
  },
  rejected: {
    zh: "这次请求没能被处理，换个说法可能会更顺利。",
    en: "This request couldn't be handled as written; rephrasing it may help.",
  },
  source_changed: {
    zh: "资料刚刚更新了，之前的聊天和笔记都还在。重新打开当前资料后再问一次就好。",
    en: "The material was just updated; your chat and notes are kept. Reopen it and ask again.",
  },
  setup_changed: {
    zh: "学习设置刚刚变了，这次回复没完成。",
    en: "The learning setup changed just now, so this reply didn't finish.",
  },
  setup_needed: {
    zh: "模型账号这边需要处理一下（登录或额度），在「设置」里看一眼后再继续就好。",
    en: "The model account needs attention (sign-in or usage limit). Check Settings, then continue.",
  },
  unsent: {
    zh: "消息还没发出去，内容已经保留。",
    en: "Your message hasn't been sent yet; its text is kept.",
  },
};

const RETRIED: Pair = {
  zh: "这次回复没完成，我已经自动重试了。",
  en: "This reply didn't finish, and I already retried it automatically.",
};

const UNSENT_RETRIED: Pair = {
  zh: "消息还没发出去，我已经自动重发过一次，内容都保留着。",
  en: "Your message hasn't gone through yet; I already resent it once automatically, and its text is kept.",
};

const PARTIAL: Pair = {
  zh: "回复中途停下了，已写出的部分保留在上面。",
  en: "The reply stopped partway; what was written is kept above.",
};

const EMPTY: Pair = {
  zh: "这次没有生成回复。",
  en: "No reply was generated this time.",
};

const CONTINUE: Pair = {
  zh: "可以直接再发一条消息继续。",
  en: "You can simply send a new message to continue.",
};

const STOPPED: Pair = { zh: "已停止。", en: "Stopped." };

const REGENERATE: Pair = { zh: "重新生成", en: "Regenerate" };
const SEND_AGAIN: Pair = { zh: "重新发送", en: "Send again" };

export interface LearnerFailureCopyInput {
  kind: LearnerFailureKind;
  language: unknown;
  /** The client already retried this turn once on its own. */
  autoRetried?: boolean;
  /** Part of the answer is on screen and kept. */
  partial?: boolean;
  /** The turn produced nothing at all (no error event either). */
  empty?: boolean;
  /** A retry button is rendered next to the line. */
  canRetry?: boolean;
}

export interface LearnerFailureCopy {
  /** The single calm line, including the hint when a retry action exists. */
  text: string;
  /** Label for the retry action. */
  actionLabel: string;
}

/** The one line shown to the learner, and the label of its retry action. */
export function learnerFailureCopy(input: LearnerFailureCopyInput): LearnerFailureCopy {
  const lang = learnerLanguage(input.language);
  const unsent = input.kind === "unsent";
  const actionLabel = (unsent ? SEND_AGAIN : REGENERATE)[lang];
  let lead: string;
  if (input.autoRetried && unsent) lead = UNSENT_RETRIED[lang];
  else if (input.autoRetried && input.kind !== "source_changed") lead = RETRIED[lang];
  else if (input.partial && AUTO_RETRY_KINDS.has(input.kind)) lead = PARTIAL[lang];
  else if (input.empty) lead = EMPTY[lang];
  else lead = LEAD[input.kind][lang];
  if (input.kind === "source_changed" || input.kind === "setup_needed") {
    return { text: lead, actionLabel };
  }
  if (!input.canRetry) {
    const next = CONTINUE[lang];
    return { text: lang === "zh" ? `${lead}${next}` : `${lead} ${next}`, actionLabel };
  }
  const hint = lang === "zh"
    ? `点「${actionLabel}」再试一次。`
    : `Tap ${actionLabel} to try again.`;
  return { text: lang === "zh" ? `${lead}${hint}` : `${lead} ${hint}`, actionLabel };
}

export function learnerStoppedText(language: unknown): string {
  return STOPPED[learnerLanguage(language)];
}

/**
 * Something other than a turn failed while the learner was in a conversation
 * (opening a session, saving a model choice, changing a mode, confirming an
 * answer). These are the only sentences such paths may show.
 */
export type LearnerNoticeKind =
  | "session_open"
  | "mode_change"
  | "model_save"
  | "answer_confirm"
  | "regenerate_declined"
  | "summary_action";

const NOTICES: Record<LearnerNoticeKind, Pair> = {
  session_open: {
    zh: "这个学习会话暂时没打开，可以稍后再试，或者新开一个会话。",
    en: "This learning session didn't open just now. Try again shortly or start a new one.",
  },
  mode_change: {
    zh: "模式这次没切换成功，当前模式保持不变，可以再点一次。",
    en: "The mode didn't change this time; the current mode is kept. Try once more.",
  },
  model_save: {
    zh: "模型选择这次没保存上，已恢复为原来的选择，可以再选一次。",
    en: "The model choice wasn't saved; the previous choice is kept. Pick it again to retry.",
  },
  answer_confirm: {
    zh: "答案还没确认送达，内容已保留，可以再提交一次。",
    en: "Your answer wasn't confirmed yet; it's kept so you can submit it again.",
  },
  regenerate_declined: {
    zh: "这次没能重新生成，原来的回答还保留着。",
    en: "Couldn't regenerate this time; the previous answer is kept.",
  },
  summary_action: {
    zh: "这一步这次没完成，可以再点一次。",
    en: "This step didn't finish this time. Try once more.",
  },
};

export function learnerNotice(kind: LearnerNoticeKind, language: unknown): string {
  return NOTICES[kind][learnerLanguage(language)];
}

/**
 * An error whose message was written for the learner (already translated and
 * calm). Anything else thrown on a conversation path is replaced by a notice.
 */
export class LearnerFacingError extends Error {
  readonly learnerFacing = true;
}

function isLearnerFacing(error: unknown): error is { message: string } {
  return Boolean(
    error &&
      typeof error === "object" &&
      (error as { learnerFacing?: unknown }).learnerFacing === true &&
      typeof (error as { message?: unknown }).message === "string",
  );
}

/** The text for a caught error on a conversation path. Never raw. */
export function learnerErrorText(
  error: unknown,
  fallback: LearnerNoticeKind,
  language: unknown,
): string {
  if (isLearnerFacing(error) && error.message.trim()) return error.message;
  return learnerNotice(fallback, language);
}
