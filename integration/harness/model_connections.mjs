/** Every call to a model provider that the Host makes itself (ADR 0100).
 *
 * The backend says how to reach a model (integration/model_connection.py). The
 * Host opens that connection for one execution, writes the request, chooses the
 * key, repeats what may be repeated, and reads the answer. The agent asks over
 * the same Chat Completions endpoint that the backend offered before, so the
 * way back is one setting. Plans hold keys: they stay in memory.
 */
import { randomBytes, timingSafeEqual } from 'node:crypto';
import { awake } from './awake.mjs';
import { DECLINED, failureDetails, ProviderError, readsNoPictures, withRecovery, WITHOUT_SIGHT } from './model_failures.mjs';
import { AnswerReader, readChat, readResponses } from './model_answers.mjs';
import { KeptThoughts, countOn } from './kept_thoughts.mjs';
import { RequestLimits } from './model_limits.mjs';
import { followProxy, postJson } from './model_network.mjs';
import { providerRequest } from './model_requests.mjs';
import { refuseWhatIsCut, showsOllama } from './ollama_window.mjs';
import { connectionName, modelSeats, takeSeat } from './model_seats.mjs';

export const PLAN_VERSION = 1;
const LIFETIME_MS = 86_400_000, MOST_OPEN = 1024;
const SIGN_OF_LIFE_MS = 15_000, WANTED_TOKENS = 131_072;
const COOLING_MS = 60_000, RESPONSES_PAUSE_MS = 300_000;
const NO_RESPONSES = ['responses', 'response api', 'max_output_tokens', 'instructions', 'previous_response',
  'unknown parameter', 'unrecognized request argument', 'unsupported', 'not supported'];

/** For waits and ages: the clock of the computer can be put right in the middle of an answer. */
const elapsed = () => performance.now();

