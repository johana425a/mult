/** OpenAI wire conversion with strict image admission through the official attachment service. */
import { randomUUID } from 'node:crypto';
import { createUserMessage } from '@deepseek-ai/dsh-llm';
import Ajv from 'ajv';
import Ajv2020 from 'ajv/dist/2020.js';
import Ajv2019 from 'ajv/dist/2019.js';
import addFormats from 'ajv-formats';
import { libraryFailure, UNREACHABLE } from './model_failures.mjs';

function invalid(message) { return Object.assign(new Error(message), { status: 400, code: 'INVALID_REQUEST' }); }
function responseValidation(format) {
  if (!format || format.type === 'text') return {};
  if (format.type === 'json_object') return { system: 'Return a single valid JSON object, without Markdown fences or text outside JSON.', responseValidator: value => value !== null && typeof value === 'object' && !Array.isArray(value) };
  if (format.type !== 'json_schema' || !format.json_schema?.schema) throw invalid('Unsupported response_format');
  const schema = format.json_schema.schema;
  const Constructor = String(schema.$schema ?? '').includes('2020-12') ? Ajv2020 : String(schema.$schema ?? '').includes('2019-09') ? Ajv2019 : Ajv;
  const validator = new Constructor({ strict: false, logger: false, allErrors: false, validateFormats: true });
  addFormats(validator);
  let validate; try { validate = validator.compile(schema); } catch { throw invalid('JSON response schema cannot be validated'); }
  return { system: 'Return only valid JSON satisfying this JSON Schema. Do not use Markdown fences or add prose outside JSON. Schema:\n' + JSON.stringify(schema), responseValidator: value => Boolean(validate(value)) };
}

