/**
 * Chat-control rules that used to ship only as text patches applied to the
 * minified r11.6 bundle (scripts/patch_chat_controls.py, layers v1..v9).
 *
 * They now live here, in source, so a clean build contains them. The
 * patcher still serves old installed bundles and recognises a build made
 * from this source by CHAT_CONTROLS_SOURCE_MARKER (the string survives
 * minification because the adapter stamps it on the provider's runtime).
 *
 * Dependency-free so `node --test` can load it (tests/chat-controls-source.test.mjs).
 */

/** Read by scripts/patch_chat_controls.py to recognise a source build. */
export const CHAT_CONTROLS_SOURCE_MARKER = "DeepSteam chat controls in source v1";

/* ------------------------------------------------------------------ v2 --- */

/**
 * A single React batch can create a chat, change its settings and send. The
 * adapter mirrors these selection and configuration actions into its state
 * ref immediately, so the send reads the new draft and its settings. Message
 * actions are never mirrored: replaying them would allocate different
 * temporary ids in the ref and in React's reducer.
 */
export const MIRRORED_CONTROL_ACTIONS: ReadonlySet<string> = new Set([
  "NEW_SESSION",
  "SELECT_SESSION",
  "CONFIGURE_SESSION",
  "SET_TOOLS",
  "SET_CAPABILITY",
  "SET_KB",
  "SET_LLM_SELECTION",
  "SET_PERSONA_SELECTION",
  "SET_RESOURCE_SELECTION",
  "SET_UNSENT_CONTROLS",
  "SET_MASTERY_PATH_ID",
  "SET_MASTERY_SESSION_MODE",
  "SET_COURSE_ID",
  "SET_LANGUAGE",
  "SET_REPLY_LANGUAGE_OVERRIDE",
  "SET_SELECTED_BRANCH",
]);

export function isMirroredControlAction(type: string): boolean {
  return MIRRORED_CONTROL_ACTIONS.has(type);
}

/** Session field -> LOAD_SESSION/REVALIDATE_SESSION action field. */
export const LOADED_CONTROL_FIELDS: Readonly<Record<string, string>> = {
  enabledTools: "tools",
  activeCapability: "capability",
  knowledgeBases: "knowledgeBases",
  workspaceMode: "workspaceMode",
  courseId: "courseId",
  personaSelection: "personaSelection",
  resourceSelection: "resourceSelection",
  masteryPathId: "masteryPathId",
  masterySessionMode: "masterySessionMode",
  selectedBranches: "selectedBranches",
  language: "language",
  replyLanguageOverride: "replyLanguageOverride",
};

/**
 * A transcript read can finish after the learner changed a control. Keep
 * every control that changed during the read (compared by identity: the
 * reducer replaces a field whenever it changes it); unchanged controls and
 * the transcript still take the server's values.
 */
export function mergeChangedControls<A extends object>(
  loaded: A,
  before: object | null | undefined,
  current: object | null | undefined,
): A {
  if (!before || !current) return loaded;
  const was = before as Record<string, unknown>;
  const now = current as Record<string, unknown>;
  let merged: A | null = null;
  for (const [sessionField, actionField] of Object.entries(LOADED_CONTROL_FIELDS)) {
    if (now[sessionField] === was[sessionField]) continue;
    merged ??= { ...loaded };
    (merged as Record<string, unknown>)[actionField] = now[sessionField];
  }
  return merged ?? loaded;
}

/** Choices of the message box that reach the server only with a message. */
const MESSAGE_CONTROLS = [
  "activeCapability",
  "knowledgeBases",
  "personaSelection",
  "resourceSelection",
] as const;
type MessageControl = (typeof MESSAGE_CONTROLS)[number];
export type MessageControls = Readonly<Record<MessageControl, unknown>>;
export type UnsentControl = { name: MessageControl; value: unknown };
type ControlledSession = MessageControls & {
  workspaceMode: unknown;
  serverControls?: MessageControls;
};

/** What the server knows of them, from a message or from its own answer. */
export function messageControls(from: MessageControls): MessageControls {
  return Object.fromEntries(
    MESSAGE_CONTROLS.map((name) => [name, from[name]]),
  ) as MessageControls;
}

/**
 * What a learner chose for the next message of a conversation: every control
 * that differs from what the server has. A study or reading workspace sets
 * its own controls, so nothing there is a choice.
 */