/** Takes turns between the keys of a connection. A key that is refused twice for its rate rests for a minute. */
class Keys {
  #next = 0; #strikes = new Map(); #until = new Map();
  constructor(keys) { this.keys = keys; }
  next() {
    const now = elapsed();
    for (let offset = 0; offset < this.keys.length; offset += 1) {
      const index = (this.#next + offset) % this.keys.length, key = this.keys[index];
      if ((this.#until.get(key) ?? 0) > now) continue;
      if (this.#until.delete(key)) this.#strikes.delete(key);
      this.#next = (index + 1) % this.keys.length;
      return key;
    }
    return this.keys.reduce((a, b) => this.#until.get(b) < this.#until.get(a) ? b : a);
  }
  limited(key) {
    const strikes = (this.#strikes.get(key) ?? 0) + 1; this.#strikes.set(key, strikes);
    if (strikes >= 2) this.#until.set(key, elapsed() + COOLING_MS);
  }
}

const refusedWith = (error, statuses, words) => error instanceof ProviderError && statuses.includes(error.status)
  && words(error.text.toLowerCase());
const formatRefused = error => refusedWith(error, [400, 422], text => text.includes('json_object') || text.includes('json_schema')
  || /response[_ ]format/.test(text) && /not supported|unsupported|not valid/.test(text));
const namedToolRefused = error => refusedWith(error, [400, 422], text => /tool[_ ]choice/.test(text)
  && !/missing field|failed to deserialize/.test(text) && /does not support|not supported|unsupported|not allowed|cannot be used/.test(text));
const responsesRefused = error => refusedWith(error, [400, 404, 422], text => NO_RESPONSES.some(word => text.includes(word))
  || /reasoning_(?:text|content)/.test(text) && text.includes('thinking mode') && text.includes('passed back'));

const isPicture = part => part?.type === 'image_url';
const hasPictures = message => Array.isArray(message.content) && message.content.some(isPicture);
/** How the agent's library begins the message that brings the pictures of a tool. */
const FROM_A_TOOL = 'Attached image(s) from tool result:';
const UNSEEN = { type: 'text', text: '[A picture was here, but the selected model does not read pictures. Do not guess what it shows. '
  + 'If the learner needs it, say that a model that reads pictures can answer this.]' };

/** The pictures of the question itself stay: the learner has to know that this model cannot see them. */
function withoutOtherPictures(messages) {
  const question = messages.findLastIndex(message => message.role === 'user' && message.content?.[0]?.text !== FROM_A_TOOL);
  return messages.map((message, index) => index === question || !hasPictures(message) ? message
    : { ...message, content: message.content.map(part => isPicture(part) ? UNSEEN : part) });
}

/** The place of the message whose `status` a compatible service does not know. */
function refusedStatus(error) {
  if (![400, 422].includes(error?.status)) return null;
  try {
    const body = JSON.parse(error.text), fields = body.error ?? body;
    const place = fields.code === 'unknown_parameter' ? /^input\[(\d+)\]\.status$/.exec(fields.param)?.[1] : undefined;
    return place === undefined ? null : Number(place);
  } catch { return null; }
}
const withoutStatus = request => ({ ...request, input: request.input.map(item => {
  if (item.type !== 'message') return item;
  const { status, ...rest } = item; return rest;
}) });

export class ModelConnections {
  #sent = new WeakMap(); #open = new Map(); #keys = new Map(); #limits = new RequestLimits(); #thoughts = new KeptThoughts();
  #noFormat = new Set(); #noNamedTool = new Set(); #noStatus = new Set(); #noPictures = new Set(); #responses = new Map();
  /** Whether a model's service marks the end of its answers. */
  #marksEnd = new Map();
  /** What a question waits for before it is asked again, by the id of its plan. */
  #waits = new Map();

  /** `readCalls` asks the backend, the one place that reads and repairs tool calls. */
  constructor({ readCalls, post = postJson, limits, retry, seats = modelSeats() } = {}) { Object.assign(this, { readCalls, post, times: limits, retry, seats }); }

  /** Keep the plan of one execution. */
  open(id, guard, plan) {
    if (plan?.version !== PLAN_VERSION) throw Object.assign(new Error('Unknown model connection plan'), { code: 'MODEL_CONNECTION_INVALID' });
    followProxy(plan.network?.computer);
    const now = awake.now();  // An execution goes on after a weekend with the lid closed.
    for (const [key, item] of this.#open) if (now - item.created > LIFETIME_MS) this.#open.delete(key);
    while (this.#open.size >= MOST_OPEN) this.#open.delete(this.#open.keys().next().value);
    this.#open.set(id, { plan, guard, created: now });
  }

  /** The plan behind a request to the Host's endpoint, or null when the guard is wrong. */
  authorized(id, guard) {
    const item = this.#open.get(id), given = Buffer.from(guard ?? ''), expected = Buffer.from(item?.guard ?? '');
    return item && expected.length && given.length === expected.length && timingSafeEqual(given, expected) ? item.plan : null;
  }

  /** `{ code, until }` while a question of this plan waits for its next attempt. */
  waiting(id) { const wait = this.#waits.get(id); return wait?.until > Date.now() ? wait : undefined; }

  /** One answer: `{ calls, finish, usage }`. Text and thoughts go to `onContent` and `onReasoning`. */
  async ask(plan, body, { signal, onContent = () => {}, onReasoning = () => {} } = {}) {
    const reader = new AnswerReader(body.tools, { content: onContent, reasoning: onReasoning });
    const answer = await withRecovery(delivered => this.#withThoughts(plan, body, signal, {
      content: text => { delivered.any = true; reader.feed(text); },
      reasoning: text => { delivered.any = true; onReasoning(text); },
    }), { signal, onWait: (ms, code) => this.#waits.set(body.model, { code, until: Date.now() + ms }), ...this.retry })
      .finally(() => this.#waits.delete(body.model));
    const text = reader.finish();
    if (!text && !answer.calls.length) return answer;
    const read = await this.#read(text, body.tools, answer.calls, signal);
    if (read.text) onContent(read.text);
    // The thoughts were kept under these ids; the backend changes names and arguments only.
    const calls = answer.calls.length ? read.calls.map((call, index) => ({ ...call, id: answer.calls[index].id }))
      : read.calls.map(call => ({ ...call, id: 'call_' + randomBytes(12).toString('hex') }));
    return { ...answer, calls, finish: !answer.calls.length && calls.length ? 'tool_calls' : answer.finish };
  }

  async #read(text, tools, calls, signal) {
    try { return await this.readCalls({ text, tools: tools ?? [], calls: calls.map(({ name, arguments: value }) => ({ name, arguments: value })) }, signal); }
    catch (error) {
      signal?.throwIfAborted();
      console.warn('Tool calls were used as the model wrote them:', error?.code ?? error?.name);
      return { text, calls: calls.map(call => { try { JSON.parse(call.arguments || '{}'); return { ...call, arguments: call.arguments || '{}' }; }
        catch { return { ...call, arguments: JSON.stringify({ raw: call.arguments }) }; } }) };
    }
  }

  /** Nothing has been answered when a thought is refused, so the request goes out once more without. */
  async #withThoughts(plan, body, signal, out) {
    const model = `${plan.base_url}\n${plan.shape.model}`;
    let used = false;
    const kept = messages => { const history = this.#thoughts.giveBack(model, messages); used ||= history.some((item, index) => item !== messages[index]); return history; };
    let answer;
    try {
      answer = await this.#step(plan, body, signal, out, kept);
      if (used) this.#thoughts.accepted(model);
    } catch (error) {
      if (!used || signal?.aborted || failureDetails(error).code !== 'model_request_rejected') throw error;
      answer = await this.#step(plan, body, signal, out);
      this.#thoughts.refused(model);
    }
    answer = { ...answer, calls: countOn(answer.calls, body.messages) };
    this.#thoughts.keep(model, answer);
    return answer;
  }

  /** Responses first where the plan says so, and Chat Completions when the service does not know it. */
  async #step(plan, body, signal, out, kept) {
    if (plan.fallback) {
      const key = JSON.stringify([plan.base_url, plan.shape.model, plan.shape.steps.tools.body.reasoning ?? null]);
      const state = this.#responses.get(key) ?? { failures: 0, at: 0 };
      if (state.failures < 2 || elapsed() - state.at >= RESPONSES_PAUSE_MS) {
        try { const answer = await this.#call(plan, plan.shape, body, signal, out, kept); this.#responses.delete(key); return answer; }
        catch (error) {
          if (!responsesRefused(error)) throw error;
          this.#responses.set(key, { failures: state.failures + 1, at: elapsed() });
        }
      }
      return this.#call(plan, plan.fallback, body, signal, out, kept);
    }
    return this.#call(plan, plan.shape, body, signal, out, kept);
  }

  async #call(plan, shape, body, signal, out, kept) {
    const model = `${plan.base_url}\n${shape.model}`;
    const wanted = body.max_completion_tokens ?? body.max_tokens ?? WANTED_TOKENS;
    const longest = Math.min(wanted, plan.longest_answer ?? Infinity);
    const read = shape.protocol === 'responses' ? readResponses : readChat;
    while (true) {
      const stalled = new AbortController();
      const both = signal ? AbortSignal.any([signal, stalled.signal]) : stalled.signal;
      const asked = { ...body, ...(this.#noFormat.has(model) ? { response_format: undefined } : {}),
        ...(this.#noNamedTool.has(model) && typeof body.tool_choice === 'object' ? { tool_choice: 'required' } : {}),
        ...(this.#noPictures.has(model) ? { messages: withoutOtherPictures(body.messages) } : {}) };
      const pictures = asked.messages.filter(hasPictures).length;
      const { path, extras, request } = providerRequest(shape, asked, longest, kept);
      const ready = path === '/responses' && this.#noStatus.has(model) ? withoutStatus(request) : request;
      try {
        const response = await this.#limits.send(plan.base_url, ready, extras, sent => this.#post(plan, path, sent, both));
        const { seat, signed } = this.#sent.get(response);
        try {
          const { ended, ...answer } = await read(response, out, { ...this.times, abort: () => stalled.abort(), signed });
          if (this.#brokeOff(model, ended)) throw new ProviderError('The stream ended before the answer was complete', { network: true });
          if (answer.finish === 'content_filter') throw new ProviderError(DECLINED, { status: 400 });
          seat.release('answered');
          if (pictures) this.#noPictures.delete(model);
          return answer;
        } catch (error) { seat.release(signal?.aborted ? undefined : error); throw error; }
      } catch (error) {
        signal?.throwIfAborted();
        // Each of these is learned once, so none can repeat.
        if (asked.response_format && formatRefused(error)) this.#noFormat.add(model);
        else if (typeof asked.tool_choice === 'object' && asked.tool_choice && namedToolRefused(error)) this.#noNamedTool.add(model);
        else if (path === '/responses' && !this.#noStatus.has(model) && 'status' in (ready.input[refusedStatus(error)] ?? {})) this.#noStatus.add(model);
        else if (pictures && (readsNoPictures(error?.text) || refusedWith(error, [400, 422], text => text.includes('content') && /must be a string|expected a? ?string/.test(text)))) {
          if (this.#noPictures.has(model) || !withoutOtherPictures(asked.messages).some((message, index) => message !== asked.messages[index]))
            throw new ProviderError(WITHOUT_SIGHT, { status: 400 });
          this.#noPictures.add(model);
        } else throw error;
      }
    }
  }

  /** A relay that loses its provider closes the stream in good order, and half an answer looked like a whole one.
   * A service that never marks an end is believed from its second answer on. */
  #brokeOff(model, ended) {
    const marks = this.#marksEnd.get(model);
    if (ended || marks === undefined) this.#marksEnd.set(model, ended);
    return !ended && marks !== false;
  }

  async #post(plan, path, body, signal) {
    const id = JSON.stringify([plan.base_url, plan.keys]);
    if (!this.#keys.has(id)) this.#keys.set(id, new Keys(plan.keys));
    const keys = this.#keys.get(id);
    // Once with each key. A refused rate asked again at once was refused again, and
    // counted against the limit. Only a place in line is worth another request.
    for (let left = plan.keys.length, stood = false; ; left -= 1) {
      const key = keys.next();
      // The learner waits for this answer: it takes its seat at once.
      const seat = await takeSeat(this.seats, connectionName(plan.base_url, key), { priority: 'now', model: body.model, signal });
      try {
        const url = plan.base_url + path, way = { headers: { ...plan.headers, Authorization: `Bearer ${key}` }, network: plan.network, signal };
        await refuseWhatIsCut(url, body, way);
        const response = await this.post(url, { ...way, body });
        this.#sent.set(response, { seat, signed: signature => showsOllama(url, signature) ? refuseWhatIsCut(url, body, way) : undefined });
        return response;
      } catch (error) {
        const inLine = seat.release(error);
        if (error?.status !== 429) throw error;
        keys.limited(key);
        if (left <= 1 && (stood || !inLine)) throw error;
        stood ||= inLine;
      }
    }
  }
}

/** Answer one Chat Completions request of the agent, as the backend's endpoint did. */
export async function answerModelRequest(connections, plan, body, res, signal) {
  const base = { id: 'chatcmpl-' + randomBytes(12).toString('hex'), object: 'chat.completion.chunk', created: Math.floor(Date.now() / 1000), model: plan.shape.model };
  const send = value => { if (!res.writableEnded && !res.destroyed) res.write(value); };
  const frame = (delta, finish_reason = null, usage) => send(`data: ${JSON.stringify({ ...base, choices: [{ index: 0, delta, finish_reason }], ...(usage ? { usage } : {}) })}\n\n`);
  res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store' });
  // A model may think for minutes. The agent must not take that for a dead connection.
  const alive = setInterval(() => send(': thinking\n\n'), SIGN_OF_LIFE_MS);
  try {
    frame({ role: 'assistant' });
    const answer = await connections.ask(plan, body, { signal,
      onContent: content => frame({ content }), onReasoning: reasoning_content => frame({ reasoning_content }) });
    if (answer.calls.length) frame({ tool_calls: answer.calls.map((call, index) => ({ index, id: call.id, type: 'function',
      function: { name: call.name, arguments: call.arguments } })) });
    frame({}, answer.finish, answer.usage);
  } catch (error) {
    if (!signal?.aborted) send(`data: ${JSON.stringify({ error: failureDetails(error) })}\n\n`);
  } finally {
    clearInterval(alive);
    send('data: [DONE]\n\n');
    if (!res.writableEnded) res.end();
  }
}