export async function convertRequest(body, ctx) {
  if (!Array.isArray(body.messages) || !body.messages.length || body.messages.length > 200) throw Object.assign(new Error('messages must be a nonempty array'), { status: 400 });
  const messages = [];
  for (const input of body.messages) {
    if (!['system', 'developer', 'user', 'assistant', 'tool'].includes(input.role)) throw Object.assign(new Error('Unsupported message role'), { status: 400 });
    const content = [];
    const parts = typeof input.content === 'string' ? [{ type: 'text', text: input.content }] : Array.isArray(input.content) ? input.content : [];
    for (const part of parts) {
      if (part.type === 'text' && typeof part.text === 'string') {
        // Upstream #6108. Project only the request copy and keep empty tool
        // results paired to their calls. Whitespace is still meaningful text.
        if (part.text.length || !['assistant', 'user'].includes(input.role)) content.push({ type: 'text', text: part.text });
      }
      else if (part.type === 'image_url' && input.role === 'user') {
        const image = /^data:(image\/(?:png|jpeg|webp|gif));base64,([A-Za-z0-9+/=\r\n]+)$/.exec(part.image_url?.url ?? '');
        if (!image) throw Object.assign(new Error('Only inline data images are accepted by the local gateway'), { status: 400 });
        const data = Buffer.from(image[2], 'base64');
        const attachment = await ctx.attachments.saveImage({ data, mediaType: image[1] });
        content.push({ type: 'image', attachment });
      } else throw Object.assign(new Error('Unsupported content block'), { status: 400 });
    }
    if (input.role === 'user') {
      if (content.length) messages.push(createUserMessage({ content, source: { kind: 'user' } }));
    }
    else if (input.role === 'tool') {
      if (typeof input.tool_call_id !== 'string' || !input.tool_call_id) throw invalid('Tool result needs tool_call_id');
      messages.push({ role: 'tool', id: randomUUID(), toolCallId: input.tool_call_id, isError: false, content, source: { kind: 'tool', callId: input.tool_call_id } });
    }
    else if (input.role === 'assistant') {
      const calls = input.tool_calls ?? [];
      if (!Array.isArray(calls)) throw invalid('Invalid tool call history');
      // Preserve the provider's separate reasoning channel on a tool round-trip.
      if (typeof input.reasoning_content === 'string' && input.reasoning_content) {
        content.unshift({ type: 'reasoning', text: input.reasoning_content });
      }
      for (const call of calls) {
        if (!call?.id || !call.function?.name) throw invalid('Tool history needs a call id and name');
        const args = call.function.arguments;
        if (typeof args !== 'string' && (!args || typeof args !== 'object' || Array.isArray(args))) throw invalid('Invalid tool arguments');
        content.push({ type: 'tool-call', id: call.id, name: call.function.name, arguments: typeof args === 'string' ? args : JSON.stringify(args) });
      }
      if (content.length) messages.push({ role: 'assistant', id: randomUUID(), content, source: { kind: 'model', provider: body.provider, model: body.model } });
    }
    else messages.push({ role: input.role, id: randomUUID(), content, source: { kind: input.role === 'system' ? 'system-prompt' : 'user' } });
  }
  if (!messages.length) throw invalid('No nonempty messages');
  let tools = (body.tools ?? []).map(tool => {
    if (tool.type !== 'function' || !tool.function?.name) throw Object.assign(new Error('Unsupported tool declaration'), { status: 400 });
    return { name: tool.function.name, description: tool.function.description ?? '', parameters: tool.function.parameters ?? { type: 'object', properties: {} } };
  });
  const toolChoice = body.tool_choice ?? 'auto';
  let toolInstruction = '';
  if (toolChoice === 'none') tools = [];
  else if (toolChoice === 'required') { if (!tools.length) throw invalid('Required tool choice needs tools'); toolInstruction = 'You must call at least one provided tool in this response.'; }
  else if (typeof toolChoice === 'object' && toolChoice?.type === 'function' && typeof toolChoice.function?.name === 'string') {
    tools = tools.filter(tool => tool.name === toolChoice.function.name);
    if (!tools.length) throw invalid('Named tool choice is not declared');
    toolInstruction = 'You must call the provided tool named ' + toolChoice.function.name + ' in this response.';
  } else if (toolChoice !== 'auto') throw invalid('Unsupported tool_choice');
  if (body.top_p !== undefined && body.top_p !== 1) throw invalid('top_p is not supported by this Harness route');
  if (body.n !== undefined && body.n !== 1) throw invalid('Only one completion is supported');
  const response = responseValidation(body.response_format);
  const reasoningEffort = body.thinking?.type === 'disabled' || body.reasoning_effort === 'none' ? 'off' : body.reasoning_effort;
  if (reasoningEffort !== undefined && !['off', 'low', 'high', 'max'].includes(reasoningEffort)) throw invalid('Unsupported reasoning_effort');
  return { messages, tools, ...response, system: [response.system, toolInstruction].filter(Boolean).join('\n\n') || undefined,
    toolChoice, parallelToolCalls: body.parallel_tool_calls, reasoningEffort, maxTokens: body.max_completion_tokens ?? body.max_tokens, temperature: body.temperature, stop: typeof body.stop === 'string' ? [body.stop] : body.stop };
}

export function failureInfo(failure) {
  const code = failure?.code ?? 'MODEL_CONNECTION_FAILED';
  const messages = {
    ACCOUNT_SIGN_IN_REQUIRED: 'Sign in to DeepSeek on the official page first.', ACCOUNT_TOKEN_INVALID: 'DeepSeek authorization expired. Sign in again.',
    ACCOUNT_QUOTA: 'The DeepSeek account has insufficient quota. Check the official billing page.', QUOTA: 'The API has insufficient quota. Check the provider\'s official console.',
    MISSING_CREDENTIAL: 'Provide your API key through the secure input field.',
    INVALID_TOOL_ARGUMENTS: 'The model returned invalid tool arguments. No tool was run for this call.',
  };
  const { status, message } = libraryFailure(failure);
  return { code, status, message: messages[code] ?? message };
}

/** Compatibility with DeepSeek Harness 7de67a6 and 1966a5e2 at the stream boundary.
 * The pinned adapter can only report MALFORMED_RESPONSE for invalid tool input.
 * Inspect the assembled block, never the partial deltas or the user's history.
 */