export function unsentControls(session: ControlledSession): UnsentControl[] {
  const known = session.serverControls;
  if (!known || session.workspaceMode) return [];
  return MESSAGE_CONTROLS.filter(
    (name) => JSON.stringify(known[name]) !== JSON.stringify(session[name]),
  ).map((name) => ({ name, value: session[name] }));
}

/**
 * The controls a transcript read may replace. An unsent choice is newer than
 * the server's last message, also when it was made before the read, so it
 * counts as changed.
 */
export function controlsKnownToServer<S extends ControlledSession>(
  session: S | undefined,
): S | undefined {
  if (!session) return session;
  const changed = unsentControls(session);
  return changed.length
    ? {
        ...session,
        ...Object.fromEntries(changed.map(({ name }) => [name, session.serverControls?.[name]])),
      }
    : session;
}

/* ------------------------------------------------------------------ v1 --- */

/**
 * The run status of a conversation the server lists with a live turn. The
 * coordinator only lists turns it still owns, so an old timestamp does not
 * make it stale; a parked question keeps "waiting_input". Returns null when
 * no turn is listed and the caller's staleness rule applies.
 */
export function listedTurnStatus(input: {
  hasActiveTurn: boolean;
  activeTurnStatus?: unknown;
  sessionStatus?: unknown;
}): "running" | "waiting_input" | null {
  if (!input.hasActiveTurn) return null;
  const status = String(input.activeTurnStatus || input.sessionStatus || "");
  return status === "waiting_input" ? "waiting_input" : "running";
}

/* -------------------------------------------------------------- v5 / v9 --- */

export const PERMISSION_QUESTION = /^(?:terminal|desktop)_permission(?:_|$)/;

export function isPermissionQuestionId(id: unknown): boolean {
  return typeof id === "string" && PERMISSION_QUESTION.test(id);
}

/** The visible question was already answered. */
export const WAITING_RESOLVED = -1;
/** The visible question is a terminal/desktop permission review. */
export const WAITING_PERMISSION = -2;

interface EventLike {
  type?: string;
  turn_id?: string;
  metadata?: Record<string, unknown> | null;
}

/**
 * The server's waiting-state version of the question on the visible tip of
 * the active turn: a positive integer, WAITING_RESOLVED once it was answered,
 * or null when no versioned question is open (older servers send none).
 * With `checkPermission`, a permission review reports WAITING_PERMISSION.
 */
export function waitingVersionOf(
  events: readonly EventLike[] | null | undefined,
  activeTurnId: string | null | undefined,
  checkPermission = false,
): number | null {
  if (!activeTurnId || !events) return null;
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const event = events[index];
    if (event?.turn_id !== activeTurnId) continue;
    const meta = event.metadata ?? {};
    if (meta.ask_user_resolved) return WAITING_RESOLVED;
    if (event.type !== "tool_result") continue;
    const tool = meta.tool_metadata as Record<string, unknown> | undefined;
    const ask = tool?.ask_user as { questions?: unknown } | undefined;
    const asks = Array.isArray(ask?.questions);
    if (checkPermission && asks &&
        (ask!.questions as unknown[]).some((q) => isPermissionQuestionId((q as { id?: unknown })?.id))) {
      return WAITING_PERMISSION;
    }
    const version = meta.waiting_version;
    if (Number.isSafeInteger(version) && (version as number) > 0) return version as number;
    // A newer question without a version (an older server) is still the
    // one waiting: never look past it to the previous question's answer.
    if (asks) return null;
  }
  return null;
}

export type ReplyGate =
  | { ok: true; waitingVersion: number | null }
  | { ok: false; reason: "stale_card" | "answered" | "permission_review" };

/**
 * May this reply be sent to the turn that is waiting now? A card carries the
 * version and turn it was rendered for; a later question in the same turn
 * can have the same ids and labels, so the version is what binds the answer.
 * Typed text without answers can never settle a permission review: only the
 * review card's own buttons can.
 */
export function gateUserReply(input: {
  activeTurnId: string | null;
  liveVersion: number | null;
  livePermission: boolean;
  cardVersion?: number | null;
  cardTurnId?: string | null;
  hasAnswers: boolean;
}): ReplyGate {
  if (input.cardTurnId && input.cardTurnId !== input.activeTurnId) {
    return { ok: false, reason: "stale_card" };
  }
  const version = input.cardVersion ?? input.liveVersion;
  if (version === WAITING_RESOLVED || input.liveVersion === WAITING_RESOLVED) {
    return { ok: false, reason: "answered" };
  }
  if (version !== input.liveVersion) return { ok: false, reason: "stale_card" };
  if (!input.hasAnswers && input.livePermission) {
    return { ok: false, reason: "permission_review" };
  }
  return { ok: true, waitingVersion: version };
}

