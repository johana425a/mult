import type { StreamEvent } from "@/features/chat/model/protocol";
import type { OutlineItem } from "@/lib/research-types";

export type DeepResearchFollowupStatus = "researching" | "done" | "failed";

function eventMetadata(event: StreamEvent): Record<string, unknown> {
  return (event.metadata ?? {}) as Record<string, unknown>;
}

/** The event with which a turn proposes an outline. */
export function outlineEvent(
  events: readonly StreamEvent[] | undefined,
): StreamEvent | undefined {
  return events?.find(
    (event) => event.type === "result" && eventMetadata(event).outline_preview === true,
  );
}

/** The outline that a report is written from, as the learner had changed it. */
export function confirmedOutline(
  events: readonly StreamEvent[] | undefined,
): { event: StreamEvent; turnId: string; items: OutlineItem[] } | null {
  const event = events?.findLast((row) => eventMetadata(row).confirmed_outline);
  if (!event) return null;
  const { turn_id: turnId, sub_topics: items } = eventMetadata(event)
    .confirmed_outline as { turn_id?: string; sub_topics?: OutlineItem[] };
  return { event, turnId: turnId ?? "", items: items ?? [] };
}

export function isConfirmedResearchFollowup(
  events: StreamEvent[] | undefined,
): boolean {
  if (!events?.length) return false;
  if (outlineEvent(events)) return false;
  return events.some(
    (event) => event.stage === "researching" || event.stage === "reporting",
  );
}

/**
 * How the research turn ended, or `null` while it runs.
 *
 * A stored conversation ends with a `done` event. The page that watched the
 * turn never adds that event to the message, so the report itself and the
 * closing error count as well.
 */
function researchTurnEnd(events: StreamEvent[] | undefined): string | null {
  const ending = [...(events ?? [])]
    .reverse()
    .find(
      (event) =>
        event.type === "done" ||
        (event.type === "error" && eventMetadata(event).turn_terminal === true) ||
        (event.type === "result" && eventMetadata(event).outline_preview !== true),
    );
  if (!ending) return null;
  const status = eventMetadata(ending).status;
  if (typeof status === "string" && status) return status;
  return ending.type === "error" ? "failed" : "completed";
}

export function researchFollowupStatus(
  events: StreamEvent[] | undefined,
): DeepResearchFollowupStatus {
  const status = researchTurnEnd(events);
  if (status === null) return "researching";
  if (status !== "completed") return "failed";
  const response = authoritativeResearchReport(events, "");
  return isStructurallyCompleteResearchReport(response) ? "done" : "failed";
}

function isStructurallyCompleteResearchReport(content: string): boolean {
  const normalized = normalizeDeepResearchReportFormatting(content).trim();
  if (!normalized) return false;
  // A confirmed outline always has at least one researched section, so a
  // complete report needs introduction + one body section + conclusion.
  const numberedSections = normalized.match(/^##\s+\d+\.\s*\S/gm) ?? [];
  if (numberedSections.length < 3) return false;
  if (normalized.endsWith("</details>")) return true;
  return /[.!?)\]]$|(?=[^\x00-\x7f]$)\p{P}$/u.test(normalized);
}

export function normalizeDeepResearchReportFormatting(content: string): string {
  if (!content) return content;
  return content.replace(/^(# [^\r\n]*?)(?=##\s+\d+\.\s*)/, "$1\n\n");
}

export function authoritativeResearchReport(
  events: StreamEvent[] | undefined,
  fallback: string,
): string {
  for (let index = (events?.length ?? 0) - 1; index >= 0; index -= 1) {
    const event = events?.[index];
    if (!event || event.type !== "result") continue;
    const metadata = eventMetadata(event);
    if (metadata.outline_preview === true) continue;
    const response = metadata.response;
    if (typeof response === "string" && response.trim()) {
      return normalizeDeepResearchReportFormatting(response);
    }
  }
  return normalizeDeepResearchReportFormatting(fallback);
}

interface ResearchMessage {
  role: string;
  content: string;
  capability?: string;
  events?: StreamEvent[];
}

/** An outline of the conversation, and what became of its report. */
export interface ResearchCard<M> {
  /** The message that holds the outline. */
  outlineAt: number;
  status: "editing" | DeepResearchFollowupStatus;
  /** The newest attempt at the report. */
  report?: M;
  /** The report is drawn further down, where it was written. */
  reportBelow?: boolean;
}

/**
 * The rows that show an outline, and the messages that have no row of their own.
 *
 * An outline and its report are two turns without a message of the learner in
 * between, and are drawn as one answer. Another attempt takes the place of the
 * one before. When something else was asked before the start, the report stays
 * where it was written, below its outline.
 */
export function researchCards<M extends ResearchMessage>(
  messages: readonly M[],
  isStreaming: boolean,
): { cards: Map<number, ResearchCard<M>>; absorbed: Set<number> } {
  const cards = new Map<number, ResearchCard<M>>();
  const absorbed = new Set<number>();
  const outlines: Array<{ at: number; turnId: string }> = [];
  // The card that the next answer belongs to until the learner says something.
  let open: { row: number; outlineAt: number } | null = null;
  for (const [index, message] of messages.entries()) {
    if (message.role === "user") open = null;
    if (message.role !== "assistant" || message.capability !== "deep_research") continue;
    const proposal = outlineEvent(message.events);
    if (proposal) {
      outlines.push({ at: index, turnId: proposal.turn_id ?? "" });
      cards.set(index, { outlineAt: index, status: "editing" });
      open = { row: index, outlineAt: index };
      continue;
    }
    const named = confirmedOutline(message.events)?.turnId;
    // Reports from before outlines were named follow the nearest one.
    const nearest = isConfirmedResearchFollowup(message.events) ? outlines.at(-1)?.at : undefined;
    const outlineAt: number | undefined = named
      ? outlines.find((outline) => outline.turnId === named)?.at
      : (open?.outlineAt ?? nearest);
    if (outlineAt === undefined) continue;
    const row: number = open && open.outlineAt === outlineAt ? open.row : index;
    const running = isStreaming && index === messages.length - 1;
    cards.set(row, { outlineAt, report: message, status: reportStatus(message, running) });
    if (row !== index) absorbed.add(index);
    open = { row, outlineAt };
  }
  for (const [row, { outlineAt, report, status }] of cards) {
    const outline = cards.get(outlineAt);
    if (row === outlineAt || (outline?.report && !outline.reportBelow)) continue;
    // After a failure the outline can be started from here as well.
    cards.set(outlineAt, {
      outlineAt, report, reportBelow: true, status: status === "failed" ? "editing" : status,
    });
  }
  return { cards, absorbed };
}

function reportStatus(message: ResearchMessage, running: boolean): DeepResearchFollowupStatus {
  const status = researchFollowupStatus(message.events);
  if (status !== "researching" || running) return status;
  // It has ended, but nothing says how.
  return isStructurallyCompleteResearchReport(message.content) ? "done" : "failed";
}

export function shouldReturnToChatAfterResearch(
  events: StreamEvent[] | undefined,
): boolean {
  if (!isConfirmedResearchFollowup(events)) return false;
  return researchTurnEnd(events) !== null;
}
