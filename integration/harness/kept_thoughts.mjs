/** A model's own thoughts, kept from one step of an answer to the next (ADR 0093).
 *
 * OpenAI returns them encrypted and Gemini signs the tool call. Both go on with
 * a thought only when it comes back with the result of the tool that it led to.
 * The conversation of the Host knows none of them, so they wait here, in memory,
 * under the ids of their tool calls. The same rules as integration/kept_thoughts.py.
 */
import { splitCallId } from './model_requests.mjs';

const LIMIT = 16_000_000, REFUSALS = 3, MOST_ITEMS = 64, MOST_BYTES = 256 * 1024;

export class KeptThoughts {
  #kept = new Map(); #size = 0; #refusals = new Map();
  constructor(limit = LIMIT) { this.limit = limit; }

  #key = (model, calls) => JSON.stringify([model, calls.map(call => String(call.id))]);
  #drop(key) { const held = this.#kept.get(key); if (held) { this.#size -= held.size; this.#kept.delete(key); } }

  keep(model, { calls, items }) {
    if (!calls.length || (this.#refusals.get(model) ?? 0) >= REFUSALS) return;
    const thoughts = items.filter(item => item.type === 'reasoning');
    const asked = new Set(calls.map(call => splitCallId(call.id)[0]));
    const written = new Set(items.filter(item => item.type === 'function_call').map(item => item.call_id));
    // OpenAI does not store a thought for us, so one without its content is unknown
    // to it, and it refuses a call that no result answers.
    const usable = thoughts.length && thoughts.every(item => item.encrypted_content)
      && asked.size === written.size && [...asked].every(id => written.has(id))
      && items.length <= MOST_ITEMS && Buffer.byteLength(JSON.stringify(items)) <= MOST_BYTES;
    const state = usable ? items.map(withoutNull) : null, extras = calls.map(call => call.extra ?? null);
    if (!state && !extras.some(Boolean)) return;
    const key = this.#key(model, calls), size = JSON.stringify([state, extras]).length;
    this.#drop(key);
    this.#kept.set(key, { state, extras, size }); this.#size += size;
    while (this.#size > this.limit) this.#drop(this.#kept.keys().next().value);
  }

  /** The messages with the thoughts of the answer that is being written; earlier answers go without. */
  giveBack(model, messages) {
    const start = messages.findLastIndex(message => message.role === 'user');
    return messages.map((message, index) => {
      const held = index > start && message.tool_calls?.length ? this.#kept.get(this.#key(model, message.tool_calls)) : null;
      if (!held) return message;
      return { ...message, ...(held.state ? { thoughts: held.state } : {}),
        tool_calls: message.tool_calls.map((call, place) => held.extras[place] ? { ...call, extra_content: held.extras[place] } : call) };
    });
  }

  accepted(model) { this.#refusals.delete(model); }

  /** The same request was accepted without its thoughts. */
  refused(model) {
    const start = JSON.stringify([model]).slice(0, -1) + ',';
    for (const key of [...this.#kept.keys()]) if (key.startsWith(start)) this.#drop(key);
    this.#refusals.set(model, (this.#refusals.get(model) ?? 0) + 1);
  }
}

const nextId = id => { const [, stem, number] = /^(.*?)(\d{0,9})$/s.exec(id); return number ? stem + (Number(number) + 1) : `${id}_2`; };
/**
 * Some services count their calls from zero again in every answer. The Host
 * knows a call, and what became of it, by its id: after an edit that failed it
 * refused every other one as the same call with other arguments. So the counting
 * goes on where the conversation is.
 */
export function countOn(calls, messages) {
  const taken = new Set(messages.flatMap(message => (message.tool_calls ?? []).map(call => call.id)));
  return calls.map(call => {
    let { id } = call;
    while (taken.has(id)) id = nextId(id);
    taken.add(id);
    return id === call.id ? call : { ...call, id };
  });
}

/** OpenAI refuses some fields that come back as null. */
function withoutNull(value) {
  if (Array.isArray(value)) return value.map(withoutNull);
  return value && typeof value === 'object'
    ? Object.fromEntries(Object.entries(value).filter(([, item]) => item !== null).map(([key, item]) => [key, withoutNull(item)])) : value;
}
