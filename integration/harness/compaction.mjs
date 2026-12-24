/** Keeps a long conversation inside the selected model's context window.
 *
 * The official basic compaction owns the transaction: it replaces the oldest
 * part of the history with one summary and records that in the session. It
 * assumes that the next request goes to the same model as the last one. In
 * DeepSteam every turn has its own provider and model alias, and the learner
 * may pick another model between two turns. This subclass therefore decides
 * from the route of the turn that is about to run:
 *
 * - whether the history is too large for that model, and how much to keep;
 * - which model writes the summary;
 * - what happens when no summary can be written. A summary request that is too
 *   large is split. If the turn cannot continue without one, a shortened copy
 *   of the old messages takes its place, so the conversation is never stuck;
 * - which tool results are shortened. The model has already used the ones
 *   before its last message, so they go first, the oldest ones first. A result
 *   that it has not read yet stays whole unless the request cannot fit without
 *   cutting it, and then it says what was not read;
 * - how much of the earlier conversation a new session gets with its first
 *   question (conversation_seed.mjs). The question itself stays whole;
 * - how large the window really is. The declared size may only be a default, so
 *   what a provider refused is remembered for the next requests to that model,
 *   but not for long: the learner can give a model on this computer a larger one.
 *
 * The official compaction measures a turn before its question is in the session.
 * A long question, or the conversation that a new session starts from, is
 * therefore measured again when the request is ready. One that cannot fit is not
 * sent: a cloud service would refuse it, and a program on this computer may cut
 * its beginning, with the instructions in it, and not say so.
 *
 * What a request leaves out, because a later message replaces it
 * (superseded_context.mjs), counts for nothing here and is not summarized.
 *
 * Each summary also carries the learner's own messages word for word, so a
 * requirement from the first turn does not depend on the summary (ADR 0036).
 */
import BasicCompaction from '@deepseek-ai/dsh-compaction-basic';
import { toolPairingBalancedBefore } from '@deepseek-ai/dsh-compaction';
import { PRUNE_MARKER } from '@deepseek-ai/dsh-compaction-tool-result-pruner';
import { CONTEXT_WINDOW_EXCEEDED_CODE, freezeMessage } from '@deepseek-ai/dsh-llm';
import { SEED, shorterSeed } from './conversation_seed.mjs';
import { BEFORE_QUESTION, shareSent, withoutRepeatedTasks, withoutSuperseded } from './superseded_context.mjs';
import { denseTokens } from './token_estimate.mjs';

const THRESHOLD_RATIO = 0.8;
const RETAIN_RATIO = 0.16;
const HEADROOM_TOKENS = 1024;
const SUMMARY_TOKENS = 8192;
const SUMMARY_TIMEOUT_MS = 120000;
// Not worth a model call: the fixed instructions alone may exceed a small window.
const MIN_REGION_TOKENS = 2048;
const MAX_PASSES = 12;
// The learner waits for each summary. A longer history is summarized from
// shortened messages instead of in more steps.
const MAX_SUMMARIES = 3;
// Shortening old results down to this part of the limit leaves room for the
// next steps, so that they do not each have to shorten again.
const RELIEF_RATIO = 0.7;
// Part of a refused size to aim at when the provider does not say its limit.
const GUESS_RATIO = 0.7;
/** How long a refused size counts. After that the next request finds out again, which costs one refusal. */
const LEARNED_MS = 600_000;
const USED_RESULT_MARKER = '\n\n[... The middle of this tool result was removed after you had read it, to make room. '
  + 'Call the tool again if you need that part. ...]\n\n';
const MIN_RESULT_CHARS = 1000;
const QUOTE_CHARS = 8000;
const QUOTE_MESSAGE_CHARS = 800;
const DIGEST_CHARS = 24000;
const DIGEST_ROW_CHARS = 800;
const QUOTES_OPEN = '<earlier-messages-from-the-user>';
const QUOTES_CLOSE = '</earlier-messages-from-the-user>';
const CHECKPOINT_OPEN = '<compacted-summary>';
/** How the failure of a request begins that never left the Host. */
const NOT_SENT = 'Not sent:';

