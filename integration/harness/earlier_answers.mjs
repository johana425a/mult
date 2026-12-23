/**
 * The earlier answers of a conversation, as the model that is asked now can
 * take them (ADR 0093).
 *
 * What a model thought is no part of what it said. The library gives a model its
 * thoughts back in a field of their own, but it writes those of another model
 * into the answer, as text. Every turn has a connection of its own, under a name
 * of its own, so all earlier answers looked like those of another model: with
 * the second question the model read its thoughts as something that it had told
 * the learner. Now they go back as thoughts to the model that had them, and to
 * no other.
 *
 * Each service also has names of its own for the calls of tools. Kimi writes
 * `functions.read:0` and begins again with every answer. Claude refuses the
 * colon and a name that comes twice, OpenAI a long one.
 */
const NATIVE = ['deepseek-account', 'deepseek-official'];
/** What every service takes. */
const LONGEST_ID = 40, REFUSED = /[^a-zA-Z0-9_-]/g;
/** DeepSeek refuses a conversation in which one of the answers has no thought, and it often calls a tool without one. */
const NO_THOUGHT = { type: 'reasoning', text: ' ' };
const isAnswer = message => message.role === 'assistant' && message.source?.kind === 'model';
const thinks = block => block.type === 'reasoning', calls = block => block.type === 'tool-call';
/** Some routes put the maker in front of the name. */
const nameOf = model => String(model).split('/').at(-1);

/** The answer with `thought` in place of the thoughts that it has, or with none. */
function withThought(message, thought) {
  const { replayState: _written, ...source } = message.source, given = message.content.filter(thinks);
  if (thought ? given.length === 1 && given[0].text === thought.text : !given.length) return message;
  return { ...message, source, content: [...(thought ? [thought] : []), ...message.content.filter(block => !thinks(block))] };
}

/** The answer as one of this connection, when the same model wrote it. */
function reconnected(message, { provider, model }, name) {
  const { source } = message, { response, blocks } = source.replayState ?? {};
  if (response?.kind !== 'pi-ai' || blocks?.length !== message.content.length || nameOf(response.responseModel ?? source.model) !== nameOf(name)) return null;
  return { ...message, source: { ...source, provider, model, replayState: { ...source.replayState, response: { ...response, provider, model } } } };
}

const plainId = id => id.replace(REFUSED, '_');

/** New names for the calls of the answers in `foreign`, and for the results that follow them. */
function withCallIds(messages, foreign) {
  const taken = new Set(messages.filter(message => isAnswer(message) && !foreign.has(message)).flatMap(message => message.content.filter(calls).flatMap(call => [call.id, plainId(call.id)])));
  let now = new Map();
  /** OpenAI's Responses names have a second part, which means nothing to others. */
  function rename(id) {
    const plain = plainId(id.split('|')[0]).slice(0, LONGEST_ID) || 'call';
    let name = plain;
    for (let count = 2; taken.has(name); count += 1) name = `${plain.slice(0, LONGEST_ID - 1 - String(count).length)}_${count}`;
    taken.add(name); now.set(id, name);
    return name;
  }
  return messages.map(message => {
    if (message.role === 'tool' && now.has(message.toolCallId)) return now.get(message.toolCallId) === message.toolCallId ? message : { ...message, toolCallId: now.get(message.toolCallId) };
    if (message.role !== 'assistant') return message;
    now = new Map();
    if (!foreign.has(message)) return message;
    const content = message.content.map(block => { if (!calls(block)) return block; const id = rename(block.id); return id === block.id ? block : { ...block, id }; });
    return content.every((block, index) => block === message.content[index]) ? message : { ...message, content };
  });
}

/**
 * The same messages when there is nothing to change, as when they have been
 * through here before. `name` is the model behind the connection.
 */
export function forModel({ messages, reasoningEffort, ...route }, name) {
  const native = NATIVE.includes(route.provider), missing = native && reasoningEffort !== 'off' ? NO_THOUGHT : null, foreign = new Set();
  const answers = messages.map(message => {
    if (!isAnswer(message)) return message;
    const { provider } = message.source;
    const own = provider === route.provider || native && NATIVE.includes(provider) ? message : !native && reconnected(message, route, name);
    const answer = own && (!missing || own.content.some(thinks)) ? own : withThought(message, missing);
    // A model knows its own names. Only the second part of OpenAI's belongs to one connection.
    if (!own || own !== message && own.content.some(block => calls(block) && block.id.includes('|'))) foreign.add(answer);
    return answer;
  }).filter(message => !isAnswer(message) || message.content.length);
  const result = foreign.size ? withCallIds(answers, foreign) : answers;
  return result.length === messages.length && result.every((message, index) => message === messages[index]) ? messages : result;
}

/** @param modelOf - payload => the model behind the request, `{ provider, model }`. */
export function installEarlierAnswers(ctx, { modelOf }) {
  ctx.on('llm/stream', (payload, next) => {
    const messages = forModel(payload, modelOf(payload).model);
    return messages === payload.messages ? next() : ctx.llm.stream({ ...payload, messages });
  });
}