export async function* checkedDeepSeekStream(stream, signal) {
  let invalidArguments = false, begun = false;
  for await (const chunk of stream) {
    if (chunk.type === 'block-end' && chunk.block.type === 'tool-call') {
      try {
        const value = JSON.parse(chunk.block.arguments);
        if (!value || typeof value !== 'object' || Array.isArray(value)) invalidArguments = true;
      } catch { invalidArguments = true; }
    }
    if (chunk.type === 'finish') {
      const { kind, failure } = chunk.reason;
      if (signal?.aborted && signal.reason?.code === 'ACCOUNT_SIGN_IN_REQUIRED' && failure?.code !== 'ACCOUNT_TOKEN_INVALID') {
        yield { type: 'finish', reason: { kind: 'error', failure: failureInfo({ code:'ACCOUNT_SIGN_IN_REQUIRED', status:401 }) } };
        return;
      }
      if (invalidArguments && (kind === 'stop' || kind === 'tool-calls' || failure?.code === 'MALFORMED_RESPONSE')) {
        // Do not echo private tool contents in diagnostics or replay the request.
        yield { type: 'finish', reason: { kind: 'error', failure: failureInfo({ code:'INVALID_TOOL_ARGUMENTS' }) } };
        return;
      }
      // The library says no more than this when it could not connect. After the first words the connection only broke.
      if (!begun && failure?.code === 'TRANSPORT' && /transport failed$/.test(failure.message)) {
        yield { ...chunk, reason: { ...chunk.reason, failure: { ...failure, message: UNREACHABLE } } };
        return;
      }
    }
    begun = true;
    yield chunk;
  }
}