const textOf = content => (content ?? []).filter(block => block?.type === 'text').map(block => block.text).join('\n');
const clip = (text, limit) => text.length <= limit ? text
  : `${text.slice(0, Math.ceil(limit * 0.7))} [...] ${text.slice(-Math.floor(limit * 0.3))}`;

/** The largest limit for which these lengths, each cut to it, fit in `space`. */
export function evenLimit(lengths, space) {
  let left = space;
  for (const [index, length] of lengths.toSorted((a, b) => a - b).entries()) {
    const share = Math.floor(left / (lengths.length - index));
    if (length > share) return Math.max(0, share);
    left -= length;
  }
  return Infinity;
}

/** The start of a tool result that is too long to be read at once. */
export function readableStart(content, limit) {
  const size = textOf(content).length;
  let left = Math.max(0, limit), cut = false;
  const kept = [];
  for (const block of content) {
    if (block?.type !== 'text') { kept.push(block); continue; }
    let text = block.text.slice(0, left);
    if (/[\ud800-\udbff]$/.test(text)) text = text.slice(0, -1);
    cut ||= text.length < block.text.length;
    left -= text.length;
    if (text) kept.push({ ...block, text });
  }
  if (!cut) return null;
  const shown = textOf(kept).length;
  kept.push({ type: 'text', text: `\n\n[This tool result has ${size} characters, more than fits in one request. Only the first ${shown} `
    + `are above. You have NOT read the other ${size - shown}. Do not answer as if you had: call the tool again for the next part `
    + '(a later offset or cursor, a narrower range or query), or say which part was not read.]' });
  return kept;
}

/** Token budgets of one request to a model with this window. */
export function contextBudget(window, output) {
  if (!Number.isInteger(window) || window <= 0) return null;
  const hard = window - Math.min(output || 0, Math.floor(window / 2));
  const threshold = Math.floor(Math.max(hard / 2, Math.min(window * THRESHOLD_RATIO, hard - HEADROOM_TOKENS)));
  return { window, hard, threshold, retain: Math.floor(hard * RETAIN_RATIO), summary: Math.min(SUMMARY_TOKENS, Math.floor(window / 8)) };
}

/** In a small window most answers need less than what is reserved for them. */
const largestRequest = ({ hard, window }) => Math.max(hard, window * 7 / 8);

/** The size of the window, if a refusal names it. Our model service puts the
 * wording of every provider into this one (integration/model_failures.py). */
export const statedWindow = message => Number(/maximum context length is (\d+) tokens/i.exec(message)?.[1]) || Infinity;

/** The messages the user sent, word for word. The first ones usually hold the
 * lasting requirements and the newest ones the current subject, so a long
 * conversation loses its middle first. */
export function quoteMessages(texts, limit = QUOTE_CHARS) {
  const seen = new Set();
  const rows = texts.map(text => clip(text.trim(), QUOTE_MESSAGE_CHARS))
    .filter(text => text && !seen.has(text) && seen.add(text));
  const kept = new Set();
  let used = 0;
  const order = [...rows.keys()];
  for (const index of [...order.slice(0, 3), ...order.slice(3).reverse()]) {
    if (used + rows[index].length > limit) break;
    used += rows[index].length; kept.add(index);
  }
  if (!kept.size) return '';
  const lines = []; let gap = false;
  for (const index of order) {
    if (kept.has(index)) { lines.push(`- ${rows[index]}`); gap = false; }
    else if (!gap) { lines.push(`- [${rows.length - kept.size} messages left out]`); gap = true; }
  }
  return `${QUOTES_OPEN}\nExact earlier messages, oldest first. What they ask for in general (language, format, scope, `
    + `method, facts about the user) still applies unless a later message changed it. Do not answer them again.\n`
    + `${lines.join('\n')}\n${QUOTES_CLOSE}`;
}

/** Only the part of a stored summary that a model wrote. */
export const writtenSummary = summary => Array.isArray(summary)
  ? summary.filter(block => !(block?.type === 'text' && block.text.startsWith(QUOTES_OPEN))) : summary;

