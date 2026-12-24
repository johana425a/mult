/** Read what a provider streams back into one form (ADR 0100).
 *
 * `readChat` and `readResponses` pass text on as it arrives and return
 * `{ calls: [{ id, name, arguments, extra }], finish, ended, usage, items }`.
 * `ended` tells whether the service said that this was the end.
 * Tool arguments stay the text that the model wrote; only the backend reads
 * and repairs them (integration/model_text_protocols.py).
 */
import { randomBytes } from 'node:crypto';
import { awake } from './awake.mjs';
import { ProviderError, refusalStatus } from './model_failures.mjs';

/** Silence before the model has begun a piece of output: it may think for minutes. */
export const FIRST_OUTPUT_MS = 660_000;
/** Within a piece of output, a silence this long means that the connection is dead. */
export const IDLE_MS = 90_000;

/** The service's own word that nothing follows. */
const END = {};

async function* textOf(body) {
  const decoder = new TextDecoder();
  for await (const bytes of body) yield decoder.decode(bytes, { stream: true });
  yield decoder.decode();
}

const parsed = text => { try { return JSON.parse(text); } catch { return undefined; } };
/** The most that is kept of an answer that is no stream of events. */
const WHOLE = 8_000_000;

async function* eventsOf(body) {
  let rest = '', data = [], other = '', any = false;
  const event = () => {
    const text = data.join('\n').trim(); data = [];
    if (!text) return undefined;
    any = true;
    if (text === '[DONE]') return null;
    const value = parsed(text);
    if (value === undefined) throw new ProviderError('The stream broke off inside an event', { network: true });
    return value;
  };
  // Some services leave out the empty line between two events.
  const isWhole = () => data.length > 0 && (data.join('\n').trim() === '[DONE]' || parsed(data.join('\n')) !== undefined);
  for await (const text of textOf(body)) {
    const lines = (rest + text).split(/\r\n|\n|\r(?!$)/);
    rest = lines.pop();
    for (const line of lines) {
      const isData = line.startsWith('data:');
      if (!line || isData && isWhole()) { const value = event(); if (value === null) { yield END; return; } if (value) yield value; }
      if (isData) data.push(line.slice(5));
      else if (!any && other.length < WHOLE && !/^(?::|(?:event|id|retry):)/.test(line)) other += line + '\n';
    }
  }
  if (rest.startsWith('data:')) { if (isWhole()) { const value = event(); if (value) yield value; } data.push(rest.slice(5)); }
  else if (!any) other += rest;
  const last = event(); if (last !== undefined) yield last ?? END;
  if (any || !other.trim()) return;
  // One whole answer, or a word about what went wrong, under the name of a stream.
  const answer = parsed(other);
  if (!answer || typeof answer !== 'object') throw new ProviderError(other.trim().slice(0, 500), { network: true });
  yield asOneEvent(answer); yield END;
}

const asOneEvent = answer => ({ ...answer, choices: answer.choices?.map(choice => ({ ...choice, delta: choice.delta ?? choice.message })) });

/** The events of a stream. One that stalls ends as an interrupted connection. */
async function* untilSilent(events, isOutput, { first = FIRST_OUTPUT_MS, idle = IDLE_MS, abort } = {}) {
  let limit = first;
  try {
    while (true) {
      let heard;
      const silence = new Promise((_, reject) => {
        heard = awake.after(limit, () => reject(new ProviderError('stream stalled', { network: true })));
      });
      const item = await Promise.race([events.next(), silence]).finally(() => heard());
      if (item.done) return;
      limit = isOutput(item.value) ? idle : first;
      yield item.value;
    }
  } catch (cause) {
    throw cause instanceof ProviderError ? cause : new ProviderError(cause.cause?.message || cause.message, { network: true, cause });
  } finally { abort?.(); }
}

/** Pieces never end inside a character: half of an emoji waits for the next piece (ADR 0078). */
class WholePieces {
  constructor(send) { this.send = send; this.half = ''; }
  add(piece) {
    let text = this.half + piece; this.half = '';
    if (/[\ud800-\udbff]$/.test(text)) { this.half = text.at(-1); text = text.slice(0, -1); }
    if (text) this.send(text.toWellFormed());
  }
  end() { if (this.half) this.send('\ufffd'); this.half = ''; }
}

const partsText = content => typeof content === 'string' ? content
  : Array.isArray(content) ? content.map(part => typeof part === 'string' ? part : typeof part?.text === 'string' ? part.text : '').join('') : '';

/** The call that a piece belongs to.
 *
 * Gemini and Mistral send no `index`: a new `id` starts the next call, a piece
 * without one continues the last. Ollama repeats one `index` for every call: a
 * new `id` with a function name starts a new one there too. `slots` is ordered
 * by the last piece, because a piece without an id continues that call.
 */
