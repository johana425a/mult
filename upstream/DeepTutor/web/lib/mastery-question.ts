/**
 * Reading a mastery question — and its verdict — out of a turn's events.
 *
 * A mastery question is graded work, not a clarifying question: it names the
 * objective it is testing, it is the Nth attempt at that objective, it has a
 * difficulty, and it ends in a ruling with an explanation. So it travels on
 * its own tool-metadata key, `mastery_question`, and this module is the only
 * place that knows its shape — the generic `ask_user` card and everything
 * written against it are a different thing entirely.
 *
 * It used to ride the `ask_user` channel, marked with a `kind` every reader
 * had to branch on. Questions posed before that changed are still in the
 * history, so `readPosedQuestion` also reads the old envelope.
 *
 * The verdict arrives separately, on the `mastery_grade` tool result — often a
 * round later than the question. Indexing it by question id here is what lets
 * the card that asked show the answer, rather than leaving the learner to find
 * it in the prose below.
 */

import type { StreamEvent } from "@/features/chat/model/protocol";
import { toolResultMetadata, toolResultPayload } from "@/lib/tool-event";

/** Tool-metadata key the posed card travels under. */
export const MASTERY_QUESTION_KEY = "mastery_question";
/**
 * The `kind` marker on the older `ask_user`-shaped card. Only history carries
 * it; nothing posed now needs a discriminator, because the key *is* the
 * discriminator.
 */
export const MASTERY_QUESTION_KIND = MASTERY_QUESTION_KEY;

export interface MasteryQuestionOption {
  label: string;
  body: string;
}

export interface MasteryQuestion {
  questionId: string;
  prompt: string;
  questionType: string;
  objectiveName: string;
  difficulty: string;
  attempt: number;
  options: MasteryQuestionOption[];
  allowFreeText: boolean;
  leadIn: string;
  leadInVersion: number;
  teachingText: string;
  /** Shown before; the card holds it back until the question is answered. */
  teachingAfter?: boolean;
  sourceFooter: string;
  glossaryWarnings: { term: string; canonical: string; reason: string }[];
  glossaryScope: string;
  visual?: { task: string; answerCues: string; keyStatus: string; hintsUsed: number; pixelsInspected?: boolean; sources: { imageUrl: string; url: string; sourcePath: string; page: number | null }[] };
}

export interface MasteryGradeResult {
  questionId: string;
  isCorrect: boolean;
  learnerAnswer: string;
  correctLabel: string;
  correctBody: string;
  explanation: string;
  /** Set when the answer was judged, not compared: also `partial` and `ungraded`. */
  result?: string;
  /** Why a written answer got its verdict, addressed to the learner. */
  note?: string;
  independent?: boolean;
}

