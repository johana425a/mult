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
  /** The model service was never reached: no network, or a proxy that is not running. */
  | "unreachable"
  /** The disk of this computer has no room for anything new. */
  | "disk_full"
  /** The folder of the workspace is gone: an unplugged drive, a renamed or moved folder. */
  | "folder_missing"
  /** Nothing can be saved in the folder of the workspace. */
  | "folder_read_only"
  /** The model went in circles, and the Host ended the answer. */
  | "repeating"
  /** The answer is longer than the model can write; the rest comes with "continue". */
  | "too_much"
  /** The model sent back nothing, several times. */
  | "no_answer"
  /** The model provider was briefly unavailable. */
  | "busy"
  | "limited"
  /** DeepSteam's own task service did not answer. The model is not at fault. */
  | "service_down"
  /** The turn ended without a complete answer (internal error, budget, card missing). */
  | "incomplete"
  /** The provider refused this exact request; repeating it unchanged will not help. */
  | "rejected"
  /** The video/document revision the question referred to changed. */
  | "source_changed"
  /** The learning binding (mastery path, tool surface, workspace) changed mid-turn. */
  | "setup_changed"
  /** The mastery topic/path bound to this chat changed; the next send uses the new one. */
  | "topic_changed"
  /** A learning tool the turn needed (surface tool) could not be loaded. */
  | "tool_unavailable"
  /** The message had nothing answerable (no text, no readable source). */
  | "input_required"
  /** Another answer in this conversation is still being written (e.g. another window). */
  | "in_progress"
  /** The model account reached a usage limit / quota that does not clear by itself. */
  | "usage_limit"
  /** A model account / credential must be signed in or connected again. */
  | "setup_needed"
  /** The provider does not know the selected model (its name or address is wrong). */
  | "model_missing"
  /** No model was chosen, or the chosen one was removed or is not allowed. */
  | "model_needed"
  /** The message itself is longer than the selected model can read. */
  | "too_long"
  | "window_small"
  | "address_wrong"
  /** The service takes nothing from this network, or its website protection stopped the request. */
  | "blocked"
  /** The selected model reads text only and the message has a picture. */
  | "image_unsupported"
  /** The certificate of the model service was refused (clock, proxy, security software). */
  | "unverified"
  /** The month's cost reached the limit that the learner set. */
  | "limit_reached"
  /** The model's safety check stopped the answer; the same words are stopped again. */
  | "declined"
  /** The model, or the program that runs it, cannot call tools. */
  | "no_tools"
  /** The message never reached the server; its text is kept as an unsent row. */
  | "unsent";

