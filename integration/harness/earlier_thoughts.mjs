/**
 * What a model thought is no part of what it said (ADR 0093).
 *
 * The library gives a model its thoughts back in a field of their own, but it
 * writes those of another model into the answer, as text. Every turn has a
 * connection of its own, under a name of its own, so all earlier answers looked
 * like those of another model: with the second question the model read its
 * thoughts as something that it had told the learner. Now they go back as
 * thoughts to the model that had them, and to no other.
 */
const NATIVE = ['deepseek-account', 'deepseek-official'];
const isAnswer = message => message.role === 'assistant' && message.source?.kind === 'model';
const thinks = block => block.type === 'reasoning';
/** Some routes put the maker in front of the name. */
const nameOf = model => String(model).split('/').at(-1);

function withoutThoughts(message) {
  const { replayState: _written, ...source } = message.source, content = message.content.filter(block => !thinks(block));
  return content.length === message.content.length ? message : { ...message, source, content };
}

/** The answer as one of this connection, when the same model wrote it. */
function reconnected(message, { provider, model }, name) {
  const { source } = message, { response, blocks } = source.replayState ?? {};
  if (response?.kind !== 'pi-ai' || blocks?.length !== message.content.length || nameOf(response.responseModel ?? source.model) !== nameOf(name)) return null;
  return { ...message, source: { ...source, provider, model, replayState: { ...source.replayState, response: { ...response, provider, model } } } };
}

/** DeepSeek refuses a conversation in which one of the answers has no thought, and it often calls a tool without one. */
function withThought(message) {
  if (message.content.some(thinks)) return message;
  const { replayState: _written, ...source } = message.source;
  return { ...message, source, content: [{ type: 'reasoning', text: ' ' }, ...message.content] };
}

/** The same messages when there is nothing to change. `name` is the model behind the connection. */
export function thoughtsApart({ messages, reasoningEffort, ...route }, name) {
  const native = NATIVE.includes(route.provider);
  const apart = messages.map(message => {
    if (!isAnswer(message)) return message;
    const own = message.source.provider === route.provider ? message : !native && reconnected(message, route, name) || withoutThoughts(message);
    return native && reasoningEffort !== 'off' ? withThought(own) : own;
  }).filter(message => !isAnswer(message) || message.content.length);
  return apart.length === messages.length && apart.every((message, index) => message === messages[index]) ? messages : apart;
}

/** @param modelOf - payload => the model behind the request, `{ provider, model }`. */
export function installEarlierThoughts(ctx, { modelOf }) {
  ctx.on('llm/stream', (payload, next) => {
    const messages = thoughtsApart(payload, modelOf(payload).model);
    return messages === payload.messages ? next() : ctx.llm.stream({ ...payload, messages });
  });
}
