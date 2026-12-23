/** A request that a model refuses for one setting goes again without it (ADR 0057).
 *
 * Names tell us what most models accept. A relay can serve any model under any
 * name, and a new model can refuse what its predecessor took. The service then
 * names the setting. It is left out, or becomes what the service says it takes,
 * and the same route is not asked for it again while the Host runs. The same
 * rules as upstream/DeepTutor/deeptutor/services/llm/request_limits.py.
 */
import { statedContextLimit } from './model_failures.mjs';

const LEVELS = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'];
const UNKNOWN = ['unsupported', 'not support', 'unknown parameter', 'unrecognized', 'not permitted', 'deprecated', '不支持'];
const REFUSAL = [...UNKNOWN, 'only the default', 'is allowed', 'not allowed', 'conflict', 'invalid temperature', 'invalid reasoning'];
/** DeepSeek and Kimi want a thought with every earlier answer. Other services do not know the field. */
const THOUGHT_MISSING = /passed back|must be passed|is missing/, THOUGHT_UNKNOWN = [...UNKNOWN, 'unknown name', 'unexpected'];
/** DeepSeek V4 Pro refuses an empty one. */
const NO_THOUGHT = ' ';
const LENGTHS = ['max_tokens', 'max_completion_tokens', 'max_output_tokens'];
const LONGEST = /(?:at most|up to|no more than|less than or equal to|smaller than or equal to|<=|≤|不能超过|不超过|小于等于)\W{0,3}(\d[\d,]*)|\[\s*\d+\s*[,，]\s*(\d+)\s*\]|>\s*(\d[\d,]*), which is the maximum/gi;
const INPUT = /([\d,]+) (?:input tokens|(?:tokens )?(?:in|from) the (?:messages|input|prompt))|context limit: ([\d,]+) \+/;
/** A shorter answer than this is not worth it: the conversation is shortened instead. */
const LEAST_ROOM = 4096;
const number = digits => Number(digits.replaceAll(',', ''));

function longestAnswer(text, asked) {
  for (const found of text.matchAll(LONGEST)) {
    const size = number(found[1] ?? found[2] ?? found[3]);
    if (size > 0 && size < asked) return size;
  }
  return null;
}

/** The service's own sentence, without the codes that surround it. */
function sentence(text) {
  try { const body = JSON.parse(text); const message = (body?.error ?? body)?.message; if (typeof message === 'string' && message) return message.toLowerCase(); } catch { /* not JSON */ }
  return text.toLowerCase();
}

const named = (text, setting) => setting.includes('_') ? text.includes(setting) : ['\'', '"', '`'].some(open => text.includes(open + setting) && new RegExp(`['"\`]${setting}['"\`]`).test(text));

function nearest(levels, effort) {
  const place = LEVELS.indexOf(effort);
  if (!levels.length || levels.includes(effort) || place < 0) return effort;
  return [...levels].sort((a, b) => Math.abs(LEVELS.indexOf(a) - place) - Math.abs(LEVELS.indexOf(b) - place) || LEVELS.indexOf(a) - LEVELS.indexOf(b))[0];
}

/** `[setting, what it takes instead]` for the one setting that the service named, or null. */
export function refusedSetting(error, request, extras = []) {
  if (![400, 422].includes(error?.status)) return null;
  const text = error.text.toLowerCase(), message = sentence(error.text);
  const refused = REFUSAL.some(word => text.includes(word));
  if (refused && 'max_tokens' in request && text.includes('max_completion_tokens') && !message.match(LONGEST)) return ['max_tokens', null];
  const length = LENGTHS.find(name => name in request);
  if (length) {
    const asked = request[length], window = statedContextLimit(message);
    if (window) {
      const used = INPUT.exec(message), room = used ? window - number(used[1] ?? used[2]) : 0;
      return room >= LEAST_ROOM && room < asked ? ['room', room] : null;
    }
    const longest = LENGTHS.some(name => message.includes(name)) ? longestAnswer(message, asked) : null;
    if (longest) return ['length', longest];
  }
  if (request.messages && text.includes('reasoning_content')) {
    if (THOUGHT_MISSING.test(text)) return ['thoughts', NO_THOUGHT];
    if (THOUGHT_UNKNOWN.some(word => text.includes(word))) return ['thoughts', null];
  }
  if (!refused) return null;
  // GPT-5.6 and later call tools over Chat Completions only without reasoning.
  if (request.tools && request.messages && request.reasoning_effort !== 'none' && text.includes('reasoning_effort') && text.includes('tools'))
    return ['reasoning_with_tools', null];
  // Ollama speaks of a reasoning value, and of thinking when the model has none.
  if (request.reasoning_effort && /reasoning_effort|invalid reasoning|not support (?:thinking|reasoning)/.test(text)) {
    const words = message.split(/supported values|must be/).slice(1).join(' ').match(/[a-z]+/g) ?? [];
    const level = nearest(words.filter(word => LEVELS.includes(word)), request.reasoning_effort);
    return ['reasoning_effort', level !== request.reasoning_effort ? level : null];
  }
  if (request.stream_options && /stream[_ ]options/.test(text)) return ['stream_options', null];
  if (text.includes('temperature') && 'temperature' in request) return ['temperature', null];
  if (UNKNOWN.some(word => text.includes(word))) {
    const name = extras.find(name => name in request && named(text, name));
    if (name) return [name, null];
  }
  return null;
}

function withThoughts(message, instead) {
  if (message.role !== 'assistant' || instead && message.reasoning_content) return message;
  const { reasoning_content: _thought, ...rest } = message;
  return instead ? { ...rest, reasoning_content: instead } : rest;
}

function without(request, refused, extras) {
  const result = { ...request };
  if ('thoughts' in refused && result.messages) result.messages = result.messages.map(message => withThoughts(message, refused.thoughts));
  for (const name of extras) if (name in refused) delete result[name];
  if ('temperature' in refused) delete result.temperature;
  if ('stream_options' in refused) delete result.stream_options;
  if ('max_tokens' in refused && 'max_tokens' in result) { result.max_completion_tokens = result.max_tokens; delete result.max_tokens; }
  const longest = Math.min(refused.length ?? Infinity, refused.room ?? Infinity);
  for (const name of LENGTHS) if (name in result) result[name] = Math.min(result[name], longest);
  if ('reasoning_effort' in refused && result.reasoning_effort) {
    if (refused.reasoning_effort) result.reasoning_effort = refused.reasoning_effort; else delete result.reasoning_effort;
  }
  if ('reasoning_with_tools' in refused && result.tools) result.reasoning_effort = 'none';
  return result;
}

/** Remembers for each route and model what it refused. */
export class RequestLimits {
  #known = new Map();

  async send(route, request, extras, create) {
    const key = JSON.stringify([route, request.model]);
    if (!this.#known.has(key)) this.#known.set(key, {});
    const known = this.#known.get(key), refused = { ...known };
    while (true) {
      const sent = without(request, refused, extras);
      try { return await create(sent); }
      catch (error) {
        const setting = refusedSetting(error, sent, extras);
        // A setting that is already left out cannot be the cause again.
        if (!setting || setting[0] in refused) throw error;
        refused[setting[0]] = setting[1];
        // The room is that of this one text.
        if (setting[0] !== 'room') known[setting[0]] = setting[1];
      }
    }
  }
}
