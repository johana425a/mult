/** One conversation in the form that a provider's own service takes (ADR 0100).
 *
 * The conversation comes in as Chat Completions, which the Host writes for
 * every model. What the model accepts comes with the connection plan of the
 * backend (integration/model_connection.py); no model name is judged here.
 */
import { createHash } from 'node:crypto';

const RULES = ['system', 'developer'];
const EMPTY = '(empty)';
const MESSAGE_KEYS = ['role', 'content', 'tool_calls', 'tool_call_id', 'name', 'reasoning_content', 'extra_content'];

/** The messages without what services answer with an error. */
export function cleanMessages(messages) {
  return messages.map(message => {
    const clean = Object.fromEntries(MESSAGE_KEYS.filter(key => key in message).map(key => [key, message[key]]));
    // Most services know only `system`, and one lost a `developer` message without a word (ADR 0084).
    if (clean.role === 'developer') clean.role = 'system';
    const nothing = clean.role === 'assistant' && clean.tool_calls?.length ? null : EMPTY;
    if (clean.content === '') clean.content = nothing;
    else if (Array.isArray(clean.content)) {
      const parts = clean.content.filter(part => !(['text', 'input_text', 'output_text'].includes(part?.type) && !part.text));
      if (parts.length !== clean.content.length) clean.content = parts.length ? parts : nothing;
    }
    if (clean.role === 'assistant' && !('content' in clean)) clean.content = null;
    return clean;
  });
}

/** Which rules hold: the learner's question is read with more care than the result of a tool (ADR 0093). */
function stepOf(shape, messages, body) {
  if (!body.tools?.length) return shape.steps.plain;
  const roles = messages.map(message => message.role).filter(role => !RULES.includes(role));
  const question = roles.at(-1) === 'user' && roles.at(-2) !== 'tool' && [undefined, null, 'auto'].includes(body.tool_choice);
  return question ? shape.steps.question : shape.steps.tools;
}

function settingsOf(shape, messages, body, longest) {
  const step = stepOf(shape, messages, body);
  const settings = structuredClone(step.body);
  if (step.output) {
    const { field, room, limit } = step.output;
    settings[field] = Math.max(1, longest, Math.min(longest + room, limit ?? Infinity));
  }
  if (step.temperature) settings.temperature = body.temperature ?? 0.7;
  delete settings.tool_choice;
  return { settings, extras: step.extras };
}

/** `{ path, request, extras }` for one call. `kept` gives back the thoughts of the answer being written. */
export function providerRequest(shape, body, longest, kept = messages => messages) {
  const messages = cleanMessages(body.messages);
  const { settings, extras } = settingsOf(shape, messages, body, longest);
  const history = kept(messages);
  return shape.protocol === 'responses'
    ? { path: '/responses', extras, request: responsesRequest(shape, history, body, settings) }
    : { path: '/chat/completions', extras, request: chatRequest(shape, history, body, settings) };
}

function chatRequest(shape, messages, body, settings) {
  let tools = body.tools?.length ? body.tools : undefined;
  messages = messages.map(({ thoughts, ...message }) => message);
  if (shape.short_tool_ids) messages = withShortToolIds(messages);
  if (shape.cache_marks) ({ messages, tools } = withCacheMarks(messages, tools));
  return { model: shape.model, messages, ...settings,
    ...(tools ? { tools, tool_choice: body.tool_choice || 'auto' } : {}),
    ...Object.fromEntries(['response_format', 'stop', 'parallel_tool_calls'].filter(key => body[key] != null).map(key => [key, body[key]])),
    stream: true, ...(shape.usage_option ? { stream_options: { include_usage: true } } : {}) };
}

/** Mistral takes tool ids of nine letters and digits only. */
function withShortToolIds(messages) {
  const short = id => typeof id !== 'string' || /^[A-Za-z0-9]{9}$/.test(id) ? id : createHash('sha256').update(id).digest('hex').slice(0, 9);
  return messages.map(message => ({ ...message,
    ...(message.tool_calls ? { tool_calls: message.tool_calls.map(call => ({ ...call, id: short(call.id) })) } : {}),
    ...(message.tool_call_id ? { tool_call_id: short(message.tool_call_id) } : {}) }));
}

