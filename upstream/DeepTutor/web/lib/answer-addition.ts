import type { StreamEvent } from "@/features/chat/model/protocol";
import { shouldAppendEventContent } from "@/lib/stream";

/**
 * What the server puts below an answer after the end of its turn: the
 * correction that a second reading of the answer brought (ADR 0098).
 */

/** How long to listen on after DONE. The server ends the reading after 25 s. */
export const AFTER_ANSWER_MS = 30_000;

/** The saved answer that *event* adds to, null for every other event. */
export function addedToMessage(event: StreamEvent): number | string | null {
  const id = event.type === "content" ? event.metadata?.added_to_message : null;
  return typeof id === "number" || typeof id === "string" ? id : null;
}

interface Answer {
  id?: number;
  role: string;
  content: string;
  rawContent?: string;
  events?: StreamEvent[];
}

/** The transcript with the text of *event* below its answer, once. */
export function addToAnswer<T extends Answer>(messages: T[], event: StreamEvent): T[] {
  const id = addedToMessage(event);
  const place = messages.findIndex((message) =>
    message.role === "assistant" && id !== null && String(message.id) === String(id));
  const answer = messages[place];
  if (!answer || answer.content.endsWith(event.content)) return messages;
  const next: T = {
    ...answer,
    content: answer.content + event.content,
    ...(answer.rawContent === undefined ? {} : { rawContent: answer.rawContent + event.content }),
    // An answer is drawn from its text events, or from its content when a
    // shortened trace left it none. One event alone would be all of it.
    ...(answer.events?.some(shouldAppendEventContent) ? { events: [...answer.events, event] } : {}),
  };
  return messages.map((message, index) => (index === place ? next : message));
}
