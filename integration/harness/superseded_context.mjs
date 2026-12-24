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
/** Characters. Less than this is not worth another reading. */
const LEAST = 3000;
/** How many characters are read again for each one that goes. It then stays away from all later requests, and a
 * learner who thinks for a while pays the full price for everything, because the provider has forgotten the beginning. */
const WORTH = 2;
/** About what a picture weighs beside text. */
const PICTURE = 4000;

/** Keep provenance with the SDK message, outside the provider's text and images. */
export function questionSource({ task_context: task, recovery, text }) {
  const interaction = task?.interaction;
  const runtime = typeof interaction?.runtime_context === 'string' && Boolean(interaction.runtime_context);
  const source = { kind: 'user', runtime };
  if (task?.task_id) source.taskId = task.task_id;
  if (source.taskId && Number.isSafeInteger(recovery?.start) && Number.isSafeInteger(recovery.prompt)
      && recovery.start > 0 && recovery.prompt > recovery.start && recovery.prompt < text.length) {
    source.recovery = recovery;
  }
  const offset = source.recovery?.prompt ?? 0;
  const span = interaction?.lesson_range;
  if (span && span.length === text.length - offset && Number.isSafeInteger(span.start)
      && Number.isSafeInteger(span.end) && span.start >= 0 && span.end <= span.length) {
    source.lesson = { start: span.start + offset, end: span.end + offset, length: text.length };
  }
  return source;
}

/** Never search a question for a heading. Even a verbatim quotation belongs to the learner (ADR 0121). */
export function withoutLessonState(text, span) {
  if (!span || text.length !== span.length) return text;
  const { start, end } = span, header = '\n\n' + LESSON_STATE;
  if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 0 || end > text.length
      || end <= start + header.length) return text;
  const state = text.slice(start, end);
  if (!state.startsWith(header) && !state.startsWith('\n\n' + header)) return text;
  const words = text.slice(0, start) + text.slice(end);
  return words.trim() ? words : text;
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
    if (!index && message.source?.runtime && content.length > 1 && block.text.endsWith(BEFORE_QUESTION)) {
      return [{ name: block.text, block, text: null }];
    }
    if (index !== (message.source?.runtime ? 1 : 0)) return [];
    const text = withoutLessonState(block.text, message.source?.lesson);
    return text === block.text ? [] : [{ name: 'lesson', block, text, task: message.source.taskId }];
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
      // A retry carries a spare copy, not a new observation of the lesson.
      if (piece.task && piece.task === before?.task) {
        piece.period = before;
        piece.spare = true;
        before.turn = turn;
      } else {
        if (before) before.until = Math.max(from, before.turn + 1);
        piece.period = { turn, until: Infinity, task: piece.task };
        latest.set(piece.name, piece.period);
      }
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
        // All copies share one decision, even across a long tool result.
        // Counting the saved copy as a second gain would distort the threshold.
        if (piece.spare || out.has(piece.period)) continue;
        if (piece.period.until > turn) { stays += piece.goes; continue; }
        found.push(piece.period); goes += piece.goes;
      }
      if (goes >= LEAST && goes * WORTH - stays > gain) { gain = goes * WORTH - stays; count = found.length; }
    }
    for (const period of found.slice(0, count)) out.add(period);
  }
  return { rows, out };
}

/** Keep one slot per event while measuring the part of each message that goes out. */
function projected(messages) {
  const { rows, out } = outOfDate(messages);
  if (!out.size) return messages;
  return messages.map((message, index) => {
    const gone = rows[index].pieces.filter(piece => out.has(piece.period));
    if (!gone.length) return message;
    if (isContext(message)) return null;
    const source = { ...message.source };
    if (gone.some(piece => piece.text === null)) source.runtime = false;
    if (gone.some(piece => piece.name === 'lesson')) delete source.lesson;
    return { ...message, source, content: message.content.flatMap(block => {
      const piece = gone.find(item => item.block === block);
      return !piece ? [block] : piece.text === null ? [] : [{ ...block, text: piece.text }];
    }) };
  });
}

/** The same messages when nothing in them is out of date. */
export function withoutSuperseded(messages) {
  const sent = projected(messages);
  return sent === messages ? messages : sent.filter(Boolean);
}

/** After any refusal or compaction, compare only the complete text still in this
 * request. The first available copy stays, even if it is itself a retry (ADR 0123). */
export function withoutRepeatedTasks(messages) {
  if (!messages.some(message => message?.source?.recovery)) return messages;
  const read = new Map();
  let result = messages;
  messages.forEach((message, index) => {
    if (!message?.source?.taskId || !isQuestion(message)) return;
    const { taskId, runtime, recovery } = message.source;
    const at = runtime ? 1 : 0, block = message.content[at];
    if (block?.type !== 'text') return;
    const prompt = block.text.slice(recovery?.prompt ?? 0);
    if (!recovery || !prompt || read.get(taskId) !== prompt) {
      read.set(taskId, prompt);
      return;
    }
    const source = { ...message.source };
    delete source.recovery;
    delete source.lesson;
    delete source.taskId;
    const content = message.content.slice();
    content[at] = { ...block, text: block.text.slice(0, recovery.start) };
    if (result === messages) result = messages.slice();
    result[index] = { ...message, source, content };
  });
  return result;
}

/** For each message the part of it that goes out, from 0 to 1. */
export function shareSent(messages) {
  const weight = message => message.content.reduce((sum, block) => sum + weightOf(block), 0);
  return withoutRepeatedTasks(projected(messages)).map((message, index) => !message ? 0
    : message === messages[index] ? 1 : weight(message) / Math.max(1, weight(messages[index])));
}

/** Before the other modules that change the messages of a request: they then work with what is really sent. */
export function installSupersededContext(ctx) {
  ctx.on('llm/stream', (payload, next) => {
    const messages = withoutSuperseded(payload.messages);
    return messages === payload.messages ? next() : ctx.llm.stream({ ...payload, messages });
  });
}