export interface TurnFailureInput {
  /**
   * `metadata.cause_code`: the backend's explicit learner-facing cause on a
   * terminal turn error or protocol_error. When present and known it decides
   * the kind; the other fields are only a fallback for older servers.
   */
  cause?: unknown;
  /**
   * The server's admission reason for a refused start/regenerate
   * (turn_rejection.py: turn_in_progress, updating, invalid_request, ...).
   */
  rejection?: unknown;
  /** `metadata.error_code` of a terminal error / DONE event (TurnFailureCode etc.). */
  code?: unknown;
  /** `metadata.reason` of a transport/protocol error (start_turn_rejected, ...). */
  reason?: unknown;
  /** The event's `content`: server prose. Used only to recognise codes, never shown. */
  content?: unknown;
  /** `metadata.retryable` as the server reported it. */
  retryable?: unknown;
  /**
   * `metadata.auto_retry` on the terminal ERROR / DONE (and replayed turns).
   * `false` means the server forbids a silent retry of this turn.
   */
  autoRetry?: unknown;
  /**
   * `metadata.side_effects` on the terminal ERROR / DONE. `true` means the
   * failed attempt already ran tools, wrote state or posed a card, so a
   * silent regenerate would repeat them.
   */
  sideEffects?: unknown;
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
  harness_unavailable: "service_down",
  // A previous task in this conversation was still finishing; the bridge stops
  // it and the next attempt is admitted (harness_execution.py _admit).
  execution_conversation_busy: "busy",
  execution_turn_failed: "incomplete",
  model_configuration_changed: "setup_changed",
  capability_finish_rejected: "incomplete",
  no_card: "incomplete",
  tool_budget: "incomplete",
  mastery_binding_changed: "topic_changed",
  surface_tool_unavailable: "tool_unavailable",
  surface_tool_arguments_required: "incomplete",
  input_required: "input_required",
  harness_input_required: "input_required",
  user_input_unavailable: "incomplete",
  file_delivery_failed: "incomplete",
  delivery_snapshot_required: "incomplete",
  delivery_snapshot_changed: "incomplete",
  delivery_scope_changed: "incomplete",
  workspace_model_configuration_changed: "setup_changed",
  model_overloaded: "busy",
  model_connection_failed: "connection",
  model_stream_incomplete: "incomplete",
  model_output_limit: "too_much",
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
  native_provider_unsupported: "setup_needed",
  native_provider_transport_budget: "connection",
  // integration/model_failures.py (Harness model calls)
  model_execution_failed: "incomplete",
  model_tls_failed: "unverified",
  spending_limit_reached: "limit_reached",
  model_declined: "declined",
  epipe: "connection",
  und_err_socket: "connection",
  und_err_connect_timeout: "connection",
  und_err_headers_timeout: "connection",
  und_err_body_timeout: "connection",
  // Backend turn recovery (deeptutor/services/llm/turn_recovery.py)
  transport: "connection",
  model_connection_interrupted: "connection",
  model_unreachable: "unreachable",
  disk_full: "disk_full",
  model_repeats_itself: "repeating",
  execution_connection_interrupted: "connection",
  execution_interrupted: "connection",
  execution_turn_incomplete: "incomplete",
  model_request_rejected: "rejected",
  invalid_request: "rejected",
  invalid_request_error: "rejected",
  context_length_exceeded: "too_long",
  context_window_exceeded: "too_long",
  model_context_exceeded: "too_long",
  content_too_long: "too_long",
  model_window_too_small: "window_small",
  image_input_unsupported: "image_unsupported",
  model_vision_unsupported: "image_unsupported",
  model_not_found: "model_missing",
  model_address_wrong: "address_wrong",
  model_access_blocked: "blocked",
  model_selection_required: "model_needed",
  model_selection_unavailable: "model_needed",
  model_not_allowed: "model_needed",
  model_tools_unsupported: "no_tools",
  model_json_unsupported: "rejected",
  model_execution_capacity: "busy",
  model_execution_expired: "incomplete",
  model_authentication_required: "setup_needed",
  provider_auth_required: "setup_needed",
  authentication_error: "setup_needed",
  // A plain rate limit clears by itself; see `refineKind` for the quota case.
  model_rate_or_quota_limit: "busy",
  model_limited_for_minutes: "limited",
  // The Host's own names; turns saved by an earlier version still carry them.
  auth: "setup_needed",
  invalid_credential: "setup_needed",
  quota: "usage_limit",
  account_quota: "usage_limit",
  rate_limit: "busy",
  server: "busy",
  timeout: "connection",
  empty_response: "no_answer",
  insufficient_quota: "usage_limit",
  insufficient_balance: "usage_limit",
  billing_hard_limit_reached: "usage_limit",
  econnreset: "connection",
  etimedout: "connection",
  econnrefused: "connection",
  // Aliases the backend folds into its named causes (turn_recovery.py)
  source_context_changed: "source_changed",
  surface_tool_failed: "tool_unavailable",
  surface_context_expired: "tool_unavailable",
  host_unavailable: "service_down",
  execution_task_stalled: "service_down",
  // Admission reasons of a refused start/regenerate (turn_rejection.py)
  turn_in_progress: "in_progress",
  updating: "busy",
  conversation_unavailable: "setup_changed",
  workspace_folder_missing: "folder_missing",
  workspace_folder_read_only: "folder_read_only",
  not_sent: "unsent",
  not_regenerated: "incomplete",
  connection_interrupted: "connection",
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
  "service_down",
  "incomplete",
]);

/** Kinds retried silently only when the server explicitly said `retryable: true`. */
const EXPLICIT_RETRY_KINDS = new Set<LearnerFailureKind>(["tool_unavailable"]);

/**
 * Kinds whose explanation stands alone: resending the same thing unchanged is
 * not the main way forward, so their line carries no "tap to try again" hint.
 */
const SELF_EXPLAINED_KINDS = new Set<LearnerFailureKind>([
  "in_progress",
  "source_changed",
  "setup_needed",
  "model_missing",
  "address_wrong",
  "blocked",
  "model_needed",
  "too_long",
  "window_small",
  "image_unsupported",
  "disk_full",
  "folder_missing",
  "folder_read_only",
  "repeating",
  "too_much",
  "no_answer",
  "unreachable",
  "unverified",
  "limit_reached",
  "declined",
  "no_tools",
  "limited",
  "usage_limit",
  "input_required",
]);