function slotOf(slots, piece) {
  const id = piece.id ? String(piece.id) : '', next = () => Math.max(...slots.keys()) + 1;
  let slot;
  if (piece.index != null) {
    const wire = Number(piece.index), mine = [...slots.keys()].reverse().filter(key => slots.get(key).index === wire);
    slot = mine.find(key => id && slots.get(key).id === id);
    if (slot === undefined) {
      slot = mine[0] ?? wire;
      const held = slots.get(slot);
      const taken = !mine.length && held?.index !== undefined;
      if (taken || id && held?.id && held.id !== id && piece.function?.name) slot = next();
    }
  } else {
    slot = [...slots.keys()].find(key => id && slots.get(key).id === id);
    if (slot === undefined) {
      const last = [...slots.keys()].at(-1);
      slot = last === undefined ? 0 : id && slots.get(last).id ? next() : last;
    }
  }
  const call = slots.get(slot) ?? { id: '', name: '', arguments: '' };
  slots.delete(slot); slots.set(slot, call);
  return call;
}

function addPiece(slots, piece) {
  const call = slotOf(slots, piece);
  if (piece.index != null) call.index = Number(piece.index);
  if (piece.id) call.id = String(piece.id);
  if (piece.extra_content && Object.keys(piece.extra_content).length) call.extra = piece.extra_content;
  if (piece.function?.name) call.name = String(piece.function.name);
  const text = piece.function?.arguments;
  if (text) call.arguments += typeof text === 'string' ? text : JSON.stringify(text);
}

const count = value => Math.max(0, Math.trunc(Number(value) || 0));

/** Token counts under the names of Chat Completions, or null when the frame has none. */
export function usageOf(frame) {
  if (!frame || typeof frame !== 'object') return null;
  const inputs = !('prompt_tokens' in frame) && 'input_tokens' in frame;
  let prompt = count(inputs ? frame.input_tokens : frame.prompt_tokens);
  const completion = count(inputs ? frame.output_tokens : frame.completion_tokens);
  let total = count(frame.total_tokens) || prompt + completion;
  const own = [frame.cache_read_input_tokens, frame.cache_creation_input_tokens];
  if (!total && !(inputs && own.some(count))) return null;
  const details = { ...frame.input_tokens_details, ...frame.prompt_tokens_details };
  const read = own[0] ?? frame.cached_tokens ?? frame.prompt_cache_hit_tokens ?? frame.cached_content_token_count ?? details.cached_tokens;
  const write = own[1] ?? details.cache_write_tokens;
  // Anthropic's own counts leave the cached part out of the input.
  if (inputs && own.some(value => value != null)) { prompt += count(read) + count(own[1]); total = prompt + completion; }
  const reasoning = frame.reasoning_tokens ?? frame.completion_tokens_details?.reasoning_tokens ?? frame.output_tokens_details?.reasoning_tokens;
  const cached = read == null ? null : Math.min(count(read), prompt), written = write == null ? null : Math.min(count(write), prompt);
  const plausible = (cached ?? 0) + (written ?? 0) <= prompt;
  return { prompt_tokens: prompt, completion_tokens: completion, total_tokens: total,
    ...(cached != null ? { cache_read_input_tokens: cached } : {}), ...(written != null ? { cache_creation_input_tokens: written } : {}),
    ...(reasoning != null ? { reasoning_tokens: count(reasoning) } : {}),
    ...(plausible && (cached ?? written) != null ? { prompt_tokens_details: {
      ...(cached != null ? { cached_tokens: cached } : {}), ...(written != null ? { cache_write_tokens: written } : {}) } } : {}) };
}

/** Some relays ignore the wish for a stream, or answer an error with status 200. */
async function* chatEvents(response) {
  if (!/\bjson\b/i.test(response.headers.get('content-type') ?? '')) { yield* eventsOf(response.body); return; }
  yield asOneEvent(await response.json());
  yield END;
}

const failed = error => new ProviderError(typeof error === 'string' ? error : error.message || JSON.stringify(error),
  { status: [error.status, error.code].map(Number).find(value => value >= 400 && value <= 599) ?? null });

/** The agent takes any other word for a failure, and TGI, Gemini and relays in front of Claude have their own. */
const REASONS = { stop: 'stop', end: 'stop', end_turn: 'stop', stop_sequence: 'stop', eos: 'stop', eos_token: 'stop', completed: 'stop',
  max_tokens: 'length', tool_use: 'tool_calls', refusal: 'content_filter', sensitive: 'content_filter' };
