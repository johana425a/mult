/**
 * What a provider refused once does not end the conversation (ADR 0101).
 *
 * A model reads the whole conversation with every question. When its service
 * declines one part, a question about a toxin or a page that a tool read, it
 * declines every later question of the conversation too. So a declined request is
 * asked again without the parts that this model has not read yet, and then with
 * the current question alone. What was in the way stays out of the later requests
 * to this model, and a note tells the model so. The session keeps every message,
 * and another model gets all of them.
 *
 * The same goes for a refusal that gives no reason we know, as relays write them
 * ("bad response status code 400"). It is asked once more as it was, because a relay
 * may have sent it to another service. A long conversation then first goes without
 * its older half, because it is most likely too long. When the question alone is
 * refused too, the conversation is not the reason, and nothing is left out later.
 */
import { createUserMessage } from '@deepseek-ai/dsh-llm';
import { SEED } from './conversation_seed.mjs';
import { isDeclined, libraryFailure } from './model_failures.mjs';

/** From this many characters on, an unexplained refusal may mean that the conversation is too long. */
const LONG = 40_000;
const LEFT_OUT = '[Part of the earlier conversation is left out here, because the model service refused it. '
  + 'If the learner refers to it, say that you cannot see that part and ask for what you need in other words. Do not guess what it said.]';
const WITHHELD = '[The model service refused this result, so you did not get it. Do not guess what it says: '
  + 'tell the learner that this model could not read it, and that another model may.]';

const textOf = message => (message.content ?? []).filter(block => block.type === 'text').map(block => block.text).join('\n');
export const isQuestion = message => message.role === 'user' && (message.source?.kind ?? 'user') === 'user';
const isNote = message => message.role === 'user' && !isQuestion(message);
export const isContext = message => message.source?.kind === 'runtime-context';
export const isAnswer = message => message.role === 'assistant';
const ids = messages => messages.map(message => message.id);
const isUnexplained = failure => libraryFailure(failure).code === 'model_request_rejected';
const read = ({ left = [], withheld = [], unquoted = false } = {}) => ({ left: new Set(left), withheld: new Set(withheld), unquoted });

/** Where each turn begins: at its question, or at the notes of the loop before it. */
export function turnStarts(messages) {
  const starts = [];
  messages.forEach((message, index) => {
    if (!isQuestion(message)) return;
    while (index > 0 && isNote(messages[index - 1])) index -= 1;
    starts.push(index);
  });
  return starts;
}

/** Each question with the notes of the loop before it and everything up to the next question. */
const turnsOf = messages => turnStarts(messages).map((start, place, starts) => messages.slice(start, starts[place + 1]));

/** The conversation is also quoted: what the learner asked for, one numbered line each in the context (ADR 0031), and
 * all of it in the first question of a session that takes over from another one. */
function withoutQuotes(message, said) {
  const quoted = line => said.includes(/^\d+\. (.+)$/.exec(line)?.[1] ?? '\n\n');
  const clean = isContext(message) ? text => text.split('\n').filter(line => !quoted(line)).join('\n')
    : isQuestion(message) ? text => text.replace(SEED, LEFT_OUT) : null;
  return clean ? { ...message, content: message.content.map(block => block.type === 'text' ? { ...block, text: clean(block.text) } : block) } : message;
}

/** The messages without what is out; the question that is being answered always stays. */
export function reduced(messages, out) {
  const current = new Set(turnsOf(messages).at(-1) ?? messages);
  const gone = messages.filter(message => out.left.has(message.id) && !current.has(message));
  if (!gone.length && !out.withheld.size && !out.unquoted) return messages;
  const said = gone.filter(isQuestion).map(textOf).join('\n');
  return messages.flatMap(message => {
    if (gone.includes(message)) return message === gone[0] ? [createUserMessage({ content: [{ type: 'text', text: LEFT_OUT }], source: { kind: 'runtime-context' } })] : [];
    if (out.withheld.has(message.id)) return [{ ...message, content: [{ type: 'text', text: WITHHELD }] }];
    return [out.unquoted ? withoutQuotes(message, said) : message];
  });
}

const sizeOf = messages => JSON.stringify(messages.map(message => message.content)).length;
const unchanged = messages => messages;

/** The older half of a long conversation, in whole turns; nothing of a short one. */
function olderHalf(turns, messages, project) {
  const projected = project(messages);
  if (sizeOf(projected) < LONG) return [];
  const sent = projected === messages ? null : new Map(projected.map(message => [message.id, message]));
  const sizes = turns.map(turn => sizeOf(sent ? turn.map(message => sent.get(message.id) ?? message) : turn));
  const half = sizes.reduce((sum, size) => sum + size, 0) / 2;
  let gone = 0, count = 0;
  while (gone < half) gone += sizes[count++];
  return turns.slice(0, count).flat();
}