/**
 * Kinds that say something specific about why a message was not accepted. A
 * submission that fails with one of these keeps the kind instead of reading
 * as a plain "not sent yet".
 */
const SPECIFIC_SUBMISSION_KINDS = new Set<LearnerFailureKind>([
  "source_changed",
  "setup_changed",
  "setup_needed",
  "model_missing",
  "address_wrong",
  "blocked",
  "model_needed",
  "too_long",
  "window_small",
  "image_unsupported",
  "disk_full",
  "folder_missing",
  "folder_read_only",
  "unreachable",
  "unverified",
  "limit_reached",
  "declined",
  "no_tools",
  "rejected",
  "topic_changed",
  "tool_unavailable",
  "input_required",
  "usage_limit",
  "in_progress",
]);

/**
 * Codes that only say "it failed". A more specific code found in the
 * server's prose (an older server's `MASTERY_BINDING_CHANGED: ...`) explains
 * more and wins over them.
 */
const GENERIC_CODES = new Set(["internal_error", "rejected", "execution_failed", "provider_error"]);

const QUOTA_WORDS = /quota|usage limit|balance|billing|额度|用量|余额|上限/i;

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
  // integration/model_failures.py: the Host passes on the sentence, not the code.
  if (lower.includes("model account needs authorization")) return ["model_authentication_required", "setup_needed"];
  if (lower.includes("reports a usage limit for this account")) return ["quota", "usage_limit"];
  if (lower.includes("model service is busy") || lower.includes("model service is overloaded")) return ["model_overloaded", "busy"];
  if (lower.includes("certificate could not be verified")) return ["model_tls_failed", "unverified"];
  if (lower.includes("model service could not be reached")) return ["model_unreachable", "unreachable"];
  if (lower.includes("safety check declined")) return ["model_declined", "declined"];
  if (lower.includes("model_access_blocked")) return ["model_access_blocked", "blocked"];
  if (lower.includes("model_address_wrong")) return ["model_address_wrong", "address_wrong"];
  if (lower.includes("model_tools_unsupported") || lower.includes("model does not support tools")) return ["model_tools_unsupported", "no_tools"];
  if (lower.includes("model_window_too_small")) return ["model_window_too_small", "window_small"];
  if (lower.includes("exceeds the context window")) return ["model_context_exceeded", "too_long"];
  if (lower.includes("could not accept this request as sent")) return ["model_request_rejected", "rejected"];
  if (lower.includes("model selection changed or expired")) return ["model_configuration_changed", "setup_changed"];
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

/**
 * `model_rate_or_quota_limit` covers both a passing rate limit (busy, retried)
 * and an exhausted quota (needs the account). The backend marks the quota case
 * `retryable: false` (model_failures.py) or names it in its calm message
 * (turn_recovery.py).
 */
function refineKind(
  code: string,
  kind: LearnerFailureKind,
  retryable: unknown,
  text: string,
): LearnerFailureKind {
  if (code === "model_rate_or_quota_limit" &&
      (retryable === false || QUOTA_WORDS.test(text))) {
    return "usage_limit";
  }
  return kind;
}

/** Decide the kind of a failed turn from whatever the backend supplied. */
export function classifyTurnFailure(input: TurnFailureInput = {}): TurnFailure {
  const text = typeof input.content === "string" ? input.content : "";
  // An explicit cause_code wins; text sniffing is only for older servers.
  const byCode = lookup(input.code);
  const generic = byCode !== null && GENERIC_CODES.has(byCode[0]);
  const found =
    lookup(input.cause) ??
    (generic ? null : byCode) ??
    lookup(input.rejection) ??
    lookup(input.reason) ??
    codeInText(text) ??
    (generic ? byCode : null) ??
    kindFromProse(text);
  const [code, rawKind] = found ?? ["unknown", "incomplete" as LearnerFailureKind];
  const kind = refineKind(code, rawKind, input.retryable, text);
  // The server's explicit `retryable: false` always wins over our table, so a
  // retry can never repeat a turn the backend said must not be repeated.
  // The same holds for `auto_retry: false` and `side_effects: true`: the
  // learner keeps the calm line and a manual Retry, never a silent repeat.
  const serverForbids = input.autoRetry === false || input.sideEffects === true;
  const autoRetry = !serverForbids && (
    (AUTO_RETRY_KINDS.has(kind) && input.retryable !== false) ||
    (EXPLICIT_RETRY_KINDS.has(kind) && input.retryable === true));
  return { kind, autoRetry, code };
}

