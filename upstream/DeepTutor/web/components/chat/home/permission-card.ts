/**
 * Rules for the terminal / desktop permission card shown in ordinary chat.
 *
 * Formerly a text patch on the r11.6 bundle (scripts/patch_chat_consent.py).
 * The review shown above a terminal command comes only from the server's
 * ask_user result (`permission_review`), never from Markdown, text deltas or
 * the preceding tool call. A malformed or partial answer list can never turn
 * an option into an approval: only the Host's own denial labels stay usable.
 *
 * Dependency-free so `node --test` can load it.
 */

/** Read by scripts/patch_chat_consent.py to recognise a source build. */
export const PERMISSION_CARD_SOURCE_MARKER = "DeepSteam chat consent in source v1";

export interface PermissionOptionLike {
  label?: unknown;
}

export interface PermissionQuestionLike {
  id: string;
  prompt?: string;
  multi_select?: boolean;
  multiSelect?: boolean;
  allow_free_text?: boolean;
  allowFreeText?: boolean;
  options?: PermissionOptionLike[];
  /** Server-only marker (ADR 0017): set by ask_user only on the Host's own
   *  approval card, never on a question the model wrote. */
  host_permission?: unknown;
}

export interface PermissionReview {
  question_id?: unknown;
  detail?: unknown;
}

const PERMISSION_ID = /^(?:terminal|desktop)_permission(?:_|$)/;
const CARD_ID = /^(?:terminal|desktop)_permission_[0-9a-f]{32}$/;
const REVIEW_LIMIT = 8000;

const TERMINAL_LABELS: readonly (readonly string[])[] = [
  ["Deny", "Allow once"],
  ["不允许", "仅允许这次"],
];
const DESKTOP_LABELS: readonly (readonly string[])[] = [
  ["Keep desktop off", "Allow this task"],
  ["不允许", "允许本次任务"],
  ["Keep desktop off", "Allow this task", "Background window actions only"],
  ["不允许", "允许本次任务", "仅允许后台窗口操作"],
];

export function isPermissionQuestion(question: { id?: unknown } | null | undefined): boolean {
  return typeof question?.id === "string" && PERMISSION_ID.test(question.id);
}

export function isTerminalPermission(question: { id: string }): boolean {
  return question.id.startsWith("terminal_");
}

/**
 * The general card parser trims labels and drops malformed entries. Check the
 * server's raw question list and what will actually be rendered. The raw
 * question must carry the server's host_permission marker: the model chooses
 * ask_user ids and labels, so those alone cannot prove a Host card.
 */
export function permissionOptionsValid(
  raw: unknown,
  parsed: readonly PermissionQuestionLike[],
): boolean {
  if (!Array.isArray(raw) || raw.length !== 1 || parsed.length !== 1) return false;
  const original = raw[0] as PermissionQuestionLike | null;
  const question = parsed[0];
  if (!original || typeof original !== "object" || original.id !== question.id ||
      original.host_permission !== true ||
      original.multi_select || original.multiSelect || original.allow_free_text !== false ||
      original.allowFreeText || !Array.isArray(original.options)) {
    return false;
  }
  const sets = isTerminalPermission(question) ? TERMINAL_LABELS : DESKTOP_LABELS;
  const rendered = question.options ?? [];
  return sets.some((labels) =>
    labels.length === original.options!.length && labels.length === rendered.length &&
    labels.every((label, index) =>
      original.options![index]?.label === label && rendered[index]?.label === label));
}

/**
 * The command a terminal card approves, from the server's fenced review. It
 * must be bound to this question, fenced exactly once and contain a body.
 */
export function terminalReview(
  question: { id: string },
  review: PermissionReview | null | undefined,
): string | null {
  if (!review || review.question_id !== question.id) return null;
  const text = review.detail;
  if (typeof text !== "string" || text.length > REVIEW_LIMIT) return null;
  const newline = text.indexOf("\n");
  if (newline < 0) return null;
  const fence = text.slice(0, newline);
  if (!/^`{3,}$/.test(fence) || !text.endsWith("\n" + fence)) return null;
  const body = text.slice(fence.length + 1, -fence.length - 1);
  if (body.includes(fence) || !/\n\n\s*\S/.test(body)) return null;
  return body;
}

export function isDenyLabel(label: unknown, terminal: boolean): boolean {
  return label === "不允许" || label === (terminal ? "Deny" : "Keep desktop off");
}

export interface PermissionCardInput {
  questions: readonly PermissionQuestionLike[];
  optionsValid: boolean;
  review: PermissionReview | null | undefined;
  waitingVersion?: number | null;
  waitingTurn?: string | null;
}

export interface PermissionCardState {
  question: PermissionQuestionLike;
  terminal: boolean;
  /** The command a terminal card shows, when its review is verified. */
  command: string | null;
  /** Approval is offered only for a verified, versioned, single question. */
  canAllow: boolean;
  /** Visible options: two on a terminal card, up to three on a desktop card. */
  visibleOptions: number;
  /** Whether option `index` may be chosen. A denial always may. */
  allowed: (index: number) => boolean;
}

export function permissionCardState(input: PermissionCardInput): PermissionCardState | null {
  const question = input.questions.find(isPermissionQuestion);
  if (!question) return null;
  const terminal = isTerminalPermission(question);
  const command = terminal ? terminalReview(question, input.review) : null;
  const valid = input.questions.length === 1 && !question.multi_select &&
    !question.allow_free_text && input.optionsValid === true &&
    CARD_ID.test(question.id) &&
    Number.isSafeInteger(input.waitingVersion) && (input.waitingVersion as number) > 0 &&
    typeof input.waitingTurn === "string" && Boolean(input.waitingTurn);
  const canAllow = valid && (!terminal || Boolean(command));
  const options = question.options ?? [];
  return {
    question,
    terminal,
    command,
    canAllow,
    visibleOptions: Math.min(options.length, terminal ? 2 : 3),
    allowed: (index) =>
      isDenyLabel(options[index]?.label, terminal) ||
      (canAllow && (index === 1 || (!terminal && index === 2))),
  };
}
