import type { StreamEvent } from "@/features/chat/model/protocol";
import {
  collectRetractedCallIds,
  shouldAppendEventContent,
} from "@/lib/stream";

export const MAX_PREVIEW_EVENTS = 200;
/** Space for ordinary tool rows. Cards, results and terminal rows do not use it. */
export const MAX_PREVIEW_BYTES = 128 * 1024;
/**
 * Safety limit for cards, results and terminal rows together. Past it, a row is
 * reduced to its state, its card and its usage; a card is never cut.
 */
export const MAX_ESSENTIAL_BYTES = 1024 * 1024;
export const MAX_LEGACY_PAYLOAD_CHARS = 16 * 1024;
const MAX_SHORT_VALUE_CHARS = 200;
const TRUNCATION_NOTICE = "...[truncated]";

const utf8Encoder = new TextEncoder();

/**
 * Tool-metadata keys a settled message renders a card, a link or a file from.
 *
 * A row that carries one is the only record of it, so every key the message
 * reads has to be named here and in the server's `event_preview.py`, which
 * applies the same rules (ADR 0036). Change both together.
 */
const CARD_METADATA_KEYS = [
  "ask_user",
  "mastery_question",
  "mastery_grade",
  "mastery_graded_question",
  "mastery_explain",
  "setup_credential",
  "setup_applied",
  "partner_draft",
  "course_handoff",
  "mastery_handoff",
  "reading_evidence",
  "confirmed_outline",
  "workspace_items",
  "artifacts",
] as const;

const REDUCED_METADATA_KEYS = [
  "status",
  "turn_terminal",
  "error_code",
  "retryable",
  "auto_retry",
  "side_effects",
  "user_message_id",
  "assistant_message_id",
  "assistant_content_offset",
  "call_id",
  "tool_call_id",
  "waiting_version",
  "open_question",
  "ask_user_resolved",
  "ask_user_tool_call_id",
  "answers",
  ...CARD_METADATA_KEYS,
] as const;

type Fields = Record<string, unknown>;

function fields(value: unknown): Fields | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Fields)
    : null;
}

function metadata(event: StreamEvent): Fields {
  return fields(event.metadata) ?? {};
}

/** Whether the value holds a card. An empty list of files is not one. */
function present(value: unknown): boolean {
  return Array.isArray(value) ? value.length > 0 : Boolean(value);
}

/** Whether this event posed or resolved a card. */
function carriesCard(event: StreamEvent): boolean {
  const meta = metadata(event);
  if (meta.ask_user_resolved) return true;
  const nested = fields(meta.tool_metadata);
  return CARD_METADATA_KEYS.some(
    (key) => present(meta[key]) || present(nested?.[key]),
  );
}

/**
 * The order in which rows claim a place in the preview: how the turn ended,
 * cards, the result that carries the answer's data and usage, then ordinary
 * tool rows. A recovered error never displaces the row that says how the turn
 * really ended. Null means the preview does not need the row.
 */
const ORDINARY = 5;

function previewPriority(event: StreamEvent): number | null {
  const type = String(event.type ?? "");
  if (type === "done" || type === "cancelled") return 0;
  if (type === "error" && metadata(event).turn_terminal) return 1;
  if (carriesCard(event)) return 2;
  if (type === "result") return 3;
  if (type === "error") return 4;
  return type === "tool_call" || type === "tool_result" ? ORDINARY : null;
}

function encodedSize(event: StreamEvent): number {
  return utf8Encoder.encode(JSON.stringify(event)).length;
}

function clip(value: unknown, limit: number): unknown {
  if (typeof value !== "string" || value.length <= limit) return value;
  // Already clipped here once: a preview of a preview is the same preview.
  if (
    value.length === limit + TRUNCATION_NOTICE.length &&
    value.endsWith(TRUNCATION_NOTICE)
  ) {
    return value;
  }
  return `${value.slice(0, limit)}${TRUNCATION_NOTICE}`;
}

