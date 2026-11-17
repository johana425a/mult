/**
 * Reading a mastery explanation card out of a turn's events.
 *
 * The mastery surface asks two different things of a learner. A *question*
 * (see `lib/mastery-question`) is graded work: it names the objective it
 * tests, offers options and ends in a ruling. An *explanation* asks the
 * learner to put a concept into their own words instead — it names the points
 * a good answer should cover and has no options and no verdict at all. The two
 * therefore travel on different tool-metadata keys, `mastery_explain` and
 * `mastery_question`, and this module is the only place that knows the
 * explanation's shape.
 *
 * Nothing here submits anything: an explanation is sent as the learner's next
 * ordinary message, so the layout only needs to render what the card says.
 */

import type { StreamEvent } from "@/features/chat/model/protocol";
import { toolResultPayload } from "@/lib/tool-event";

/** Tool-metadata key the explanation card travels under. */
export const MASTERY_EXPLAIN_KEY = "mastery_explain";

export interface MasteryExplainData {
  /** What the learner is being asked to explain, in markdown. */
  prompt: string;
  /** The points a good explanation should cover, in the order written. */
  focus: string[];
  /** Provenance line for the prompt, printed as written (it may be multi-line). */
  sourceFooter?: string;
  /**
   * The knowledge point this card belongs to, when the tutor named one. It is
   * carried for identification only — the reply is not tied to it, because an
   * explanation is not a graded attempt that the engine commits.
   */
  knowledgePointId?: string;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/**
 * The points to cover, from the two shapes a writer plausibly emits.
 *
 * Plain strings are the normal case. An object is accepted too, because a
 * "focus" list written as `[{ text }]` is the same list and reading only one
 * of them would silently drop every point — a card that asks the learner to
 * cover nothing.
 */
function parseFocus(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((entry) => {
      if (typeof entry === "string") return entry.trim();
      const record = asRecord(entry);
      if (!record) return "";
      return text(record.text ?? record.point ?? record.label).trim();
    })
    .filter((point) => point.length > 0);
}

/**
 * The explanation card a single event posed, or null when it posed none.
 *
 * A card with no prompt is not a card: there would be nothing on screen to
 * answer, so the empty payload is dropped rather than rendered as a blank box.
 */
export function readExplainCard(
  event: StreamEvent,
): MasteryExplainData | null {
  if (event.type !== "tool_result") return null;
  const raw = asRecord(toolResultPayload(event.metadata, MASTERY_EXPLAIN_KEY));
  if (!raw) return null;
  const prompt = text(raw.prompt).trim();
  if (!prompt) return null;
  const sourceFooter = text(raw.source_footer).trim();
  const knowledgePointId = text(raw.knowledge_point_id).trim();
  return {
    prompt,
    focus: parseFocus(raw.focus),
    ...(sourceFooter ? { sourceFooter } : {}),
    ...(knowledgePointId ? { knowledgePointId } : {}),
  };
}