/** Shortened copy of the old messages, for when no model can summarize them. */
export function digestMessages(messages, limit) {
  const rows = [];
  let used = 0;
  for (const message of messages.toReversed()) {
    if (message.role === 'system' || message.source?.kind === 'runtime-context') continue;
    const text = textOf(message.content).trim();
    const checkpoint = text.includes(CHECKPOINT_OPEN);
    const calls = (message.content ?? []).filter(block => block?.type === 'tool-call').map(block => block.name);
    const body = [text && clip(text, checkpoint ? limit / 2 : DIGEST_ROW_CHARS), calls.length && `(used ${calls.join(', ')})`]
      .filter(Boolean).join(' ');
    if (!body) continue;
    const row = `- ${checkpoint ? 'summary' : message.role}: ${body}`;
    if (used + row.length > limit) { rows.unshift('- [older messages left out]'); break; }
    used += row.length; rows.unshift(row);
  }
  return `Shortened copy of the earlier conversation (long messages are cut):\n${rows.join('\n')}`;
}

/** pi-ai also reports an overflow when a finished answer used more input than
 * the declared window. The provider accepted that request, and the declared
 * size may only be a default. Keep the answer: the next step compacts. */
export function keepFinishedAnswer(chunk, delivered) {
  const failure = chunk.type === 'finish' && chunk.reason?.kind === 'error' ? chunk.reason.failure : null;
  return delivered && failure?.code === CONTEXT_WINDOW_EXCEEDED_CODE
    && failure.message?.startsWith('pi-ai detected context overflow') ? { ...chunk, reason: { kind: 'stop' } } : chunk;
}

/**
 * @param routeFor - (agent, signal) => the configured route of the coming request, or null.
 * @param outputTokens - route => output tokens that a request on it reserves.
 * @param userText - (agent, event) => what the user wrote in one user message, or ''.
 * @param seedShortened - agent => its session no longer holds the whole conversation that it started from.
 * @param agentOf - session id => its agent.
 */