/** Cap a tool's text output. Card payloads travel under their own key. */
function boundPayload(event: StreamEvent): StreamEvent {
  let next = event;
  const content = clip(event.content, MAX_LEGACY_PAYLOAD_CHARS);
  if (content !== event.content) next = { ...next, content } as StreamEvent;
  const meta = metadata(event);
  let nested = fields(meta.tool_metadata);
  for (const key of ["content", "answer"] as const) {
    const value = clip(nested?.[key], MAX_LEGACY_PAYLOAD_CHARS);
    if (!nested || value === nested[key]) continue;
    nested = { ...nested, [key]: value };
    next = { ...next, metadata: { ...meta, tool_metadata: nested } };
  }
  return next;
}

function scalars(value: Fields): Fields {
  return Object.fromEntries(
    Object.entries(value)
      // The units a reading tool read are what its citations are linked by.
      .filter(([key, item]) => item === null || typeof item !== "object" || key === "locators")
      .map(([key, item]) => [key, clip(item, MAX_SHORT_VALUE_CHARS)]),
  );
}

function outline(event: StreamEvent, kept: Fields): StreamEvent {
  return {
    ...event,
    content: clip(event.content ?? "", MAX_SHORT_VALUE_CHARS),
    metadata: kept,
    _truncated: true,
  } as StreamEvent;
}

/** An ordinary tool row's outline: which step it was and how it began. */
function shorten(event: StreamEvent): StreamEvent {
  const meta = metadata(event);
  const kept = scalars(meta);
  for (const [key, value] of Object.entries(meta)) {
    const nested = fields(value);
    const short = nested && scalars(nested);
    if (short && Object.keys(short).length) kept[key] = short;
  }
  return outline(event, kept);
}

function numbers(value: unknown): Fields {
  return Object.fromEntries(
    Object.entries(fields(value) ?? {}).filter(
      ([, item]) => typeof item === "number" || typeof item === "boolean",
    ),
  );
}

/** What an oversized essential row keeps: its state, its card and its usage. */
function reduceEvent(event: StreamEvent): StreamEvent {
  const meta = metadata(event);
  const nested = fields(meta.tool_metadata) ?? {};
  const inner = fields(meta.metadata) ?? {};
  const pick = (source: Fields, keys: readonly string[]) =>
    Object.fromEntries(
      keys.filter((key) => source[key] !== undefined).map((key) => [key, source[key]]),
    );
  const kept: Fields = pick(meta, REDUCED_METADATA_KEYS);
  const cards = pick(nested, CARD_METADATA_KEYS);
  if (Object.keys(cards).length) kept.tool_metadata = cards;
  if (meta.usage_summary) kept.usage_summary = numbers(meta.usage_summary);
  if (inner.usage_summary || inner.cost_summary) {
    kept.metadata = {
      ...(inner.usage_summary ? { usage_summary: numbers(inner.usage_summary) } : {}),
      ...(inner.cost_summary ? { cost_summary: numbers(inner.cost_summary) } : {}),
    };
  }
  return outline(event, kept);
}

export function compactTracePreview(
  events: StreamEvent[],
  maxEvents = MAX_PREVIEW_EVENTS,
  maxBytes = MAX_PREVIEW_BYTES,
  maxEssentialBytes = MAX_ESSENTIAL_BYTES,
): { events: StreamEvent[]; truncated: boolean } {
  // Newest first within a priority, so the latest rows survive a full preview.
  const ranked = events
    .map((event, index) => ({ event, index, priority: previewPriority(event) }))
    .filter((row): row is typeof row & { priority: number } => row.priority !== null)
    .sort((a, b) => a.priority - b.priority || b.index - a.index)
    .slice(0, maxEvents);

  const kept = new Map<number, StreamEvent>();
  const ordinary: Array<{
    index: number;
    full: StreamEvent;
    size: number;
    short: StreamEvent;
    shortSize: number;
  }> = [];
  let essentialBytes = 0;
  for (const { event, index, priority } of ranked) {
    let row = event.type === "tool_result" ? boundPayload(event) : event;
    let size = encodedSize(row);
    if (priority === ORDINARY) {
      const short = shorten(row);
      const shortSize = encodedSize(short);
      ordinary.push(
        shortSize < size
          ? { index, full: row, size, short, shortSize }
          : { index, full: row, size, short: row, shortSize: size },
      );
      continue;
    }
    if (essentialBytes + size > maxEssentialBytes) {
      row = reduceEvent(row);
      size = encodedSize(row);
    }
    essentialBytes += size;
    kept.set(index, row);
  }

  // Every ordinary row first gets its outline, then the newest ones are shown
  // in full while there is room. One large file read therefore shortens itself
  // instead of pushing the other steps out.
  let usedBytes = 0;
  const listed: typeof ordinary = [];
  for (const row of ordinary) {
    if (usedBytes + row.shortSize > maxBytes) break;
    usedBytes += row.shortSize;
    listed.push(row);
  }
  for (const { index, full, size, short, shortSize } of listed) {
    const fits = usedBytes - shortSize + size <= maxBytes;
    if (fits) usedBytes += size - shortSize;
    kept.set(index, fits ? full : short);
  }

  const rows = [...kept].sort(([a], [b]) => a - b);
  return {
    events: rows.map(([, event]) => event),
    truncated:
      rows.length !== events.length ||
      rows.some(([index, event]) => event !== events[index]),
  };
}