/** What to leave out next, the least first. An answer in the conversation shows that the model read all that was before it. */
export function narrower(messages, out, unexplained = false, project = unchanged) {
  const turns = turnsOf(messages), current = turns.pop() ?? messages;
  const earlier = messages.slice(0, messages.indexOf(current[0])).filter(message => !['system', 'developer'].includes(message.role));
  // Each context replaces the ones before it, so only the newest one counts.
  const context = current.some(isContext) ? null : earlier.findLast(isContext);
  const known = turns.filter(turn => !out.left.has(turn.find(isQuestion).id));
  const lastAnswer = current.findLastIndex(isAnswer);
  const unread = known.filter(turn => !turn.some(isAnswer) || lastAnswer < 0 && turn === known.at(-1)).flat();
  const withheld = new Set([...out.withheld, ...ids(current.slice(lastAnswer + 1).filter(message => message.role === 'tool'))]);
  const without = parts => new Set([...out.left, ...ids(parts.filter(message => message !== context))]);
  const visible = step => project(reduced(messages, step));
  const older = unexplained ? olderHalf(known, reduced(messages, out), project) : [];
  const steps = [{ ...out, left: without(older) }, { left: without([...older, ...unread]), withheld, unquoted: out.unquoted }, { left: without(earlier), withheld, unquoted: true }];
  const words = step => JSON.stringify(visible(step).map(message => message.content)), asked = new Set([words(out)]);
  return steps.filter(step => { const asks = words(step); return !asked.has(asks) && asked.add(asks); });
}

/**
 * @param modelOf - payload => a name for the model behind the request.
 * @param saved - session id => what this module keeps there from one start of the Host to the next, or undefined.
 * @param save - (session id, value) => a promise.
 * @param project - omit only copies that are still present in this attempt.
 */
export function installDeclinedHistory(ctx, { modelOf, saved, save, project = unchanged }) {
  const own = new WeakSet();
  /** The signal of a turn -> the request that it is making, with all its attempts. */
  const requests = new WeakMap();
  // Without this note the next question only costs a request more, so a full disk must not end the answer.
  const remember = (id, { model }, { left, withheld, unquoted }) => save(id, { ...saved(id),
    [model]: { left: [...left], withheld: [...withheld], unquoted } }).catch(() => {});
  function ask(payload, messages) {
    const request = { ...payload, messages };
    own.add(request);
    return ctx.llm.stream(request);
  }
  ctx.on('llm/stream', (payload, next) => !payload.sessionId || !payload.signal || payload.purpose || own.has(payload) ? next() : (async function* () {
    const { sessionId, signal } = payload, model = modelOf(payload);
    const request = requests.get(signal) ?? { model, out: read(saved(sessionId)?.[model]), step: null, steps: null, refusal: null, spoken: false };
    request.messages = payload.messages; requests.set(signal, request);
    // A retry still needs the original question if the earlier copy was left out.
    const messages = project(reduced(payload.messages, request.step ?? request.out));
    for await (const chunk of messages === payload.messages ? next() : ask(payload, messages)) {
      if (chunk.type === 'text-delta') request.spoken = true;
      const failure = chunk.type === 'finish' && chunk.reason.kind === 'error' ? chunk.reason.failure : null;
      // A shorter conversation that is refused for its form is no news for the learner.
      yield failure && request.refusal && isUnexplained(failure)
        ? { ...chunk, reason: { ...chunk.reason, failure: request.refusal } } : chunk;
      if (chunk.type !== 'finish' || ['error', 'aborted'].includes(chunk.reason.kind)) continue;
      requests.delete(signal);
      if (request.step && request.step !== request.out) await remember(sessionId, request, request.step);
    }
  })());
  ctx.on('agent/request-error', async ({ agent, failure, signal }, next) => {
    const request = requests.get(signal);
    const declined = isDeclined(failure.message);
    if (!request || request.spoken || signal.aborted || !declined && !isUnexplained(failure)) return next();
    request.refusal ??= failure;
    request.steps ??= [...declined ? [] : [request.out], ...narrower(request.messages, request.out, !declined, project)];
    if (request.steps.length) { request.step = request.steps.shift(); return { kind: 'retry' }; }
    if (!declined) return next();
    // The question itself is in the way, so the later ones do without it.
    const question = turnsOf(request.messages).at(-1) ?? [];
    await remember(agent.id, request, { ...request.out, left: new Set([...request.out.left, ...ids(question)]) });
    return next();
  });
}