function withCacheMarks(messages, tools) {
  const cache_control = { type: 'ephemeral' };
  const mark = message => message.content === EMPTY ? message : typeof message.content === 'string'
    ? { ...message, content: [{ type: 'text', text: message.content, cache_control }] }
    : message.content?.length ? { ...message, content: [...message.content.slice(0, -1), { ...message.content.at(-1), cache_control }] } : message;
  messages = [...messages];
  let left = 4;
  if (messages[0]?.role === 'system') { messages[0] = mark(messages[0]); left -= 1; }
  if (messages.length >= 2) { messages[messages.length - 1] = mark(messages.at(-1)); left -= 1; }
  if (tools) {
    const last = tools.length - 1;
    const places = tools.length <= 5 ? [last] : tools.map((_, index) => index).filter(index => (last - index) % 5 === 0).reverse();
    tools = tools.map((tool, index) => places.slice(0, left).includes(index) ? { ...tool, cache_control } : tool);
  }
  return { messages, tools };
}

const plainText = content => typeof content === 'string' ? content
  : (Array.isArray(content) ? content : []).map(part => part?.text).filter(text => typeof text === 'string' && text).join('\n');

function responsesRequest(shape, messages, body, settings) {
  const rules = [], input = [];
  messages.forEach((message, index) => {
    if (RULES.includes(message.role)) {
      const text = plainText(message.content);
      // Every rule in front of the conversation is an instruction. A later notice keeps its place.
      if (text && input.length) input.push({ role: 'developer', content: [{ type: 'input_text', text }] });
      else if (text) rules.push(text);
    } else if (message.role === 'user') input.push({ role: 'user', content: userParts(message.content) });
    else if (message.role === 'assistant') {
      if (message.thoughts?.length) { input.push(...message.thoughts); return; }
      const text = typeof message.content === 'string' ? message.content : '';
      if (text) input.push({ type: 'message', role: 'assistant', content: [{ type: 'output_text', text }], status: 'completed', id: `msg_${index}` });
      (message.tool_calls ?? []).forEach((call, place) => {
        const [callId, itemId] = splitCallId(call.id);
        // OpenAI refuses two items with one id, and another model's calls bring none.
        const own = place ? `${index}_${place}` : index;
        input.push({ type: 'function_call', id: itemId || `fc_${own}`, call_id: callId || `call_${own}`,
          name: call.function?.name, arguments: call.function?.arguments || '{}' });
      });
    } else if (message.role === 'tool') {
      input.push({ type: 'function_call_output', call_id: splitCallId(message.tool_call_id)[0],
        output: typeof message.content === 'string' ? message.content : JSON.stringify(message.content) });
    }
  });
  const text = rules.join('\n\n');
  // Some models read `instructions` behind the input and never keep them (ADR 0107).
  if (text && shape.rules_in_input) input.unshift({ role: 'developer', content: [{ type: 'input_text', text }] });
  const request = { model: shape.model, instructions: shape.rules_in_input ? null : text || null, input, ...settings, stream: true };
  if (body.tools?.length) {
    request.tools = body.tools.map(tool => tool.type === 'function' ? tool.function : tool).filter(tool => tool?.name)
      .map(tool => ({ type: 'function', name: tool.name, description: tool.description || '', parameters: tool.parameters ?? {} }));
    request.tool_choice = responsesToolChoice(body.tool_choice) || 'auto';
  }
  if (body.parallel_tool_calls != null) request.parallel_tool_calls = body.parallel_tool_calls;
  if (body.response_format) {
    request.text = { format: { type: body.response_format.type, ...body.response_format.json_schema } };
    // The service refuses this form unless the input itself says JSON (ADR 0057).
    if (body.response_format.type === 'json_object')
      request.input = [{ role: 'developer', content: [{ type: 'input_text', text: 'Answer with one JSON object.' }] }, ...input];
  }
  return request;
}

function userParts(content) {
  if (typeof content === 'string') return [{ type: 'input_text', text: content }];
  const parts = (Array.isArray(content) ? content : []).flatMap(part =>
    part?.type === 'text' ? [{ type: 'input_text', text: part.text ?? '' }]
      : part?.type === 'image_url' && part.image_url?.url ? [{ type: 'input_image', image_url: part.image_url.url, detail: 'auto' }] : []);
  return parts.length ? parts : [{ type: 'input_text', text: '' }];
}

function responsesToolChoice(choice) {
  if (choice?.type !== 'function' || choice.name) return choice;
  return choice.function?.name ? { type: 'function', name: choice.function.name } : choice;
}

/** Tool ids carry both ids of OpenAI: `call_id|item_id`. */
export function splitCallId(id) {
  if (typeof id !== 'string' || !id) return ['call_0', null];
  const cut = id.indexOf('|');
  return cut < 0 ? [id, null] : [id.slice(0, cut), id.slice(cut + 1) || null];
}
