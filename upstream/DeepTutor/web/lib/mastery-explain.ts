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
import { readPosedQuestion } from "@/lib/mastery-question";
import { toolResultPayload } from "@/lib/tool-event";

/** Tool-metadata key the explanation card travels under. */
export const MASTERY_EXPLAIN_KEY = "mastery_explain";

export interface LearningFeedback {
  verdict: string;
  /** The objective had been mastered, and a later answer took that back. */
  backInLearning?: boolean;
  summary: string;
  correctAnswer?: string;
  reasoningSteps?: string[];
  covered?: string[];
  missing?: string[];
  nextSuggestion?: string;
  rubric?: { point: string; status: string; correction?: string }[];
  errorPattern?: string;
  variantQuestion?: string;
  nextActions?: string[];
  recommended?: string;
  drill?: {
    point?: string;
    question?: string;
    options?: string[];
    answer?: string;
  } | null;
}

export interface MasteryExplainData {
  /** What the learner is being asked to explain, in markdown. */
  prompt: string;
  /** The lesson to read before answering, in markdown. */
  teachingText?: string;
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
  /** Per-point rubric lines: point | status | correction. */
  rubric?: string;
  /** Structured feedback; preferred over prompt/points for reteach cards. */
  feedback?: LearningFeedback;
  /** "reteach" renders as read-only knowledge explanation. */
  kind?: string;
  /** Micro-drill queue progress, e.g. "2/5". */
  progress?: string;
  /** Choice options for a micro drill. */
  options?: string[];
  /** Queue point id for a micro-drill result. */
  pointId?: string;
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
  const teachingText = text(raw.teaching_text).trim();
  const sourceFooter = text(raw.source_footer).trim();
  const knowledgePointId = text(raw.knowledge_point_id).trim();
  const kind = text(raw.kind).trim();
  const progress = text(raw.progress).trim();
  const options = Array.isArray(raw.options)
    ? raw.options.map((item) => text(item).trim()).filter(Boolean)
    : [];
  const pointId = text(raw.point_id).trim();
  const rubric = text(raw.points).trim();
  const feedbackRaw = asRecord(raw.feedback);
  const feedback = feedbackRaw
    ? {
        verdict: text(feedbackRaw.verdict).trim(),
        backInLearning: feedbackRaw.backInLearning === true,
        summary: text(feedbackRaw.summary).trim(),
        correctAnswer: text(feedbackRaw.correctAnswer).trim() || undefined,
        reasoningSteps: Array.isArray(feedbackRaw.reasoningSteps)
          ? feedbackRaw.reasoningSteps.map((item) => text(item).trim()).filter(Boolean)
          : undefined,
        rubric: Array.isArray(feedbackRaw.rubric)
          ? feedbackRaw.rubric
              .map((item) => asRecord(item))
              .filter((item): item is Record<string, unknown> => item !== null)
              .map((item) => ({
                point: text(item.point).trim(),
                status: text(item.status).trim(),
                correction: text(item.correction).trim() || undefined,
              }))
              .filter((item) => item.point)
          : undefined,
        covered: Array.isArray(feedbackRaw.covered)
          ? feedbackRaw.covered.map((item) => text(item).trim()).filter(Boolean)
          : undefined,
        missing: Array.isArray(feedbackRaw.missing)
          ? feedbackRaw.missing.map((item) => text(item).trim()).filter(Boolean)
          : undefined,
        nextSuggestion: text(feedbackRaw.nextSuggestion).trim() || undefined,
        errorPattern: text(feedbackRaw.errorPattern).trim() || undefined,
        variantQuestion: text(feedbackRaw.variantQuestion).trim() || undefined,
        nextActions: Array.isArray(feedbackRaw.nextActions)
          ? feedbackRaw.nextActions.map((item) => text(item).trim()).filter(Boolean)
          : undefined,
        recommended: text(feedbackRaw.recommended).trim() || undefined,
        drill: asRecord(feedbackRaw.drill)
          ? {
              point: text(asRecord(feedbackRaw.drill)?.point).trim() || undefined,
              question: text(asRecord(feedbackRaw.drill)?.question).trim() || undefined,
              options: Array.isArray(asRecord(feedbackRaw.drill)?.options)
                ? (asRecord(feedbackRaw.drill)?.options as unknown[]).map((item) => text(item).trim()).filter(Boolean)
                : undefined,
              answer: text(asRecord(feedbackRaw.drill)?.answer).trim() || undefined,
            }
          : undefined,
      }
    : undefined;
  return {
    prompt,
    focus: parseFocus(raw.focus),
    ...(teachingText ? { teachingText } : {}),
    ...(sourceFooter ? { sourceFooter } : {}),
    ...(knowledgePointId ? { knowledgePointId } : {}),
    ...(rubric ? { rubric } : {}),
    ...(feedback ? { feedback } : {}),
    ...(kind ? { kind } : {}),
    ...(progress ? { progress } : {}),
    ...(options.length ? { options } : {}),
    ...(pointId ? { pointId } : {}),
  };
}

/**
 * The last message that shows a card of the course, or -1.
 *
 * The course has one next step, so an explanation card above that message is
 * history: its answer would reach a tutor who has moved on. A plain reply in
 * between, such as the answer to a side question, does not close the card.
 */
export function lastMessageWithLearningCard(
  messages: readonly { role: string; events?: readonly StreamEvent[] }[],
): number {
  for (let index = messages.length - 1; index >= 0; index--) {
    const message = messages[index];
    if (message.role !== "assistant") continue;
    if (message.events?.some((event) => readExplainCard(event) || readPosedQuestion(event))) return index;
  }
  return -1;
}