/**
 * Whether the server holds more of this message's trace than the page does.
 *
 * Messages from before turns kept their own events have no `turn_id`; their
 * trace is stored with the message and is fetched by the same request.
 */
export function hasStoredTrace(message: {
  events?: StreamEvent[];
  trace?: MessageTraceMetadata;
}): boolean {
  const { trace, events } = message;
  return Boolean(
    trace && (trace.truncated || (trace.total ?? 0) > (events?.length ?? 0)),
  );
}

function countToolCalls(events: StreamEvent[]): number {
  return events.filter((event) => event.type === "tool_call").length;
}

/** Tool calls of this message that the server holds and the page does not. A
 *  preview leaves out the oldest rows, so these come before all it shows. */
export function omittedToolCalls(message: {
  events?: StreamEvent[];
  trace?: MessageTraceMetadata;
}): number {
  const held = countToolCalls(message.events ?? []);
  return Math.max(0, (message.trace?.tool_calls ?? held) - held);
}

/** What is known of the record when two answers are drawn as one. The span
 *  stays that of the first; the second is timed by its own events. */
export function joinedTrace(
  ...answers: Array<{ events?: StreamEvent[]; trace?: MessageTraceMetadata }>
): MessageTraceMetadata | undefined {
  if (!answers.some(({ trace }) => trace)) return undefined;
  return {
    ...answers[0].trace,
    truncated: answers.some(hasStoredTrace),
    tool_calls: answers.reduce(
      (calls, { events, trace }) => calls + (trace?.tool_calls ?? countToolCalls(events ?? [])),
      0,
    ),
  };
}

/**
 * Settle a finished message on the trace it keeps in memory: the compact
 * preview, plus the handle the disclosure needs to fetch the full trace back.
 *
 * Takes the message's own events, so it has to run where those are current —
 * in the reducer. The ``done`` frame lands in the same burst as the last
 * round's content, its tool call and any card it posed; a snapshot taken
 * outside the reducer misses that burst and settles the message on a trace
 * with no card in it and a clock that stops seconds early.
 *
 * Before compaction, each card resolution is stamped with the length of the
 * answer text streamed before it — the same ``assistant_content_offset`` the
 * backend writes when it persists the event. The preview drops the content
 * events, so this offset is what still says where the card sat in the text.
 */