/** The classifier input carried by a terminal error / protocol_error event. */
export function failureInputFromEvent(
  event: { content?: unknown; metadata?: unknown } | null | undefined,
): TurnFailureInput {
  const metadata = (event?.metadata && typeof event.metadata === "object"
    ? event.metadata
    : {}) as Record<string, unknown>;
  return {
    cause: metadata.cause_code,
    code: metadata.error_code,
    rejection: metadata.rejection_reason,
    reason: metadata.reason,
    content: event?.content,
    retryable: metadata.retryable,
    ...(metadata.auto_retry !== undefined ? { autoRetry: metadata.auto_retry } : {}),
    ...(metadata.side_effects !== undefined ? { sideEffects: metadata.side_effects } : {}),
  };
}

/** Does this kind say something more specific than "not sent yet"? */
export function isSpecificSubmissionKind(kind: LearnerFailureKind): boolean {
  return SPECIFIC_SUBMISSION_KINDS.has(kind);
}

/** Does this kind's line stand alone, without a "try again" hint? */
export function isSelfExplainedKind(kind: LearnerFailureKind): boolean {
  return SELF_EXPLAINED_KINDS.has(kind);
}

/**
 * The kind to describe for a message that never became a turn. Connection
 * trouble and plain admission rejections read as "not sent yet"; a changed
 * source or setup keeps its own explanation, since resending alone won't help.
 */
