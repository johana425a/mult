import type { StreamEvent } from "@/features/chat/model/protocol";
import {
  MASTERY_QUESTION_KIND,
  readPosedQuestion,
} from "@/lib/mastery-question";
import { toolResultPayload } from "@/lib/tool-event";

/**
 * Shown when a reply could not be delivered — the turn that asked the
 * question is gone (most often a backend restart since it was posed).
 *
 * One string, three surfaces: the question card renders it inline, the
 * mastery and reading composers raise it as a toast. Keeping it here keeps
 * them saying the same thing, and keeps a single key in the locale files.
 */
export const REPLY_NOT_DELIVERED =
  "This question is no longer active, so your answer could not be sent. Send a new message to continue.";

/**
 * Shown when a composer's reply was refused and re-sent as a new message.
 *
 * The composers used to raise {@link REPLY_NOT_DELIVERED} instead and stop,
 * which discarded what the user had typed — while telling them to do the one
 * thing the composer was refusing to do. They now fall through to an ordinary
 * message, so the honest report is that the text went somewhere, just not to
 * the question.
 *
 * The card keeps {@link REPLY_NOT_DELIVERED}: its own Submit really has
 * nowhere to send an answer, and it has no composer to fall through to.
 */
export const REPLY_SENT_AS_NEW_MESSAGE =
  "That question is no longer waiting for an answer, so this was sent as a new message.";

/**
 * Shown when composer text would have answered a terminal or desktop
 * permission review. Only the review card's own buttons can settle it, so
 * the text goes back into the box instead of dismissing the review.
 */
export const REPLY_KEPT_FOR_REVIEW =
  "Use the buttons on the request above to answer it. Your text is kept in the box.";

/**
 * Shown when composer text was meant for a question that has just been
 * replaced (or while a Stop is on its way). The text is not sent anywhere;
 * it goes back into the box so the learner can answer what is shown now.
 */
export const REPLY_KEPT_FOR_NEWER_QUESTION =
  "A newer question is waiting above. Your text is kept in the box so you can answer it.";

/**
 * Shown when a reply was delivered while files were attached. A reply carries
 * text only, so the files stay in the box for the next message.
 */
export const REPLY_LEFT_ATTACHMENTS =
  "Your answer was sent without the attachments. They stay in the box and go with your next message.";

/** Why a reply was refused: the app was closed, and the question waits again. */
export const QUESTION_OPEN = "question_open";

/**
 * The notice for a composer reply that goes out as a new message, or null when
 * that message is still the answer to the question.
 */
export function newMessageNotice(refusal: string | null | undefined): string | null {
  return refusal === QUESTION_OPEN ? null : REPLY_SENT_AS_NEW_MESSAGE;
}

/**
 * The notice for a composer reply that was refused while its question is
 * still waiting, or null when the question is gone (then the text is sent as
 * a new message, see {@link newMessageNotice}). `refusal` is the
 * chat adapter's `takeReplyRefusal()`.
 */
export function keptReplyNotice(refusal: string | null | undefined): string | null {
  if (refusal === "permission_review") return REPLY_KEPT_FOR_REVIEW;
  if (refusal === "stale_card" || refusal === "stopping") return REPLY_KEPT_FOR_NEWER_QUESTION;
  return null;
}

