/**
 * What a later message has replaced is not sent with every request (ADR 0110).
 *
 * A session keeps each message as it was written. With every question that is a
 * new snapshot of the folder, the access and the learner's wishes, and in a
 * lesson the state of the lesson too. Each replaces the one before it and says
 * so, yet all of them went out again with every later request: 22 short
 * questions about a stock list carried 93,000 characters of snapshots for 4,700
 * characters of questions.
 *
 * A request now leaves out what a later message of the same kind replaces, and
 * runtime data that a later question repeats word for word. What was said, done
 * and read stays: questions, answers, tools with their results, pictures, and
 * runtime data that came only once.
 *
 * A provider reads the beginning that it knows for a small part of the price, up
 * to the first word that is new to it. Leaving a piece out therefore costs one
 * more reading of all that follows. So old pieces go when a new question comes,
 * and only when they are larger than what must be read again. What was decided at
 * the earlier questions is worked out again from the messages alone, so that all
 * requests of a conversation begin alike.
 */
import { isAnswer, isContext, isQuestion, turnStarts } from './declined_history.mjs';

/** Between the runtime data of a turn and the learner's words. */
export const BEFORE_QUESTION = '\n\nThe user\'s message:\n';
/** The state of a lesson stands behind the learner's words (capabilities/mastery/loop.py). */
export const LESSON_STATE = '[Current-turn mastery_status snapshot]\n';
/** What was looked up for this one question comes after the state. It has no successor. */
const LOOKED_UP = '\n\n[Current-turn ';
/** Characters. Less than this is not worth another reading. */
const LEAST = 3000;
/** How many characters are read again for each one that goes. It then stays away from all later requests, and a
 * learner who thinks for a while pays the full price for everything, because the provider has forgotten the beginning. */
const WORTH = 2;
/** About what a picture weighs beside text. */
const PICTURE = 4000;

/** What the learner wrote, without the state of the lesson behind it. */
export function withoutLessonState(text) {
  const start = text.indexOf(LESSON_STATE), words = text.slice(0, Math.max(0, start)).trimEnd();
  if (!words) return text;
  const next = text.indexOf(LOOKED_UP, start);
  return next < 0 ? words : words + text.slice(next);
}

const weightOf = block => block.type === 'text' || block.type === 'reasoning' ? block.text?.length ?? 0
  : block.type === 'tool-call' ? String(block.arguments ?? '').length : PICTURE;

/** The pieces of a message that a later one can replace, under a name that both have. */
function piecesOf(message) {
  const { content } = message;
  if (isContext(message)) return [{ name: 'context', block: null, text: null }];
  if (!isQuestion(message)) return [];
  return content.flatMap((block, index) => {
    if (block.type !== 'text') return [];
    if (!index && content.length > 1 && block.text.endsWith(BEFORE_QUESTION)) return [{ name: block.text, block, text: null }];
    const text = withoutLessonState(block.text);
    return text === block.text ? [] : [{ name: 'lesson', block, text }];
  });
}

/** Messages with their pieces: how much of them always goes out, and at which question each piece is out of date. */
function survey(messages) {
  const starts = turnStarts(messages), latest = new Map();
  let turn = -1, answered = false;
  const rows = messages.map((message, index) => {
    if (index === starts[turn + 1]) { turn += 1; answered = false; }
    answered ||= isAnswer(message);
    const pieces = piecesOf(message);
    let stays = message.content.reduce((sum, block) => sum + weightOf(block), 0);
    for (const piece of pieces) {
      piece.goes = (piece.block ? [piece.block] : message.content).reduce((sum, block) => sum + weightOf(block), 0) - (piece.text?.length ?? 0);
      stays -= piece.goes;
      // A new state that comes between the steps of an answer counts from the next question on.
      const from = answered ? turn + 1 : turn, before = latest.get(piece.name);
      if (before) before.until = Math.max(from, before.turn + 1);
      latest.set(piece.name, Object.assign(piece, { turn, until: Infinity }));
    }
    return { pieces, stays };
  });
  return { rows, starts };
}

/** The pieces that are left out of the coming request. */
function outOfDate(messages) {
  const { rows, starts } = survey(messages), out = new Set();
  for (let turn = 1; turn < starts.length; turn += 1) {
    const found = [];
    let goes = 0, stays = 0, gain = 0, count = 0;
    for (let index = starts[turn] - 1; index >= 0; index -= 1) {
      stays += rows[index].stays;
      for (const piece of rows[index].pieces) {
        if (out.has(piece)) continue;
        if (piece.until > turn) { stays += piece.goes; continue; }
        found.push(piece); goes += piece.goes;
      }
      if (goes >= LEAST && goes * WORTH - stays > gain) { gain = goes * WORTH - stays; count = found.length; }
    }
    for (const piece of found.slice(0, count)) out.add(piece);
  }
  return { rows, out };
}

/** The same messages when nothing in them is out of date. */
export function withoutSuperseded(messages) {
  const { rows, out } = outOfDate(messages);
  if (!out.size) return messages;
  return messages.flatMap((message, index) => {
    const gone = rows[index].pieces.filter(piece => out.has(piece));
    if (!gone.length) return [message];
    if (isContext(message)) return [];
    return [{ ...message, content: message.content.flatMap(block => {
      const piece = gone.find(item => item.block === block);
      return !piece ? [block] : piece.text === null ? [] : [{ ...block, text: piece.text }];
    }) }];
  });
}

/** For each message the part of it that goes out, from 0 to 1. */
export function shareSent(messages) {
  const { rows, out } = outOfDate(messages), sum = pieces => pieces.reduce((total, piece) => total + piece.goes, 0);
  return rows.map(({ pieces, stays }) => 1 - sum(pieces.filter(piece => out.has(piece))) / Math.max(1, stays + sum(pieces)));
}

/** Before the other modules that change the messages of a request: they then work with what is really sent. */
export function installSupersededContext(ctx) {
  ctx.on('llm/stream', (payload, next) => {
    const messages = withoutSuperseded(payload.messages);
    return messages === payload.messages ? next() : ctx.llm.stream({ ...payload, messages });
  });
}