/** Translate actual Harness stream events, preserving tool fragments, reasoning and terminal errors. */
export async function openAiResponse(ctx, options, res, streaming) {
  const id = 'chatcmpl-' + randomUUID(); const created = Math.floor(Date.now() / 1000);
  const base = { id, created, model: options.publicModel, object: streaming ? 'chat.completion.chunk' : 'chat.completion' };
  let text = '', reasoning = '', usage, finish, validationFailure;
  const tools = new Map(); const ended = new Set();
  let sent = false;
  const emit = delta => {
    if (!sent) { res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' }); sent = true; }
    res.write('data: ' + JSON.stringify({ ...base, choices: [{ index: 0, delta, finish_reason: null }] }) + '\n\n');
  };
  const { publicModel, responseValidator, toolChoice = 'auto', parallelToolCalls, ...modelOptions } = options;
  const bufferToolCalls = toolChoice !== 'auto' || parallelToolCalls === false;
  function appendTool(index, id, name, part, final = false) {
    const previous = tools.get(index);
    const value = previous ?? { id, type: 'function', function: { name: '', arguments: '' }, index: tools.size };
    const fn = value.function;
    // The official adapter can send only the name at block start. In that
    // case the complete input (including {}) arrives exclusively at block end.
    if (ended.has(index) || id !== value.id || (fn.name && name && name !== fn.name)
        || typeof part !== 'string' || (final && !part.startsWith(fn.arguments))) {
      validationFailure = { code: 'TOOL_STREAM_INVALID', message: 'The tool arguments changed during streaming.' };
      return;
    }
    const suffix = final ? part.slice(fn.arguments.length) : part;
    const newName = !fn.name && name;
    if (newName) fn.name = name;
    fn.arguments += suffix;
    tools.set(index, value);
    if (final) ended.add(index);
    if (streaming && !bufferToolCalls && (!previous || newName || suffix)) {
      emit({ tool_calls: [{ index: value.index, ...(!previous ? { id, type: 'function' } : {}),
        function: { ...(newName ? { name } : {}), arguments: suffix } }] });
    }
  }
  for await (const chunk of ctx.llm.stream(modelOptions)) {
    if (res.destroyed) break;
    if (chunk.type === 'text-delta') { text += chunk.text; if (streaming) emit({ content: chunk.text }); }
    else if (chunk.type === 'reasoning-delta') { reasoning += chunk.text; if (streaming) emit({ reasoning_content: chunk.text }); }
    else if (chunk.type === 'tool-call-delta') {
      appendTool(chunk.index, chunk.id, chunk.name, chunk.argumentsDelta);
    } else if (chunk.type === 'block-end' && chunk.block.type === 'tool-call') {
      appendTool(chunk.index, chunk.block.id, chunk.block.name, chunk.block.arguments, true);
    } else if (chunk.type === 'usage') {
      const prompt = chunk.usage.inputTokens + (chunk.usage.cacheReadTokens ?? 0) + (chunk.usage.cacheWriteTokens ?? 0);
      usage = { prompt_tokens: prompt, completion_tokens: chunk.usage.outputTokens, total_tokens: chunk.usage.totalTokens ?? prompt + chunk.usage.outputTokens };
    }
    else if (chunk.type === 'finish') {
      if (['error', 'aborted'].includes(chunk.reason.kind)) {
        const error = failureInfo(chunk.reason.failure);
        if (sent) res.write('data: ' + JSON.stringify({ error }) + '\n\n'); else { res.writeHead(error.status, { 'Content-Type': 'application/json' }); res.end(JSON.stringify({ error })); }
        if (sent) res.end('data: [DONE]\n\n'); return;
      }
      finish = chunk.reason.kind === 'tool-calls' ? 'tool_calls' : chunk.reason.kind === 'max-tokens' ? 'length' : 'stop';
    }
  }
  if (res.destroyed) return;
  const toolCalls = [...tools.values()].map(({ index, ...call }) => call);
  if (!finish || tools.size !== ended.size || (tools.size && finish === 'length') || (finish === 'tool_calls' && !tools.size)) {
    validationFailure = { code: 'MODEL_STREAM_INCOMPLETE', message: 'The model stopped before completing the response or tool call.' };
  }
  if ((toolChoice === 'none' && toolCalls.length) || (toolChoice === 'required' && !toolCalls.length)
      || (typeof toolChoice === 'object' && (!toolCalls.length || toolCalls.some(call => call.function.name !== toolChoice.function.name)))
      || (parallelToolCalls === false && toolCalls.length > 1)) validationFailure = { code: 'TOOL_CHOICE_NOT_SATISFIED', message: 'The model did not follow the required tool selection. The operation is incomplete.' };
  if (!toolCalls.length && responseValidator) {
    try { if (!responseValidator(JSON.parse(text))) validationFailure = { code: 'STRUCTURED_OUTPUT_INVALID', message: 'The model output does not match the required format. Generation is incomplete.' }; }
    catch { validationFailure = { code: 'STRUCTURED_OUTPUT_INVALID', message: 'The model output does not match the required format. Generation is incomplete.' }; }
  }
  if (validationFailure) {
    if (sent) res.end('data: ' + JSON.stringify({ error: { ...validationFailure, status: 502 } }) + '\n\ndata: [DONE]\n\n');
    else { res.writeHead(502, { 'Content-Type': 'application/json' }); res.end(JSON.stringify({ error: validationFailure })); }
    return;
  }
  if (streaming) {
    if (bufferToolCalls && toolCalls.length) emit({ tool_calls: [...tools.values()] });
    if (!sent) emit({ role: 'assistant' });
    res.end('data: ' + JSON.stringify({ ...base, choices: [{ index: 0, delta: {}, finish_reason: finish }], ...(usage ? { usage } : {}) }) + '\n\ndata: [DONE]\n\n');
  } else {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ ...base, choices: [{ index: 0, message: { role: 'assistant', content: text || (toolCalls.length ? null : ''), ...(reasoning ? { reasoning_content: reasoning } : {}), ...(toolCalls.length ? { tool_calls: toolCalls } : {}) }, finish_reason: finish }], ...(usage ? { usage } : {}) }));
  }
}