const reasonOf = word => REASONS[String(word).toLowerCase()] ?? word;

export async function readChat(response, out, limits) {
  const slots = new Map(), content = new WholePieces(out.content), reasoning = new WholePieces(out.reasoning);
  let finish = 'stop', ended = false, usage = null;
  const hasOutput = event => { const delta = event.choices?.[0]?.delta; return Boolean(delta && (delta.content || delta.reasoning_content || delta.reasoning || delta.tool_calls)); };
  for await (const event of untilSilent(chatEvents(response), hasOutput, limits)) {
    if (event === END) { ended = true; continue; }
    if (event.system_fingerprint) await limits?.signed?.(event.system_fingerprint);
    // OpenRouter names a provider that failed midway beside the last piece.
    const error = event.error || event.choices?.[0]?.error;
    if (error) throw failed(error);
    const refused = refusalStatus(event);
    if (refused) throw new ProviderError(JSON.stringify(event).slice(0, 1000), { status: refused });
    // A relay that repeats an empty count with every piece must not wipe the real one.
    usage = usageOf(event.usage) ?? usage;
    const choice = event.choices?.[0];
    if (!choice) continue;
    if (choice.finish_reason) { finish = reasonOf(choice.finish_reason); ended = true; }
    const delta = choice.delta ?? {};
    const thought = delta.reasoning_content || delta.reasoning, text = partsText(delta.content);
    if (typeof thought === 'string') reasoning.add(thought);
    if (text) content.add(text);
    for (const piece of delta.tool_calls ?? []) addPiece(slots, piece);
  }
  reasoning.end(); content.end();
  const calls = [...slots].sort(([a], [b]) => a - b).map(([, { index, ...call }]) => ({ ...call, id: call.id || shortId() }));
  return { calls, finish, ended, usage, items: [] };
}

/** The events that a whole answer of the Responses API would have been. */
function* asResponseEvents(answer) {
  for (const item of answer.output ?? []) {
    for (const part of item.summary ?? []) yield { type: 'response.reasoning_summary_text.delta', delta: part.text };
    for (const part of item.content ?? []) if (part.text) yield { type: part.type === 'reasoning_text' ? 'response.reasoning_text.delta' : 'response.output_text.delta', delta: part.text };
    yield { type: 'response.output_item.done', item };
  }
  yield { type: answer.status === 'failed' ? 'response.failed' : 'response.completed', response: answer };
}

async function* responseEvents(response) {
  for await (const event of eventsOf(response.body)) {
    if (!event.type && event.object === 'response') yield* asResponseEvents(event); else yield event;
  }
}

const shortId = () => randomBytes(5).toString('hex').slice(0, 9);
const FINISH = { completed: 'stop', incomplete: 'length', failed: 'error', cancelled: 'error' };

export async function readResponses(response, out, limits) {
  const open = new Map(), calls = [], items = [], content = new WholePieces(out.content), reasoning = new WholePieces(out.reasoning);
  let finish = null, usage = null;
  // Services differ in which of the two ids they put on a piece.
  const find = event => open.get(event.call_id) ?? open.get(event.item_id);
  for await (const event of untilSilent(responseEvents(response), event => String(event.type ?? '').includes('delta'), limits)) {
    const item = event.item ?? {};
    switch (event.type) {
      case 'response.output_item.added':
        if (item.type === 'function_call' && item.call_id) {
          const call = { item: item.id || 'fc_0', name: item.name || '', arguments: item.arguments || '' };
          open.set(item.call_id, call);
          // Several calls can carry the stand-in, so it finds none of them.
          if (item.id && item.id !== 'fc_0') open.set(item.id, call);
        }
        break;
      case 'response.output_text.delta': content.add(event.delta || ''); break;
      case 'response.reasoning_summary_text.delta': case 'response.reasoning_text.delta': reasoning.add(event.delta || ''); break;
      case 'response.function_call_arguments.delta': { const call = find(event); if (call) call.arguments += event.delta || ''; break; }
      case 'response.function_call_arguments.done': { const call = find(event); if (call) call.arguments = event.arguments || ''; break; }
      case 'response.output_item.done':
        if (['reasoning', 'message', 'function_call'].includes(item.type)) items.push(item);
        if (item.type === 'function_call' && item.call_id) {
          const call = open.get(item.call_id) ?? open.get(item.id);
          calls.push({ id: `${item.call_id}|${call?.item || item.id || 'fc_0'}`, name: call?.name || item.name || '',
            arguments: call?.arguments || item.arguments || '{}' });
        }
        break;
      case 'response.completed': case 'response.incomplete': {
        const answer = event.response ?? event, reason = answer.incomplete_details?.reason;
        const status = String(answer.status || (event.type === 'response.incomplete' ? 'incomplete' : 'completed')).toLowerCase();
        finish = status === 'incomplete' && reason === 'content_filter' ? 'content_filter' : FINISH[status] ?? 'stop';
        usage = usageOf(answer.usage) ?? usage;
        break;
      }
      case 'error': case 'response.failed': {
        const error = event.response?.error ?? event.error ?? event;
        throw new ProviderError(`Response failed: ${error.code && error.message ? `${error.code}: ${error.message}` : error.message || JSON.stringify(error)}`.slice(0, 520));
      }
    }
  }
  reasoning.end(); content.end();
  // Without its last event the answer may be cut anywhere.
  if (!finish) throw new ProviderError('The stream ended before the answer was complete', { network: true });
  if (finish === 'error') throw new ProviderError('Response failed');
  return { calls, finish, ended: true, usage, items };
}