export function submissionFailureKind(code: unknown): LearnerFailureKind {
  const { kind } = classifyTurnFailure({ code });
  return SPECIFIC_SUBMISSION_KINDS.has(kind) ? kind : "unsent";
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
  unreachable: {
    zh: "试了几次都连不上模型服务。请检查网络，再看看代理、VPN 或本机的模型程序有没有在运行；已经不用代理的话，在系统设置里关掉它。然后继续就好，你的问题已经保留。",
    en: "The model service couldn't be reached, also after several attempts. Check the network, and that your proxy or VPN, or a model on your own computer, is running. If you no longer use a proxy, switch it off in the system settings. Then continue; your question is kept.",
  },
  disk_full: {
    zh: "这台电脑的硬盘满了，新的内容存不下来；以前的对话都还在。请先腾出一些空间，再重新提问。",
    en: "The disk of this computer is full, so nothing new can be saved. Your earlier chats are safe. Make some room on it, then ask again.",
  },
  repeating: {
    zh: "模型一直在重复同一个步骤，没有进展，所以停下了这次回答。换个说法再问，或者换一个模型；你的问题已经保留。",
    en: "The model kept repeating the same step without getting further, so this answer was stopped. Word the question differently, or choose another model; your question is kept.",
  },
  too_much: {
    zh: "这次回答超出了模型能写的长度，思考的内容也算在里面。如果已经写出一部分，发送「继续」就能接着写；也可以把问题拆小一点，或者调低思考强度再试。",
    en: "This answer is longer than the model can write, and its thinking counts too. If part of it is there already, send “continue” to get the rest. Or ask about a smaller part, or lower the thinking strength.",
  },
  no_answer: {
    zh: "模型连续几次都只返回了空白内容。稍后再试，或者换一个模型；你的问题已经保留。",
    en: "The model sent back an empty answer several times. Try again a little later, or choose another model; your question is kept.",
  },
  busy: {
    zh: "模型服务这会儿有点忙，这次回复没完成。",
    en: "The model service was busy for a moment, so this reply didn't finish.",
  },
  limited: {
    zh: "模型服务限制了提问的次数，这个账号要再等好几分钟才能继续用。过一会儿再试，或者换一个模型；你的问题已经保留。",
    en: "The model service limits the number of questions, and this account has to wait for several minutes. Try again after a while, or choose another model; your question is kept.",
  },
  service_down: {
    zh: "负责执行任务的本机服务刚才没有响应，这次回复没完成。",
    en: "The task service on this computer wasn't responding, so this reply didn't finish.",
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
  topic_changed: {
    zh: "学习目标刚刚换了，再问一次就会按新的目标回答。",
    en: "The learning goal just changed; asking again will use the new one.",
  },
  tool_unavailable: {
    zh: "这次要用的学习工具没能及时准备好，回复没完成。",
    en: "A learning tool this reply needed wasn't ready in time, so it didn't finish.",
  },
  in_progress: {
    zh: "上一条回答还在生成中，等它写完或点「停止」后再发就好，内容已经保留。",
    en: "The previous answer is still being written. Wait for it or press Stop, then send again; your text is kept.",
  },
  input_required: {
    zh: "这条消息里还没有能回答的内容，写下问题或附上能打开的资料再发就好。",
    en: "There's nothing in this message to answer yet. Add a question or a readable file and send it again.",
  },
  usage_limit: {
    zh: "这个模型账号的余额用完了，或者到了用量上限，你的问题已经保留。到服务商的网站充值或等额度恢复后再发，也可以先换一个模型。",
    en: "This model account has run out of balance or reached its usage limit; your question is kept. Top up with the provider or wait for the limit to reset, or pick another model for now.",
  },
  setup_needed: {
    zh: "模型账号或 API 密钥没有通过验证，在「设置」里重新连接账号或检查密钥后再继续就好，你的问题已经保留。",
    en: "The model account or API key wasn't accepted. Reconnect it or check the key in Settings, then continue; your question is kept.",
  },
  model_missing: {
    zh: "服务商那边找不到所选的模型。在「设置」里检查模型名称和接口地址，或者换一个模型后再继续，你的问题已经保留。",
    en: "The provider doesn't offer the selected model. Check its name and address in Settings, or pick another model; your question is kept.",
  },
  address_wrong: {
    zh: "这个连接的接口地址上没有模型服务，它打开的可能是服务商的网页。在「设置」里填服务商文档写的 base URL（通常以 /v1 结尾）后再继续就好，你的问题已经保留。",
    en: "There is no model service at the address of this connection; it may lead to the provider's website. Enter the base URL from the provider's documentation in Settings, which usually ends in /v1, then continue; your question is kept.",
  },
  blocked: {
    zh: "模型服务不接受从当前网络位置发来的请求，或者它的网站防护拦下了这一次，和 API 密钥无关。看看代理或 VPN 是不是连到了服务商不提供服务的地区，或者换一个服务商的模型，再继续就好，你的问题已经保留。",
    en: "The model service takes no requests from this network location, or the protection of its website stopped this one; the API key is not the reason. Check whether your proxy or VPN leads to a place the service does not serve, or pick a model of another provider, then continue; your question is kept.",
  },
  model_needed: {
    zh: "这个对话还没有可用的模型。先选择一个模型，或者在「设置」里连接一个，再重新发送就好，你的消息已经保留。",
    en: "No model is ready for this conversation. Choose a model or connect one in Settings, then send again; your message is kept.",
  },
  too_long: {
    zh: "这次的内容超过了当前模型一次能读的长度。分成几段发送、作为文件附上，或者换一个上下文更长的模型就好，你的问题已经保留。",
    en: "This is more text than the current model can read at once. Send it in parts, attach it as a file, or pick a model with a larger context; your question is kept.",
  },
  window_small: {
    zh: "当前模型的上下文长度太小，DeepSteam 用不了。如果模型在这台电脑上运行（Ollama、LM Studio），在那个程序的设置里把上下文长度（Context length）调到 32K 或更大，再点“重新发送”；否则换一个上下文更长的模型。你的问题已经保留。",
    en: "The context length of the current model is too small for DeepSteam. If the model runs on this computer (Ollama, LM Studio), raise its context length to 32K or more in the settings of that program, then send again; otherwise pick a model with a larger context. Your question is kept.",
  },
  no_tools: {
    zh: "当前模型不能调用工具，而对话要靠工具来打开资料、记录学习。换一个支持工具调用的模型再问就好，你的问题已经保留。",
    en: "The current model can't call tools, which a conversation needs to open materials and keep your records. Pick a model that supports tool calling; your question is kept.",
  },
  image_unsupported: {
    zh: "当前模型只能读文字，看不了图片。换一个支持图片的模型，或者去掉图片再问就好，你的问题已经保留。",
    en: "The current model reads text only and can't see images. Pick a model that supports images, or ask without the image; your question is kept.",
  },
  unverified: {
    zh: "和模型服务的安全连接没有通过验证。检查一下电脑的日期和时间，以及代理或安全软件，再继续就好，你的问题已经保留。",
    en: "The secure connection to the model couldn't be verified. Check this computer's date and time and its proxy or security software, then continue; your question is kept.",
  },
  limit_reached: {
    zh: "这个月的模型花费已经到了你设定的上限。在「设置」的用量统计里调高上限，或者换一个没有标价的模型，再继续就好，你的问题已经保留。",
    en: "This month's model cost has reached the limit you set. Raise it under Usage statistics in Settings, or pick a model without a list price, then continue; your question is kept.",
  },
  declined: {
    zh: "模型的安全检查拦下了这次回答，用同样的说法再问，多半还会被拦下。换个说法再问，或者换一个模型后重试就好，你的问题已经保留。",
    en: "The model's safety check stopped this answer, and the same words will probably be stopped again. Word the question differently, or pick another model and try again; your question is kept.",
  },
  folder_missing: {
    zh: "找不到这个工作区的文件夹，消息还没发出去，内容已经保留。接上它所在的磁盘，或把文件夹放回原处，再点“重新发送”。如果文件夹改了名或换了位置，用“添加工作区”打开它，里面的对话会一起回来。",
    en: "The folder of this workspace was not found. Your message hasn't been sent; its text is kept. Connect its drive or put the folder back, then try again. If the folder has a new place, choose “Add workspace” and open it there; its conversations come along.",
  },
  folder_read_only: {
    zh: "这个工作区的文件夹里无法保存内容，消息还没发出去，内容已经保留。看看磁盘是不是写保护了，安全软件有没有拦住 DeepSteam，再点“重新发送”。",
    en: "Nothing can be saved in the folder of this workspace. Your message hasn't been sent; its text is kept. Check that the drive is not write-protected and that no security software blocks DeepSteam, then try again.",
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
const CONTINUE_LABEL: Pair = { zh: "继续", en: "Continue" };
/**
 * The message the Continue action sends. The backend resumes the same saved
 * task for exactly these phrases (integration/harness_execution.py
 * `_RESUME_PHRASES`), so tool results and files already made are kept.
 */
const CONTINUE_COMMAND: Pair = { zh: "继续", en: "Continue" };

export function continueCommand(language: unknown): string {
  return CONTINUE_COMMAND[learnerLanguage(language)];
}
const SEND_AGAIN: Pair = { zh: "重新发送", en: "Send again" };
const DISCARD: Pair = { zh: "不发了", en: "Discard" };

/** Label of the action that removes a message that was never sent. */
export function discardUnsentLabel(language: unknown): string {
  return DISCARD[learnerLanguage(language)];
}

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
  /**
   * A Continue button is rendered: the turn's saved task can be resumed
   * where it stopped instead of starting over.
   */
  canContinue?: boolean;
  /**
   * What the retry button does. A message that never became a turn is sent
   * again; a failed reply is regenerated. Defaults from the kind.
   */
  action?: "regenerate" | "resend";
}

export interface LearnerFailureCopy {
  /** The single calm line, including the hint when a retry action exists. */
  text: string;
  /** Label for the retry action. */
  actionLabel: string;
  /** Label for the Continue action. */
  continueLabel: string;
}

/** The one line shown to the learner, and the label of its retry action. */
export function learnerFailureCopy(input: LearnerFailureCopyInput): LearnerFailureCopy {
  const lang = learnerLanguage(input.language);
  // An unknown kind (e.g. a newer persisted value) still gets calm text.
  const kind: LearnerFailureKind = LEAD[input.kind] ? input.kind : "incomplete";
  const unsent = kind === "unsent";
  const resend = input.action ? input.action === "resend" : unsent;
  const actionLabel = (resend ? SEND_AGAIN : REGENERATE)[lang];
  const continueLabel = CONTINUE_LABEL[lang];
  let lead: string;
  if (input.autoRetried && unsent) lead = UNSENT_RETRIED[lang];
  else if (input.autoRetried && !SELF_EXPLAINED_KINDS.has(kind) &&
      kind !== "topic_changed") lead = RETRIED[lang];
  else if (input.partial && AUTO_RETRY_KINDS.has(kind)) lead = PARTIAL[lang];
  else if (input.empty) lead = EMPTY[lang];
  else lead = LEAD[kind][lang];
  if (SELF_EXPLAINED_KINDS.has(kind)) {
    return { text: lead, actionLabel, continueLabel };
  }
  if (input.canContinue) {
    const hint = lang === "zh"
      ? `点「${continueLabel}」从停下的地方接着做${input.canRetry ? `，或点「${actionLabel}」从头再来` : ""}。`
      : `Tap ${continueLabel} to pick up where it stopped${input.canRetry ? `, or ${actionLabel} to start over` : ""}.`;
    return { text: lang === "zh" ? `${lead}${hint}` : `${lead} ${hint}`, actionLabel, continueLabel };
  }
  if (!input.canRetry) {
    const next = CONTINUE[lang];
    return { text: lang === "zh" ? `${lead}${next}` : `${lead} ${next}`, actionLabel, continueLabel };
  }
  const hint = lang === "zh"
    ? `点「${actionLabel}」再试一次。`
    : `Tap ${actionLabel} to try again.`;
  return { text: lang === "zh" ? `${lead}${hint}` : `${lead} ${hint}`, actionLabel, continueLabel };
}

export function learnerStoppedText(language: unknown): string {
  return STOPPED[learnerLanguage(language)];
}

const KEPT: Record<"failed" | "stopped" | "version", Pair> = {
  failed: {
    zh: "重新生成没有完成，原来的回答还在。",
    en: "The new answer didn't finish, so your earlier one is still here.",
  },
  stopped: {
    zh: "已停止重新生成，原来的回答还在。",
    en: "Regenerating was stopped; your earlier answer is still here.",
  },
  version: {
    zh: "没写完的那一版也留着，可以用箭头切换查看。",
    en: "The unfinished version is kept too; use the arrows to see it.",
  },
};

/** The line under an answer that a regeneration was to replace and did not. */
export function learnerKeptAnswerText(input: {
  kind: LearnerFailureKind;
  language: unknown;
  stopped: boolean;
  /** What the unfinished attempt wrote is there as another version. */
  hasUnfinishedVersion: boolean;
}): string {
  const lang = learnerLanguage(input.language);
  const parts = [KEPT[input.stopped ? "stopped" : "failed"][lang]];
  if (!input.stopped && SELF_EXPLAINED_KINDS.has(input.kind)) parts.push(LEAD[input.kind][lang]);
  if (input.hasUnfinishedVersion) parts.push(KEPT.version[lang]);
  return parts.join(lang === "zh" ? "" : " ");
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
  | "summary_action"
  | "draft_other_workspace";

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
  draft_other_workspace: {
    zh: "这条消息是在另一个工作区写的，切回那个工作区就能重新发送；内容已保留。",
    en: "This message was written in another workspace. Switch back to it to send it again; the text is kept.",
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

/**
 * Something the learner did outside a chat turn did not finish: loading a
 * library, saving an edit, uploading a file, opening a book. These calm lines
 * replace `error.message` everywhere a learner can see the result; the raw
 * error stays in the console for diagnostics.
 */
export type LearnerActionKind =
  | "load"
  | "save"
  | "delete"
  | "upload"
  | "open"
  | "import"
  | "create"
  | "generate"
  | "connect"
  | "render"
  | "action";

const ACTIONS: Record<LearnerActionKind, Pair> = {
  load: {
    zh: "这部分内容暂时没加载出来，稍后再试一次就好。",
    en: "This didn't load just now. Try again in a moment.",
  },
  save: {
    zh: "这次没保存上，你写的内容还在，可以再保存一次。",
    en: "This wasn't saved just now; your changes are still here. Try saving again.",
  },
  delete: {
    zh: "这次没删除成功，内容保持原样，可以再试一次。",
    en: "This wasn't removed just now; nothing changed. Try again.",
  },
  upload: {
    zh: "文件这次没传上去，可以再选一次。",
    en: "The file didn't upload this time. Try choosing it again.",
  },
  open: {
    zh: "这次没打开，可以再点一次。",
    en: "This didn't open just now. Try once more.",
  },
  import: {
    zh: "这次没导入成功，原有内容不受影响，可以再试一次。",
    en: "The import didn't finish; nothing you had was changed. Try again.",
  },
  create: {
    zh: "这次没创建成功，可以再试一次。",
    en: "This wasn't created just now. Try again.",
  },
  generate: {
    zh: "这次没生成完，已有内容都保留着，可以再试一次。",
    en: "This didn't finish generating; what you had is kept. Try again.",
  },
  connect: {
    zh: "这次没连上，稍后再试一次就好。",
    en: "Couldn't connect just now. Try again in a moment.",
  },
  render: {
    zh: "这张图暂时没能画出来，原始内容保留在下面。",
    en: "This diagram couldn't be drawn just now; its source is kept below.",
  },
  action: {
    zh: "这一步这次没完成，可以再试一次。",
    en: "This step didn't finish this time. Try once more.",
  },
};

const OFFLINE_ACTION: Pair = {
  zh: "网络刚才断开了一下，这一步没完成，连上后再试一次就好。",
  en: "The connection dropped for a moment, so this step didn't finish. Try again once you're back online.",
};

const NETWORK_WORDS =
  /failed to fetch|networkerror|network error|load failed|econn|etimedout|timed? ?out|socket hang up|offline/i;

function errorText(error: unknown): string {
  if (typeof error === "string") return error;
  if (error && typeof error === "object") {
    const message = (error as { message?: unknown }).message;
    if (typeof message === "string") return message;
  }
  return "";
}

/** The calm line for a failed learner action. Never raw error text. */
export function learnerActionNotice(kind: LearnerActionKind, language: unknown): string {
  return (ACTIONS[kind] ?? ACTIONS.action)[learnerLanguage(language)];
}

/**
 * The text for a caught error of a learner action. A `LearnerFacingError`
 * keeps its (already calm, translated) message; a dropped connection gets the
 * connection line; anything else gets the action's calm line.
 */
export function learnerActionErrorText(
  error: unknown,
  kind: LearnerActionKind,
  language: unknown,
): string {
  if (isLearnerFacing(error) && error.message.trim()) return error.message;
  const offline = typeof navigator !== "undefined" && navigator.onLine === false;
  if (offline || NETWORK_WORDS.test(errorText(error))) {
    return OFFLINE_ACTION[learnerLanguage(language)];
  }
  return learnerActionNotice(kind, language);
}

/** Text that must never reach a learner as-is. */
const RAW_ALWAYS =
  /Traceback|\b[A-Za-z]*(?:Error|Exception)\b\s*[:(]|\bHTTP\s?\/?\s?\d{3}\b|status(?: code)?\s*[:=]?\s*[45]\d{2}\b|\b[45]\d{2}\s+(?:Internal|Bad|Not Found|Unauthorized|Forbidden|Service|Gateway|Too Many)|Failed to fetch|NetworkError|\bE(?:CONN[A-Z]+|TIMEDOUT|PIPE)\b|\[object Object\]|\bundefined\b|\bNaN\b|\{\s*"|\{\{|\}\}|\bat [\w.$<>]+ \(|\.(?:py|tsx?|mjs|cjs)\b:\d+|\b(?:[Ff]ailed|[Ee]rror|[Cc]ould not [a-z ]{2,40}|[Cc]ouldn't [a-z ]{2,40}):\s*\S/;
/** Codes and keys: raw in an error line, though a file name may look alike in a notice. */
const RAW_CODES =
  /\bnot found\b|\b[A-Z][A-Z0-9]+_[A-Z0-9_]+\b|\b[a-z]+(?:_[a-z0-9]+){1,}\b|\b[a-z][a-zA-Z]+\.[a-z][a-zA-Z]+\.[a-z][a-zA-Z]+\b|\bnull\b/;
const CJK = /[\u3040-\u30ff\u3400-\u9fff]/;
const LATIN_WORDS = /[A-Za-z]{2,}(?:\W+[A-Za-z]{2,}){3,}/;

/** Does this text look like something written for a log rather than a learner? */
export function looksRawForLearner(
  text: string,
  language: unknown,
  strict = true,
): boolean {
  if (!text.trim()) return true;
  if (RAW_ALWAYS.test(text)) return true;
  if (!strict) return false;
  if (RAW_CODES.test(text)) return true;
  // An English sentence in a Chinese interface is a relayed server message.
  return learnerLanguage(language) === "zh" && !CJK.test(text) && LATIN_WORDS.test(text);
}

export type LearnerToastTone = "info" | "success" | "error";

/**
 * The last guard before a toast is drawn (ToastViewport). An "error" toast is
 * shown in the calm style; any toast whose text looks raw is replaced by the
 * calm generic line. Success toasts are left as written.
 */
export function calmToast(
  message: string,
  tone: LearnerToastTone,
  language: unknown,
): { message: string; tone: LearnerToastTone } {
  if (tone === "success") return { message, tone };
  const raw = looksRawForLearner(message, language, tone === "error");
  return {
    message: raw ? learnerActionErrorText(message, "action", language) : message,
    tone: "info",
  };
}