/** The verdict in a few words, as a key for `t`. */
export function verdictWords(grade: MasteryGradeResult): string {
  if (grade.result === "ungraded") return "Ungraded — mastery unchanged";
  if (grade.isCorrect) return "Correct";
  return grade.result === "partial" ? "Partly right" : "Not quite";
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function parseQuestion(value: unknown): MasteryQuestion | null {
  const raw = asRecord(value);
  if (!raw) return null;
  const questionId = text(raw.question_id).trim();
  if (!questionId) return null;
  const objective = asRecord(raw.objective);
  const options = Array.isArray(raw.options)
    ? raw.options
        .map((entry) => asRecord(entry))
        .filter((entry): entry is Record<string, unknown> => entry !== null)
        .map((entry) => ({
          label: text(entry.label),
          body: text(entry.body),
        }))
        .filter((option) => option.label)
    : [];
  const attempt = Number(raw.attempt);
  const visual = asRecord(raw.visual);
  const visualSources = Array.isArray(visual?.sources) ? visual.sources.map(asRecord).filter((ref): ref is Record<string, unknown> => ref !== null)
    .filter((ref) => text(ref.image_url).startsWith("/api/knowledge-bases/") && text(ref.url).startsWith("/api/knowledge-bases/"))
    .map((ref) => ({ imageUrl: text(ref.image_url), url: text(ref.url), sourcePath: text(ref.source_path), page: typeof ref.page === "number" ? ref.page : null })) : [];
  return {
    questionId,
    prompt: text(raw.prompt),
    questionType: text(raw.question_type) || "short",
    objectiveName: text(objective?.name).trim(),
    difficulty: text(raw.difficulty).trim(),
    attempt: Number.isFinite(attempt) && attempt > 0 ? Math.floor(attempt) : 1,
    options,
    allowFreeText: raw.allow_free_text !== false,
    leadIn: text(raw.lead_in).trim().slice(0, 500),
    leadInVersion: Number(raw.lead_in_version) === 1 ? 1 : 0,
    teachingText: text(raw.teaching_text),
    ...(raw.teaching_after === true ? { teachingAfter: true } : {}),
    sourceFooter: text(raw.source_footer),
    glossaryWarnings: Array.isArray(raw.glossary_warnings)
      ? raw.glossary_warnings
          .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
          .map((item) => ({
            term: text(item.term),
            canonical: text(item.canonical),
            reason: text(item.reason),
          }))
          .filter((item) => item.term)
      : [],
    glossaryScope: text(raw.glossary_scope),
    ...(visual ? { visual: { task: text(visual.task), answerCues: text(visual.answer_cues), keyStatus: text(visual.key_status), hintsUsed: Number(visual.hints_used) || 0, pixelsInspected: visual.pixels_inspected === true, sources: visualSources } } : {}),
  };
}

function parseGrade(value: unknown): MasteryGradeResult | null {
  const raw = asRecord(value);
  if (!raw) return null;
  const questionId = text(raw.question_id).trim();
  if (!questionId) return null;
  return {
    questionId,
    isCorrect: raw.result !== "ungraded" && raw.result !== "partial" && raw.is_correct === true,
    learnerAnswer: text(raw.learner_answer),
    correctLabel: text(raw.correct_label),
    correctBody: text(raw.correct_body),
    explanation: text(raw.explanation),
    ...(text(raw.result) ? { result: text(raw.result) } : {}),
    ...(text(raw.note) ? { note: text(raw.note) } : {}),
    ...(typeof raw.independent === "boolean" ? { independent: raw.independent } : {}),
  };
}

/**
 * The mastery question a single event posed, or null if it posed none.
 *
 * The one place that knows where a posed card lives on the wire, so the
 * surfaces that lay out a message (interleaving cards with text) and the ones
 * that only count them read the same thing. The older `ask_user`-shaped
 * envelope is read too, for cards already in a learner's history.
 */
export function readPosedQuestion(event: StreamEvent): MasteryQuestion | null {
  if (event.type !== "tool_result") return null;
  const own = parseQuestion(
    toolResultPayload(event.metadata, MASTERY_QUESTION_KEY),
  );
  if (own) return own;
  const askUser = asRecord(toolResultPayload(event.metadata, "ask_user"));
  if (!askUser || askUser.kind !== MASTERY_QUESTION_KIND) return null;
  return parseQuestion(askUser[MASTERY_QUESTION_KIND]);
}

/**
 * Every mastery question this message posed, by question id.
 *
 * Keyed rather than reduced to one because a single turn poses several: the
 * turn resumes on the same message after each answer, so a learner working an
 * objective ends up with a run of cards in one message. Each of those cards
 * has to render its own question, and the id is what tells them apart.
 */
export function collectMasteryQuestions(
  events: StreamEvent[] | undefined,
): Map<string, MasteryQuestion> {
  const questions = new Map<string, MasteryQuestion>();
  for (const event of events ?? []) {
    const question = readPosedQuestion(event);
    if (question) questions.set(question.questionId, question);
  }
  return questions;
}

/**
 * The mastery question this message posed last, or null when it posed none.
 *
 * For the surfaces that render one card per message; where the cards are
 * inlined in stream order, use :func:`collectMasteryQuestions` so each card
 * gets its own question rather than all of them showing the last one.
 */
export function extractMasteryQuestion(
  events: StreamEvent[] | undefined,
): MasteryQuestion | null {
  const questions = [...collectMasteryQuestions(events).values()];
  return questions.length ? questions[questions.length - 1] : null;
}

/** The open question of the server's snapshot, in the card's own shape. */
export function readSnapshotQuestion(value: unknown): MasteryQuestion | null {
  return parseQuestion(value);
}

/**
 * The card for the open question (ADR 0038): the snapshot says what is asked.
 * The turn that posed it adds only what the snapshot does not keep — the terms
 * to confirm, and a lesson that was written again for the same question.
 */
export function openQuestionCard(
  snapshot: MasteryQuestion,
  posed?: MasteryQuestion | null,
): MasteryQuestion {
  if (!posed || posed.questionId !== snapshot.questionId) return snapshot;
  return {
    ...snapshot,
    teachingText: posed.teachingText || snapshot.teachingText,
    sourceFooter: posed.teachingText ? posed.sourceFooter : snapshot.sourceFooter,
    glossaryWarnings: posed.glossaryWarnings,
    glossaryScope: posed.glossaryScope,
  };
}

/** Index of the last message that posed *questionId*, or -1 when none did. */
export function lastMessagePosing(
  messages: Array<{ events?: StreamEvent[] }>,
  questionId: string,
): number {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (collectMasteryQuestions(messages[index].events).has(questionId)) return index;
  }
  return -1;
}