/* ------------------------------------------------------------------ v4 --- */

interface BranchRow {
  id?: number;
  role?: string;
  parentMessageId?: number | null;
}

export interface RegenerateTarget<T> {
  question: T;
  /** The rendered answer being replaced, or null when the tip is a question. */
  answer: T | null;
  /** The message that the answer follows: the question, or a confirmed outline. */
  replyTo?: number;
  /** Persisted id of that answer, sent so the server replaces only it. */
  targetAssistantId?: number;
  /** Index of the answer in the flat list, to put it back on rejection. */
  restoreAt: number;
}

/**
 * Regenerate the answer the learner is looking at. The flat list holds every
 * sibling, so the rendered tip (not the last appended row) is the target.
 */
export function regenerateTarget<T extends BranchRow>(
  messages: readonly T[],
  visible: readonly T[],
): RegenerateTarget<T> | null {
  const tip = visible.at(-1);
  const answer = tip?.role === "assistant" ? tip : null;
  let question: T | undefined;
  for (let index = visible.length - 1; index >= 0; index -= 1) {
    if (visible[index].role === "user") {
      question = visible[index];
      break;
    }
  }
  const last = messages.at(-1);
  if (!question || (!answer && tip !== last)) return null;
  if (!answer) return { question, answer: null, replyTo: question.id, restoreAt: -1 };
  const persisted = Number.isSafeInteger(answer.id) && (answer.id as number) > 0;
  // An unsaved answer can only be addressed as the last row.
  if (!persisted && answer !== last) return null;
  return {
    question,
    answer,
    replyTo: answer.parentMessageId ?? question.id,
    ...(persisted ? { targetAssistantId: answer.id as number } : {}),
    restoreAt: messages.indexOf(answer),
  };
}

export interface DisplacedAnswer<T> {
  message: T;
  /** Where the answer stood in the flat list. */
  restoreAt?: number;
  /** The question's branch choice before the regeneration selected its reply. */
  priorChoice?: number;
  /** True when the question had no recorded choice before. */
  hadNoChoice?: boolean;
}

/**
 * Put a displaced answer back where it was after a rejected regeneration,
 * dropping the optimistic reply and the branch choice that pointed at it.
 */
export function restoreDisplacedAnswer<T extends BranchRow>(
  messages: readonly T[],
  selectedBranches: Record<string, number>,
  stash: DisplacedAnswer<T>,
): { messages: T[]; selectedBranches: Record<string, number> } {
  const rows = [...messages];
  const placeholder = rows.at(-1);
  let selection = selectedBranches;
  if (placeholder?.role === "assistant" && typeof placeholder.id === "number" && placeholder.id < 0) {
    rows.pop();
    const parent = stash.message.parentMessageId;
    const parentKey = parent == null ? "null" : String(parent);
    if (stash.restoreAt !== undefined && selection[parentKey] === placeholder.id) {
      selection = { ...selection };
      if (stash.priorChoice === undefined) delete selection[parentKey];
      else selection[parentKey] = stash.priorChoice;
    }
  }
  const at = stash.restoreAt;
  if (at === undefined || at < 0 || at > rows.length) rows.push(stash.message);
  else rows.splice(at, 0, stash.message);
  return { messages: rows, selectedBranches: selection };
}

/**
 * The reply placeholder for a regenerated answer becomes the question's
 * selected branch when the question already has a choice or other replies.
 */
export function selectReplyBranch(
  selectedBranches: Record<string, number>,
  messages: readonly BranchRow[],
  replyParent: number | null | undefined,
  replyId: number,
): Record<string, number> {
  if (replyParent == null) return selectedBranches;
  const key = String(replyParent);
  const hasChoice = selectedBranches[key] != null ||
    messages.some((row) => row.parentMessageId === replyParent);
  return hasChoice ? { ...selectedBranches, [key]: replyId } : selectedBranches;
}

/* -------------------------------------------------------------- v5 / v6 --- */