export function settleMessageTrace(
  events: StreamEvent[],
  turnId: string | null,
  bounds?: MessageTraceMetadata,
): { events: StreamEvent[]; trace: MessageTraceMetadata } {
  const retracted = collectRetractedCallIds(events);
  let answerLength = 0;
  let lastSeq = 0;
  const stamped = events.map((event) => {
    lastSeq = Math.max(lastSeq, event.seq ?? 0);
    const meta = metadata(event);
    if (shouldAppendEventContent(event)) {
      const callId = typeof meta.call_id === "string" ? meta.call_id : "";
      if (!callId || !retracted.has(callId))
        answerLength += event.content.length;
      return event;
    }
    if (
      event.type === "progress" &&
      meta.ask_user_resolved &&
      meta.assistant_content_offset === undefined
    ) {
      return {
        ...event,
        metadata: { ...meta, assistant_content_offset: answerLength },
      } as StreamEvent;
    }
    return event;
  });
  const preview = compactTracePreview(stamped);
  const stamps = [
    bounds?.started_at,
    bounds?.ended_at,
    ...events.map((event) => event.timestamp),
  ].filter(
    (value): value is number =>
      typeof value === "number" && Number.isFinite(value),
  );
  return {
    events: preview.events,
    trace: {
      turn_id: turnId,
      total: events.length,
      last_seq: lastSeq,
      truncated: preview.truncated,
      tool_calls: countToolCalls(events),
      // Measured over the full stream before it is previewed away, for the
      // same reason the server sends these: the preview drops the events that
      // mark where the turn started.
      ...(stamps.length
        ? { started_at: Math.min(...stamps), ended_at: Math.max(...stamps) }
        : {}),
    },
  };
}

/**
 * What settling a turn means for one message in the session.
 *
 * The compaction is deferred by one turn. The turn that just finished is the
 * one a reader is most likely to open, and trading its events for a preview
 * means the rows they were watching a second ago have to come back from the
 * server — the reasoning disappears from the trace, the fetch lands, and the
 * block jumps. Keeping the newest turn whole costs one turn's events; the turn
 * before it is compacted instead, which is what bounds the memory.
 */
export type TraceSettleAction = "keep" | "compact" | "skip";

export function traceSettleAction(
  message: {
    id?: number;
    role: string;
    events?: StreamEvent[];
    trace?: MessageTraceMetadata;
  },
  settledMessageId: number,
): TraceSettleAction {
  if (message.role !== "assistant") return "skip";
  if (message.id === settledMessageId) return "keep";
  // An older turn is due for compaction only while it is still holding every
  // event it streamed. ``total`` counts the full stream, so a message whose
  // list is shorter has already been previewed — or was loaded as one.
  const total = message.trace?.total ?? 0;
  if (!message.trace?.turn_id || !total) return "skip";
  return (message.events?.length ?? 0) >= total ? "compact" : "skip";
}

export interface TraceSnapshot {
  events: StreamEvent[];
  metadata?: MessageTraceMetadata;
}

export interface MessageTraceMetadata {
  turn_id?: string | null;
  total?: number;
  last_seq?: number;
  truncated?: boolean;
  /** Tool calls in the whole turn. The preview of a long one holds fewer. */
  tool_calls?: number;
  /** Wall-clock start of the whole turn, epoch seconds. Supplied because the
   *  preview keeps only tool and terminal events: the moment the turn began
   *  is never among them, so timing the preview alone starts the clock at the
   *  first tool call. */
  started_at?: number | null;
  /** Wall-clock end of the whole turn, epoch seconds. */
  ended_at?: number | null;
}

export class TraceCache {
  private readonly entries = new Map<string, TraceSnapshot>();

  constructor(private readonly capacity = 5) {}

  retain(key: string, snapshot: TraceSnapshot): Array<[string, TraceSnapshot]> {
    this.entries.delete(key);
    this.entries.set(key, snapshot);
    const evicted: Array<[string, TraceSnapshot]> = [];
    while (this.entries.size > this.capacity) {
      const oldest = this.entries.keys().next().value;
      if (oldest === undefined) break;
      const released = this.release(oldest);
      if (released) evicted.push([oldest, released]);
    }
    return evicted;
  }

  release(key: string): TraceSnapshot | undefined {
    const snapshot = this.entries.get(key);
    this.entries.delete(key);
    return snapshot;
  }

  has(key: string): boolean {
    return this.entries.has(key);
  }

  clear(): void {
    this.entries.clear();
  }

  releaseExcept(keyPrefix: string): Array<[string, TraceSnapshot]> {
    const released: Array<[string, TraceSnapshot]> = [];
    for (const [key, snapshot] of this.entries) {
      if (key.startsWith(`${keyPrefix}:`)) continue;
      released.push([key, snapshot]);
      this.entries.delete(key);
    }
    return released;
  }

  get size(): number {
    return this.entries.size;
  }
}