function readGrade(event: StreamEvent): MasteryGradeResult | null {
  if (event.type !== "tool_result") return null;
  return parseGrade(asRecord(toolResultPayload(event.metadata, "mastery_grade"))?.result);
}

/**
 * Every graded verdict in this conversation, by question id.
 *
 * Built across all messages rather than per message: the ruling usually lands
 * in the same turn as the question, but a learner who answers in the composer
 * instead of on the card is graded a turn later, and the card should show the
 * answer either way.
 */
export function collectMasteryGrades(
  messages: Array<{ events?: StreamEvent[] }>,
): Map<string, MasteryGradeResult> {
  const grades = new Map<string, MasteryGradeResult>();
  for (const message of messages) {
    for (const event of message.events ?? []) {
      const grade = readGrade(event);
      if (grade) grades.set(grade.questionId, grade);
    }
  }
  return grades;
}

/**
 * A question answered here may have been posed in another conversation.
 * Keep its public copy on the grading message only if this branch has no
 * original card. It never counts as a newly posed question.
 */
export function collectRecoveredQuestions(
  messages: readonly { role: string; events?: readonly StreamEvent[] }[],
): Map<number, MasteryQuestion[]> {
  const posed = new Set<string>();
  const recovered = new Map<string, { index: number; question: MasteryQuestion }>();
  for (const [index, message] of messages.entries()) {
    if (message.role !== "assistant") continue;
    for (const event of message.events ?? []) {
      if (event.type !== "tool_result") continue;
      const original = readPosedQuestion(event);
      if (original) posed.add(original.questionId);
      const metadata = toolResultMetadata(event.metadata);
      if (!metadata?.mastery_graded_question) continue;
      const question = parseQuestion(metadata.mastery_graded_question);
      const result = asRecord(asRecord(metadata.mastery_grade)?.result);
      if (
        !question?.prompt.trim() ||
        !result ||
        (typeof result.is_correct !== "boolean" &&
          result.result !== "ungraded" &&
          result.result !== "partial") ||
        text(result.question_id).trim() !== question.questionId
      ) continue;
      recovered.set(question.questionId, { index, question });
    }
  }
  const rows = new Map<number, MasteryQuestion[]>();
  for (const [id, { index, question }] of recovered) {
    if (!posed.has(id)) rows.set(index, [...(rows.get(index) ?? []), question]);
  }
  return rows;
}

/**
 * The verdict each question follows, by the new question's id: the one given
 * since the question before it. The graded card has usually left the screen
 * when the next one arrives, so the next one says how the last answer did.
 */
export function collectPrecedingGrades(
  messages: Array<{ events?: StreamEvent[] }>,
): Map<string, MasteryGradeResult> {
  const preceding = new Map<string, MasteryGradeResult>();
  let latest: MasteryGradeResult | null = null;
  for (const message of messages) {
    for (const event of message.events ?? []) {
      const posed = readPosedQuestion(event);
      if (posed) {
        if (latest && latest.questionId !== posed.questionId) {
          preceding.set(posed.questionId, latest);
          latest = null;
        }
        continue;
      }
      // A lesson or a drill in between has taken the mistake up already.
      if (event.type === "tool_result" && toolResultPayload(event.metadata, "mastery_explain")) {
        latest = null;
      }
      latest = readGrade(event) ?? latest;
    }
  }
  return preceding;
}

/**
 * Every question the learner declined, by question id.
 *
 * A skip is a verdict of its own: the engine drops the question without an
 * attempt, so no grade will ever arrive for it, and a card left looking
 * answerable would send an answer nothing is waiting for. Collected across
 * messages for the same reason grades are — the skip rides on the turn that
 * follows the one that posed the card.
 */
export function collectMasterySkips(
  messages: Array<{ events?: StreamEvent[] }>,
): Set<string> {
  const skipped = new Set<string>();
  for (const message of messages) {
    for (const event of message.events ?? []) {
      if (event.type !== "tool_result") continue;
      const payload = asRecord(
        toolResultPayload(event.metadata, "mastery_skip_question"),
      );
      if (!payload || payload.skipped !== true) continue;
      const questionId = text(payload.question_id).trim();
      if (questionId) skipped.add(questionId);
    }
  }
  return skipped;
}