const THINK_OPEN = /^<\s*think(?:ing)?\b[^>]*>/i, THINK_CLOSE = /<\s*\/\s*think(?:ing)?\s*>/i;
const CALL_WORDS = ['dsml', 'tool_call', 'tool▁call', 'function_call', 'function=', 'invoke name', 'minimax:tool_call'];
const CALL_START = /<[|｜]{0,2}(?:dsml|(?:minimax:)?tool[_▁]call|function_calls?(?![\p{L}\p{N}_])|function=|invoke\s+name)/giu;

/** Split one answer into visible text, thoughts and markup that may hold tool calls.
 *
 * The same rules as AnswerReader in integration/model_text_protocols.py. Text
 * goes out as it arrives; from the first tag that can open a tool call it is
 * held, and `finish` returns it for the backend to read. Markup inside code is
 * something the answer explains, never a call.
 */
export class AnswerReader {
  constructor(tools, out) {
    this.tools = Boolean(tools?.some(tool => tool?.function?.name)); this.out = out;
    this.opening = ''; this.part = 'start'; this.shown = ''; this.held = ''; this.markup = false;
  }

  feed(text) {
    if (this.part !== 'answer') text = this.#leadingThoughts(this.opening + text);
    if (this.part === 'answer' && (text = this.#visible(text))) this.out.content(text);
  }

  // Only a block that opens the answer is a thought. An answer that explains the tag keeps every word.
  #leadingThoughts(text) {
    while (true) {
      if (this.part === 'reasoning') {
        const close = THINK_CLOSE.exec(text);
        let cut = close ? close.index : text.lastIndexOf('<');
        if (!close && !(cut >= 0 && !text.slice(cut).includes('>') && text.length - cut < 24)) cut = text.length;
        if (cut) this.out.reasoning(text.slice(0, cut));
        if (!close) { this.opening = text.slice(cut); return ''; }
        this.part = 'after'; text = text.slice(cut + close[0].length);
      }
      if (this.part === 'after') text = text.trimStart();
      const bare = text.trimStart(), opening = THINK_OPEN.exec(bare);
      if (opening) { this.part = 'reasoning'; text = bare.slice(opening[0].length); continue; }
      const tag = bare.slice(0, 24).replace(/\s/g, '').toLowerCase();
      if (!bare || bare.length < 24 && !tag.includes('>') && ('<thinking'.startsWith(tag) || tag.startsWith('<think'))) { this.opening = text; return ''; }
      this.part = 'answer'; this.opening = '';
      return text;
    }
  }

  #inCode(position) {
    const before = this.shown + this.held.slice(0, position);
    return (before.split('```').length - 1) % 2 === 1 || before.endsWith('`');
  }

  #visible(text) {
    if (!this.tools) return text;
    this.held += text;
    if (this.markup) return '';
    let cut = [...this.held.matchAll(CALL_START)].find(start => !this.#inCode(start.index))?.index;
    if (cut !== undefined) this.markup = true;
    else {
      cut = this.held.lastIndexOf('<');
      const opening = cut < 0 ? null : this.held.slice(cut + 1).replace(/^[|｜]+/, '').toLowerCase();
      if (opening === null || !CALL_WORDS.some(word => word.startsWith(opening))) cut = this.held.length;
    }
    const visible = this.held.slice(0, cut); this.held = this.held.slice(cut); this.shown += visible;
    return visible;
  }

  /** Passes on what still waits. Returns the markup that may hold tool calls, or ''. */
  finish() {
    const opening = this.opening, held = this.held; this.opening = ''; this.held = '';
    if (this.part === 'reasoning' && opening) this.out.reasoning(opening);
    else if (opening.trim() || this.part === 'start' && opening) this.out.content(opening);
    if (this.markup) return held;
    if (held) this.out.content(held);
    return '';
  }
}