export interface RegenerateReceipt {
  turn: string;
  question: number;
  requestId: string;
}

/**
 * After a reconnect, a regeneration is resumed only when the SESSION event of
 * the discovered turn proves it is this window's request: same turn, same
 * question, and the random request id this window attached.
 */
export function regenerateReceiptMatches(
  event: EventLike & { type?: string },
  check: RegenerateReceipt | null | undefined,
): boolean {
  if (!check?.requestId) return false;
  const meta = event.metadata ?? {};
  return event.type === "session" &&
    event.turn_id === check.turn &&
    meta.regenerated_from_message_id === check.question &&
    Boolean(meta.regenerate) &&
    meta.regeneration_request_id === check.requestId;
}

/**
 * The transcript proves the interrupted regeneration finished: the old answer
 * is gone and a newer answer to the same question exists.
 */
export function regenerationReplaced(
  rows: ReadonlyArray<{ id?: unknown; role?: unknown; parent_message_id?: unknown }>,
  priorAnswerId: number | undefined,
  questionId: number,
): boolean {
  if (!priorAnswerId) return false;
  return !rows.some((row) => row.id === priorAnswerId) &&
    rows.some((row) => row.role === "assistant" && row.parent_message_id === questionId &&
      typeof row.id === "number" && row.id > priorAnswerId);
}

/**
 * Commands the server cannot deduplicate by a submission receipt. They are
 * sent once, never replayed by the reconnecting outbox; after a reconnect the
 * adapter asks the server which turn (if any) owns the request instead.
 */
export function needsSingleDelivery(command: {
  type?: string;
  client_submission_id?: unknown;
  persist_user_message?: unknown;
}): boolean {
  if (command.type === "regenerate") return true;
  if (command.type !== "start_turn" && command.type !== "message") return false;
  return !command.client_submission_id || command.persist_user_message === false;
}

/* --------------------------------------------------- unnamed starts --- */

/** What the adapter knows about the start a connection last sent. */
export interface UnnamedStartState {
  /** The start actually left this tab. */
  sent?: boolean;
  /** The turn the server named for it (its SESSION event). */
  turn: string | null;
  /** Stop was pressed before the server named the turn. */
  cancelOnStart?: boolean;
  /** The receipt of that start (client_submission_id), when it had one. */
  startId?: string | null;
}

/**
 * A new start must not share a connection with an earlier start the server
 * has not named yet: that start's SESSION would be adopted as the new turn
 * and its answer would stream under the new message. Such a connection is
 * retired (it still stops its own turn once named) and the new start opens a
 * fresh one. The only start that may stay is the silent retry of the same
 * submission: the server deduplicates it into the turn already running.
 */
export function supersedesUnnamedStart(
  previous: UnnamedStartState | null | undefined,
  nextStartId: string | null | undefined,
): boolean {
  if (!previous) return false;
  if (previous.cancelOnStart) return true;
  if (!previous.sent || previous.turn) return false;
  return !(nextStartId && previous.startId && nextStartId === previous.startId);
}

/**
 * What a retired start's connection does with an event: stop the turn the
 * server names for it (unless that turn already ended), close once the turn
 * is over, and never show anything.
 */
export function retiredStartAction(
  record: { turn: string | null; stopSent?: boolean },
  event: { type?: string; turn_id?: string | null },
): "cancel" | "close" | "ignore" {
  if (event.type === "done" && (!record.turn || !event.turn_id || event.turn_id === record.turn)) {
    return "close";
  }
  if (!event.turn_id || record.stopSent) return "ignore";
  if (record.turn && event.turn_id !== record.turn) return "ignore";
  return "cancel";
}

/**
 * Connection-state listeners that belong to one start (its reconnect check,
 * its access re-narrowing). They end when the server names that start's turn
 * or a new start begins, so a reused connection never runs them for a later
 * start.
 */
export interface StartWatchHolder {
  startWatches?: Set<() => void>;
}

export function addStartWatch(holder: StartWatchHolder, unsubscribe: () => void): () => void {
  const watches = (holder.startWatches ??= new Set());
  const remove = () => {
    if (!watches.delete(remove)) return;
    unsubscribe();
  };
  watches.add(remove);
  return remove;
}

export function clearStartWatches(holder: StartWatchHolder): void {
  const watches = holder.startWatches;
  if (!watches?.size) return;
  for (const remove of [...watches]) remove();
}