export function sessionCompaction({ routeFor, outputTokens, userText, seedShortened = () => {}, agentOf = () => {} }) {
  /** Agent -> why its last request failed. */
  const failures = new WeakMap();
  /** Model -> the smallest window that its provider showed by refusing a request, and when. */
  const windows = new Map();
  /** Agent -> the model in `windows` that refused its last request. */
  const refusedBy = new WeakMap();
  /** The signals of the turns whose first request was held back once. */
  const heldBack = new WeakSet();
  return class SessionCompaction extends BasicCompaction {
    /** Agent -> state of the compaction that is running for it. */
    work = new WeakMap();
    /** Agent -> size at which the last optional compaction failed. */
    failedAt = new WeakMap();
    corrections = new WeakMap();

    constructor(ctx, config) {
      // Before the official recovery, which does not pass the reason on.
      ctx.on('agent/request-error', async ({ agent, failure, signal }, next) => {
        failures.set(agent, failure.message);
        const answer = await next();
        // The question failed for its size. The learner may change that before the next one, so it is asked anew.
        if (failure.code === CONTEXT_WINDOW_EXCEEDED_CODE && answer?.kind !== 'retry') windows.delete(refusedBy.get(agent));
        if (!failure.message?.startsWith(NOT_SENT) || signal.aborted) return answer;
        // The service has not refused anything yet. When nothing got shorter it still
        // gets the request, because the declared window may be smaller than the real one.
        this.overflowRetries.delete(agent);
        return { kind: 'retry' };
      });
      // Before the hooks that count a request and record it.
      ctx.on('llm/stream', (payload, next) => {
        const agent = !payload.purpose && payload.signal && !heldBack.has(payload.signal) && agentOf(payload.sessionId);
        return agent ? this.sendIfItFits(agent, payload.signal, next) : next();
      }, { prepend: true });
      super(ctx, config);
    }

    async * sendIfItFits(agent, signal, next) {
      // The service decides when there is no estimate.
      const message = await this.tooLarge(agent, signal).catch(error => { if (!signal.aborted) console.warn('Request size unknown:', error?.message); });
      if (!message) return yield* next();
      heldBack.add(signal);
      yield { type: 'finish', reason: { kind: 'error', failure: { code: CONTEXT_WINDOW_EXCEEDED_CODE, message } } };
    }

    /** Why the first request of a turn cannot fit, or ''. The later ones were measured before their step. */
    async tooLarge(agent, signal) {
      const route = await routeFor(agent, signal);
      if (!route) return '';
      const { nodes, total: size } = this.price(agent.session);
      if (questionAt(nodes) < unreadFrom(nodes)) return '';
      const budget = await this.budgetFor(route, signal);
      return budget && size >= largestRequest(budget) ? `${NOT_SENT} the request has about ${Math.ceil(size)} tokens and leaves too little room for the answer. `
        + `The model's maximum context length is ${budget.window} tokens.` : '';
    }

    /** Budgets of the next request on a route. A request of `size` tokens that
     * the provider refused for its size, with the reason, corrects them. */
    async budgetFor(route, signal, size = Infinity, reason = '') {
      const info = await this.ctx.llm.resolveModelInfo(route.provider, route.model, signal);
      const declared = info.context?.contextWindow ?? Infinity;
      // Every turn has an alias of its own, so the alias does not name the model.
      const { provider, model } = route.resolved_model ?? route;
      const key = JSON.stringify([provider, model, declared]);
      const output = outputTokens(route) ?? info.defaultMaxTokens;
      const stated = statedWindow(reason);
      // An estimate has a fraction: only a part of some messages is sent. A budget is in whole tokens.
      const known = windows.get(key), learned = known && performance.now() - known.at < LEARNED_MS ? known.window : Infinity;
      const window = Math.floor(Math.min(declared, learned, stated, size));
      if (Number.isFinite(size)) windows.set(key, { window, at: performance.now() });
      const budget = contextBudget(window, output);
      // Without a stated size, the window may be much smaller than what was refused.
      return budget && { ...budget, output, key, guessed: Number.isFinite(size) && stated >= size };
    }

    async compactIfNeeded(agent, trigger, signal) {
      const route = await routeFor(agent, signal);
      if (!route) return super.compactIfNeeded(agent, trigger, signal);
      const { session } = agent;
      const forced = trigger === 'context-overflow';
      let sizes = this.price(session);
      const budget = await this.budgetFor(route, signal, ...(forced ? [sizes.total + outputTokens(route), failures.get(agent)] : []));
      if (forced && budget) refusedBy.set(agent, budget.key);
      if (!budget || (!forced && sizes.total < budget.threshold)) return null;
      // Without room for the next request, a failed summary must not end the turn.
      const urgent = forced || sizes.total >= budget.hard;
      let goal = budget.threshold, { retain } = budget;
      // A second refusal leaves only what cannot be left out.
      const again = forced && Boolean(this.overflowRetries.get(agent));
      if (forced) {
        goal = Math.min(goal, sizes.total * (again ? 0.4 : budget.guessed ? GUESS_RATIO : 1));
        retain = again ? 0 : Math.min(retain, sizes.total * RETAIN_RATIO);
      }
      this.shortenUsedResults(session, sizes, goal * RELIEF_RATIO);
      sizes = this.price(session);
      if (sizes.total < goal) return null;
      // Nothing comes before the first question of a session, so there is nothing else to replace.
      const free = sizes.total - sizes.fixed, above = limit => Math.max(0, limit - sizes.fixed);
      const room = again ? above(goal) : budget.guessed ? free / 2
        : RELIEF_RATIO * Math.max(above(budget.hard), above(largestRequest(budget)) / 2);
      if (this.shortenSeed(session, sizes, free - room)) {
        await seedShortened(agent);
        sizes = this.price(session);
        if (sizes.total < goal) return null;
      }
      if (!urgent && sizes.total < (this.failedAt.get(agent) ?? 0) + budget.hard * 0.05) return null;
      const state = { route, budget, digest: false };
      this.work.set(agent, state);
      try {
        const result = await this.reduce(agent, state, { sizes, goal, retain, urgent }, signal);
        this.failedAt.delete(agent);
        return result;
      } catch (error) {
        if (!signal?.aborted) this.failedAt.set(agent, sizes.total);
        throw error;
      } finally {
        this.work.delete(agent);
        if (!signal?.aborted) this.shortenNewResults(session, forced ? goal : budget.hard, goal);
      }
    }

    /** Replace the text of one tool result or question in the session. */
    replaceMessage(session, node, content) {
      const original = session.deriveEventMessage(node.event), message = freezeMessage({ ...original, content });
      session.append('compaction/prune', { shadowedRange: { start: node.seq, end: node.seq }, shadowedSeqs: [node.seq],
        shadowedTokenCount: this.ctx.tokenMeter.estimateMessage(original) });
      session.append(node.event.type, node.event.type === 'user/message' ? message : { ...node.event.data, message },
        { surfaceOp: { op: 'replace', startSeq: node.seq, endSeq: node.seq }, sourceEventSeqs: [node.seq] });
    }

    /** Shorten results that the model has already used, the oldest ones first,
     * until the request is expected to be smaller than `goal`. */
    shortenUsedResults(session, { nodes, scale, total: size }, goal) {
      const pruner = this.ctx.get('toolResultPruner');
      if (!pruner) return;
      for (const node of nodes.slice(0, unreadFrom(nodes))) {
        if (size < goal) return;
        if (node.event.type !== 'tool/result') continue;
        const { content } = session.deriveEventMessage(node.event);
        const pruned = pruner.pruneContent(content);
        if (!pruned) continue;
        size -= node.tokens * scale * (1 - textOf(pruned).length / textOf(content).length);
        this.replaceMessage(session, node, pruned.map(block => block.type === 'text'
          ? { ...block, text: block.text.replace(PRUNE_MARKER, USED_RESULT_MARKER) } : block));
      }
    }

    /** Keep fewer messages of the earlier conversation in the question that is
     * being answered, so that the request is expected to lose `excess` tokens. */
    shortenSeed(session, { nodes, scale }, excess) {
      const node = nodes[questionAt(nodes)];
      if (!node) return false;
      const { content } = session.deriveEventMessage(node.event);
      // Only the runtime data in front of the learner's words can hold it.
      const text = content.length > 1 && content[0].type === 'text' && content[0].text.endsWith(BEFORE_QUESTION) ? content[0].text : '';
      const seed = SEED.exec(text)?.[0];
      if (!seed) return false;
      const perChar = (1 / 4 + denseTokens(seed) / seed.length) * scale;
      const shorter = shorterSeed(seed, Math.floor(seed.length - excess / perChar));
      if (!shorter) return false;
      this.replaceMessage(session, node, [{ ...content[0], text: text.replace(SEED, () => shorter) }, ...content.slice(1)]);
      return true;
    }

    /** Cut results that the model has not read yet, only if a request larger than
     * `limit` would be the alternative. Short ones stay whole. */
    shortenNewResults(session, limit, goal) {
      const { nodes, scale, total: size } = this.price(session);
      if (size < limit) return;
      const results = nodes.slice(unreadFrom(nodes)).filter(node => node.event.type === 'tool/result')
        .map(node => ({ node, content: session.deriveEventMessage(node.event).content }))
        .map(item => ({ ...item, chars: textOf(item.content).length })).filter(item => item.chars > MIN_RESULT_CHARS);
      const chars = results.reduce((sum, item) => sum + item.chars, 0);
      if (!chars) return;
      const perChar = results.reduce((sum, item) => sum + item.node.tokens * scale, 0) / chars;
      const most = Math.max(MIN_RESULT_CHARS, evenLimit(results.map(item => item.chars), chars - (size - goal) / perChar));
      for (const { node, content } of results) {
        const start = readableStart(content, most);
        if (start) this.replaceMessage(session, node, start);
      }
    }

    /** Replace old messages until the next request is smaller than `goal`. */
    async reduce(agent, state, { sizes, goal, retain, urgent }, signal) {
      const { session } = agent;
      const { fixed, scale } = sizes;
      // Tokens that one summary request has for the messages it reads.
      const space = () => Math.max(MIN_REGION_TOKENS, state.budget.window - state.budget.summary - HEADROOM_TOKENS - fixed);
      let readable = space(), room = readable, splits = 0, result = null;
      for (let pass = 0; pass < MAX_PASSES; pass += 1) {
        const nodes = this.price(session).nodes.map(node => ({ ...node, tokens: node.tokens * scale }));
        if (pass && fixed + total(nodes) < goal) return result;
        if (!pass) room = Math.max(readable, Math.ceil((total(nodes) - retain) / MAX_SUMMARIES));
        const range = selectRange(session, nodes, { retain, room, least: urgent ? MIN_REGION_TOKENS / 4 : MIN_REGION_TOKENS });
        if (!range) return result;
        Object.assign(state, { end: range.end, question: range.question, chars: range.heuristic * 4,
          readable, region: range.tokens });
        try {
          result = await this.compactRegion(range.start, range.end, agent, signal);
          state.digest = false;
        } catch (error) {
          if (signal?.aborted) throw error;
          if (state.digest) { if (result) return result; throw error; }
          if (error?.code === CONTEXT_WINDOW_EXCEEDED_CODE && splits < 3) {
            splits += 1;
            const read = Math.min(readable, range.tokens);
            state.budget = await this.budgetFor(state.route, signal, fixed + read + state.budget.summary, error.message);
            const { guessed, threshold } = state.budget;
            readable = Math.min(space(), guessed ? Math.floor(read / 2 ** splits) : read);
            goal = Math.min(goal, threshold * (guessed ? GUESS_RATIO : 1));
          } else if (urgent) state.digest = true;
          else throw error;
        }
      }
      return result;
    }

    async summarize(input, agent, signal) {
      const state = this.work.get(agent);
      const route = state?.route ?? await routeFor(agent, signal);
      const { question } = state ?? {};
      input = { ...input, messages: withoutRepeatedTasks(withoutSuperseded(input.messages)) };
      // A replacement must be smaller than what it replaces.
      const space = Math.floor((state?.chars ?? Infinity) / 4);
      // The question that is being answered stays in the history itself.
      const quotes = question ? '' : quoteMessages(this.userTexts(agent, state?.end), Math.min(QUOTE_CHARS, space));
      const appended = quotes ? [{ type: 'text', text: quotes }] : [];
      if (state?.digest) {
        const text = digestMessages(input.messages, Math.min(DIGEST_CHARS, space * 2));
        return { summary: [{ type: 'text', text }, ...appended], provider: route.provider, model: route.model };
      }
      if (question) {
        const at = input.messages[0]?.role === 'system' ? 1 : 0;
        input = { ...input, messages: input.messages.toSpliced(at, 0, agent.session.deriveEventMessage(question)) };
      }
      if (state?.region > state?.readable) input = { ...input, messages: shortenMessages(input.messages, state.readable / state.region) };
      const limit = AbortSignal.timeout(SUMMARY_TIMEOUT_MS);
      const view = !route ? this : Object.create(this, { config: { value: { ...this.config,
        summarizationProvider: route.provider, summarizationModel: route.model,
        ...(state ? { maxTokens: state.budget.summary } : {}) } } });
      const result = await super.summarize.call(view, input, agent, signal ? AbortSignal.any([signal, limit]) : limit);
      return { ...result, summary: [...result.summary, ...appended] };
    }

    /** What the user wrote up to one position, from the complete session record. */
    userTexts(agent, end = Infinity) {
      const events = agent.session.snapshotEvents().filter(event => event.type === 'user/message' && event.seq <= end
        && event.data.source?.kind === 'user');
      const sent = withoutRepeatedTasks(events.map(event => event.data));
      return events.map((event, index) => userText(agent, { ...event, data: sent[index] }) ?? '');
    }

    /** Size of the next request (`total`), of what every request repeats
     * (`fixed`), and of each message after the system prompt. `scale` turns the
     * sizes of messages into the tokens that the provider reported. */
    price(session) {
      const measured = this.ctx.tokenMeter.measure(session);
      const reported = measured.baseline.kind === 'usage';
      const known = this.corrections.get(session) ?? new Map();
      this.corrections.set(session, known);
      const nodes = [], events = measured.nodes.map(node => session.eventAt(node.seq));
      // An answer without any text or tool call is in the session, but it is no message.
      const messages = events.map(event => session.deriveEventMessage(event) ?? NO_MESSAGE), sent = shareSent(messages);
      let extra = 0, fixed = Math.ceil(JSON.stringify(session.requestHeader()?.tools ?? '').length / 4);
      for (const [index, node] of measured.nodes.entries()) {
        const event = events[index];
        if (!known.has(node.seq)) known.set(node.seq, denseTokens(textOf(messages[index].content)));
        const more = known.get(node.seq), tokens = (node.tokens + more) * sent[index];
        // Reported usage already contains the exact size up to the last answer.
        extra = reported ? event.type === 'assistant/message' ? 0 : extra + more : extra + tokens - node.tokens;
        if (index === 0 && event.type === 'system/message') fixed += tokens;
        else nodes.push({ seq: node.seq, event, tokens, heuristic: node.heuristicTokens });
      }
      const size = measured.totalTokens + extra;
      const scale = reported && nodes.length ? Math.min(4, Math.max(0.5, (size - fixed) / total(nodes))) : 1;
      return { nodes, fixed, scale, total: size };
    }
  };
}