type MessageWithEvents = {
  events?: StreamEvent[];
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function eventBelongsToTurn(
  event: StreamEvent,
  turnId?: string | null,
): boolean {
  if (!turnId) return true;
  return !event.turn_id || event.turn_id === turnId;
}

function askUserPayloadFrom(
  event: StreamEvent,
): Record<string, unknown> | null {
  return asRecord(toolResultPayload(event.metadata, "ask_user"));
}

/**
 * A mastery card posed before mastery questions got their own event key: it
 * arrived on the `ask_user` channel with a `kind` marker.
 *
 * It must not count as a live pause. `mastery_quiz` ends its turn and the
 * answer opens the next one (see `MasteryStudy`'s `answerMasteryQuestion`),
 * so no `ask_user_resolved` ever arrives for it — and treating one as a pause
 * left every composer permanently convinced the learner owed a same-turn
 * reply, routing their next message (a question about the material included)
 * into a `submit_user_reply` for a turn that had already finished. The backend
 * refused it, and the learner got "this question is no longer active".
 *
 * Cards posed now cannot reach this code at all: they are not `ask_user`
 * payloads.
 */
function isLegacyMasteryCard(payload: Record<string, unknown>): boolean {
  return payload.kind === MASTERY_QUESTION_KIND;
}

function askUserToolCallId(event: StreamEvent): string {
  const meta = asRecord(event.metadata);
  return typeof meta?.tool_call_id === "string" ? meta.tool_call_id.trim() : "";
}

/**
 * The app was closed while the turn waited for this answer (ADR 0049). The
 * turn is over, but its question is not: the next message can answer it.
 */
function leavesQuestionOpen(event: StreamEvent): boolean {
  return event.type === "done" && asRecord(event.metadata)?.open_question === true;
}

export function hasOpenQuestion(events: StreamEvent[] | undefined): boolean {
  return Boolean(events?.some(leavesQuestionOpen));
}

/**
 * The message that answers an open question from its card: the chosen text, or
 * each question with its answer when there are several. Null: nothing is open.
 */
export function openQuestionAnswer(
  events: StreamEvent[] | undefined,
  answers: Array<{ questionId: string; text?: string }>,
  skipped: string,
): string | null {
  if (!hasOpenQuestion(events)) return null;
  const payload = [...events!].reverse().map((event) =>
    event.type === "tool_result" ? askUserPayloadFrom(event) : null).find(Boolean);
  if (!payload) return null;
  const given = answers
    .map((answer) => ({ questionId: answer.questionId, text: answer.text?.trim() ?? "" }))
    .filter((answer) => answer.text);
  if (given.length === 0) return skipped;
  const questions = Array.isArray(payload.questions) ? payload.questions.map(asRecord) : [];
  if (questions.length < 2) return given[0].text;
  return given.map((answer) => {
    const prompt = questions.find((question) => question?.id === answer.questionId)?.prompt;
    return typeof prompt === "string" ? `${prompt.trim()}\n${answer.text}` : answer.text;
  }).join("\n\n");
}

/** A stopped or failed turn has ended: it cannot take an answer any more. */
export function endsTurnUnfinished(event: StreamEvent): boolean {
  const meta = asRecord(event.metadata);
  return (event.type === "done" || (event.type === "error" && meta?.turn_terminal === true)) &&
    typeof meta?.status === "string" && meta.status !== "completed";
}

function pendingCards(
  events: StreamEvent[] | undefined,
  turnId: string | null | undefined,
  includeMastery: boolean,
): Set<string> {
  const pending = new Set<string>();
  let anonymousCount = 0;

  for (const event of events ?? []) {
    if (!eventBelongsToTurn(event, turnId)) continue;
    const meta = asRecord(event.metadata);

    if (endsTurnUnfinished(event) || leavesQuestionOpen(event)) {
      for (const card of pending) if (!card.startsWith("mastery:")) pending.delete(card);
      continue;
    }

    if (event.type === "tool_result") {
      const posed = readPosedQuestion(event);
      if (posed) {
        // A posed question waits on the learner, but not on this turn.
        if (includeMastery) pending.add(`mastery:${posed.questionId}`);
        continue;
      }
      const payload = askUserPayloadFrom(event);
      if (payload && (includeMastery || !isLegacyMasteryCard(payload))) {
        const toolCallId = askUserToolCallId(event);
        pending.add(
          toolCallId ? `id:${toolCallId}` : `anon:${anonymousCount++}`,
        );
      }
      continue;
    }

    if (event.type === "progress" && meta?.ask_user_resolved === true) {
      const resolvedId =
        typeof meta.ask_user_tool_call_id === "string"
          ? meta.ask_user_tool_call_id.trim()
          : "";
      if (resolvedId) {
        pending.delete(`id:${resolvedId}`);
      } else {
        pending.clear();
      }
    }
  }

  return pending;
}

/**
 * Returns true when a stream contains an ask_user card that has not yet
 * emitted the matching ask_user_resolved progress event.
 *
 * This is the *pause* question: is the turn parked, waiting for a reply that
 * belongs to it? Mastery cards are excluded — see `isLegacyMasteryCard`.
 */
export function hasPendingAskUser(
  events: StreamEvent[] | undefined,
  turnId?: string | null,
): boolean {
  return pendingCards(events, turnId, false).size > 0;
}

/** The turn itself is parked on a question: it has not ended, and nothing runs. */
export function isWaitingForAnswer(events: StreamEvent[] | undefined): boolean {
  return hasPendingAskUser(events) && !events?.some((event) => event.type === "done");
}

export function hasPendingAskUserInMessages(
  messages: MessageWithEvents[],
  turnId?: string | null,
): boolean {
  return messages.some((message) => hasPendingAskUser(message.events, turnId));
}

/** Distinguish retries from a later question with the same answer (#1648). */
export function pendingAskUserKeyInMessages(
  messages: MessageWithEvents[],
  turnId?: string | null,
): string {
  return JSON.stringify(messages
    .map((message) => [...pendingCards(message.events, turnId, false)])
    .filter((keys) => keys.length > 0));
}

/**
 * Returns true when *any* card is still waiting on the user — a paused
 * `ask_user` or a mastery question that ended its turn.
 *
 * For surfaces that only care that something on screen wants the user's
 * attention (keeping it scrolled into view), not for anything that decides
 * where their next message is sent.
 */
export function hasPendingUserCard(
  events: StreamEvent[] | undefined,
  turnId?: string | null,
): boolean {
  return pendingCards(events, turnId, true).size > 0;
}