const NO_MESSAGE = { role: '', content: [] };

const total = nodes => nodes.reduce((sum, node) => sum + node.tokens, 0);

/** Index of the first message that no model has answered yet. */
const unreadFrom = nodes => nodes.findLastIndex(node => node.event.type === 'assistant/message') + 1;

/** Index of the newest question of the learner, or -1. */
const questionAt = nodes => nodes.findLastIndex(({ event }) => event.type === 'user/message' && event.data.source?.kind === 'user');

/** The same messages with the long texts and tool arguments cut, so that
 * together they keep about `ratio` of their size. The system prompt stays. */
export function shortenMessages(messages, ratio) {
  const own = message => message.role !== 'system';
  const long = block => block?.type === 'tool-call' ? block.arguments : ['text', 'reasoning'].includes(block?.type) ? block.text : '';
  const lengths = messages.filter(own).flatMap(message => message.content ?? []).map(block => long(block).length);
  const most = evenLimit(lengths, lengths.reduce((sum, length) => sum + length, 0) * ratio * 0.95);
  const cut = block => long(block).length <= most ? block
    // The arguments must stay valid JSON.
    : block.type === 'tool-call' ? { ...block, arguments: JSON.stringify({ shortened: clip(block.arguments, most) }) }
      : { ...block, text: clip(block.text, most) };
  return messages.map(message => own(message) ? freezeMessage({ ...message, content: (message.content ?? []).map(cut) }) : message);
}

const isCheckpoint = node => textOf(node.event.data.content).includes(CHECKPOINT_OPEN);

/** The next messages to replace: the oldest ones, but not the newest `retain`
 * tokens, at most `room` tokens at once, and never half of a tool call. The
 * question that is being answered always stays. What came before it goes
 * first, then the work already done for it. */
function selectRange(session, nodes, { retain, room, least }) {
  let keep = nodes.length, kept = 0;
  while (keep > 0 && (keep === nodes.length || kept + nodes[keep - 1].tokens <= retain)) kept += nodes[--keep].tokens;
  // Results that no model has read yet stay, with the message that asked for them.
  const unread = unreadFrom(nodes);
  if (nodes.slice(unread).some(node => node.event.type === 'tool/result')) keep = Math.min(keep, Math.max(0, unread - 1));
  const asked = questionAt(nodes);
  const spans = asked < 0 || asked >= keep ? [[0, keep]] : [[0, asked], [asked + 1, keep]];
  for (const [first, last] of spans) {
    const balanced = index => toolPairingBalancedBefore(session, nodes[index].seq);
    let stop = last;
    while (stop > first && stop < nodes.length && !balanced(stop)) stop -= 1;
    const next = index => { do index += 1; while (index < stop && !balanced(index)); return index; };
    let end = first, tokens = 0;
    while (end < stop) {
      const group = next(end);
      const size = total(nodes.slice(end, group));
      // A single group larger than the room cannot be split: take it whole.
      // Replacing a lone summary gains nothing: take the next group as well.
      if (end > first && tokens + size > room && !(end === first + 1 && isCheckpoint(nodes[first]))) break;
      end = group; tokens += size;
    }
    if (tokens < least || (end === first + 1 && isCheckpoint(nodes[first]))) continue;
    const chosen = nodes.slice(first, end);
    return { start: chosen[0].seq, end: chosen.at(-1).seq, count: chosen.length, tokens,
      heuristic: chosen.reduce((sum, node) => sum + node.heuristic, 0),
      question: first > asked && asked >= 0 ? nodes[asked].event : null };
  }
  return null;
}
