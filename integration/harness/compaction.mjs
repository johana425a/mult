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
 *   of the old messages takes its place, so the conversation is never stuck.
 *
 * Each summary also carries the learner's own messages word for word, so a
 * requirement from the first turn does not depend on the summary (ADR 0030).
 */
import BasicCompaction from '@deepseek-ai/dsh-compaction-basic';
import { toolPairingBalancedBefore } from '@deepseek-ai/dsh-compaction';
import { CONTEXT_WINDOW_EXCEEDED_CODE, IMAGE_OFFLOAD_REQUIRED_CODE } from '@deepseek-ai/dsh-llm';

const THRESHOLD_RATIO = 0.8;
const RETAIN_RATIO = 0.16;
const HEADROOM_TOKENS = 1024;
const SUMMARY_TOKENS = 8192;
const SUMMARY_TIMEOUT_MS = 120000;
// Not worth a model call: the fixed instructions alone may exceed a small window.
const MIN_REGION_TOKENS = 2048;
const MAX_PASSES = 12;
const QUOTE_CHARS = 8000;
const QUOTE_MESSAGE_CHARS = 800;
const DIGEST_CHARS = 24000;
const DIGEST_ROW_CHARS = 800;
const QUOTES_OPEN = '<earlier-messages-from-the-user>';
const QUOTES_CLOSE = '</earlier-messages-from-the-user>';
const CHECKPOINT_OPEN = '<compacted-summary>';

const textOf = content => (content ?? []).filter(block => block?.type === 'text').map(block => block.text).join('\n');
const clip = (text, limit) => text.length <= limit ? text
  : `${text.slice(0, Math.ceil(limit * 0.7))} [...] ${text.slice(-Math.floor(limit * 0.3))}`;

/** The official meter counts four characters per token. A Chinese character
 * costs more than half a token, so Chinese text needs a correction. */
export function denseTokens(text) {
  const dense = text.match(/[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]/gu)?.length ?? 0;
  return Math.ceil(dense * 0.35);
}

/** Token budgets of one request to a model with this window. */
export function contextBudget(window, output) {
  if (!Number.isInteger(window) || window <= 0) return null;
  const hard = window - Math.min(output || 0, Math.floor(window / 2));
  const threshold = Math.floor(Math.max(hard / 2, Math.min(window * THRESHOLD_RATIO, hard - HEADROOM_TOKENS)));
  return { hard, threshold, retain: Math.floor(hard * RETAIN_RATIO), summary: Math.min(SUMMARY_TOKENS, Math.floor(window / 8)) };
}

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
 */
export function sessionCompaction({ routeFor, outputTokens, userText }) {
  return class SessionCompaction extends BasicCompaction {
    /** Agent -> state of the compaction that is running for it. */
    work = new WeakMap();
    /** Agent -> size at which the last optional compaction failed. */
    failedAt = new WeakMap();
    corrections = new WeakMap();

    async compactIfNeeded(agent, trigger, signal) {
      const route = await routeFor(agent, signal);
      if (!route) return super.compactIfNeeded(agent, trigger, signal);
      const { session } = agent;
      const info = await this.ctx.llm.resolveModelInfo(route.provider, route.model, signal);
      const forced = trigger === 'context-overflow';
      const sizes = this.price(session);
      const budget = contextBudget(info.context?.contextWindow, outputTokens(route) ?? info.defaultMaxTokens)
        ?? (forced ? contextBudget(sizes.total, 0) : null);
      if (!budget || (!forced && sizes.total < budget.threshold)) return null;
      // Without room for the next request, a failed summary must not end the turn.
      const urgent = forced || sizes.total >= budget.hard;
      if (!urgent && sizes.total < (this.failedAt.get(agent) ?? 0) + budget.hard * 0.05) return null;
      this.ctx.get('toolResultPruner')?.pruneSession(session);
      let goal = budget.threshold, { retain } = budget;
      if (forced) {
        // The provider refused this size, so its window may be smaller than
        // declared. A second refusal leaves only what cannot be left out.
        const again = Boolean(this.overflowRetries.get(agent));
        goal = Math.min(goal, sizes.total * (again ? 0.4 : 0.7));
        retain = again ? 0 : Math.min(retain, sizes.total * RETAIN_RATIO);
      }
      const state = { route, budget, digest: false };
      this.work.set(agent, state);
      try {
        const result = await this.reduce(agent, state, { sizes, goal, retain, urgent }, signal);
        this.failedAt.delete(agent);
        return result;
      } catch (error) {
        if (!signal?.aborted) this.failedAt.set(agent, sizes.total);
        throw error;
      } finally { this.work.delete(agent); }
    }

    /** Replace old messages until the next request is smaller than `goal`. */
    async reduce(agent, state, { sizes, goal, retain, urgent }, signal) {
      const { session } = agent;
      const { fixed, scale } = sizes;
      let room = Math.max(MIN_REGION_TOKENS, state.budget.hard - state.budget.summary - HEADROOM_TOKENS - fixed);
      let splits = 0, result = null;
      for (let pass = 0; pass < MAX_PASSES; pass += 1) {
        const nodes = this.price(session).nodes.map(node => ({ ...node, tokens: node.tokens * scale }));
        if (pass && fixed + total(nodes) < goal) return result;
        const range = selectRange(session, nodes, { retain, room, least: urgent ? MIN_REGION_TOKENS / 4 : MIN_REGION_TOKENS });
        if (!range) return result;
        Object.assign(state, { end: range.end, question: range.question, chars: range.heuristic * 4 });
        try {
          result = await this.compactRegion(range.start, range.end, agent, signal);
          state.digest = false;
        } catch (error) {
          if (signal?.aborted) throw error;
          if (state.digest) { if (result) return result; throw error; }
          if (error?.code === CONTEXT_WINDOW_EXCEEDED_CODE && splits < 3 && range.count > 1) {
            splits += 1; room = Math.floor(Math.min(room, range.tokens) / 2);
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
      const limit = AbortSignal.timeout(SUMMARY_TIMEOUT_MS);
      const view = !route ? this : Object.create(this, { config: { value: { ...this.config,
        summarizationProvider: route.provider, summarizationModel: route.model,
        ...(state ? { maxTokens: state.budget.summary } : {}) } } });
      const result = await super.summarize.call(view, input, agent, signal ? AbortSignal.any([signal, limit]) : limit);
      return { ...result, summary: [...result.summary, ...appended] };
    }

    /** What the user wrote up to one position, from the complete session record. */
    userTexts(agent, end = Infinity) {
      return agent.session.snapshotEvents().filter(event => event.type === 'user/message' && event.seq <= end
        && event.data.source?.kind === 'user').map(event => userText(agent, event) ?? '');
    }

    /** Size of the next request (`total`), of what every request repeats
     * (`fixed`), and of each message after the system prompt. `scale` turns the
     * sizes of messages into the tokens that the provider reported. */
    price(session) {
      const measured = this.ctx.tokenMeter.measure(session);
      const reported = measured.baseline.kind === 'usage';
      const known = this.corrections.get(session) ?? new Map();
      this.corrections.set(session, known);
      const nodes = [];
      let extra = 0, fixed = Math.ceil(JSON.stringify(session.requestHeader()?.tools ?? '').length / 4);
      for (const [index, node] of measured.nodes.entries()) {
        const event = session.eventAt(node.seq);
        if (!known.has(node.seq)) known.set(node.seq, denseTokens(textOf(session.deriveEventMessage(event)?.content)));
        const more = known.get(node.seq);
        // Reported usage already contains the exact size up to the last answer.
        extra = reported && event.type === 'assistant/message' ? 0 : extra + more;
        if (index === 0 && event.type === 'system/message') fixed += node.tokens + more;
        else nodes.push({ seq: node.seq, event, tokens: node.tokens + more, heuristic: node.heuristicTokens });
      }
      const size = measured.totalTokens + extra;
      const scale = reported && nodes.length ? Math.min(4, Math.max(0.5, (size - fixed) / total(nodes))) : 1;
      return { nodes, fixed, scale, total: size };
    }
  };
}

const total = nodes => nodes.reduce((sum, node) => sum + node.tokens, 0);
const isCheckpoint = node => textOf(node.event.data.content).includes(CHECKPOINT_OPEN);

/** The next messages to replace: the oldest ones, but not the newest `retain`
 * tokens, at most `room` tokens at once, and never half of a tool call. The
 * question that is being answered always stays. What came before it goes
 * first, then the work already done for it. */
function selectRange(session, nodes, { retain, room, least }) {
  let keep = nodes.length, kept = 0;
  while (keep > 0 && (keep === nodes.length || kept + nodes[keep - 1].tokens <= retain)) kept += nodes[--keep].tokens;
  const asked = nodes.findLastIndex(node => node.event.type === 'user/message' && node.event.data.source?.kind === 'user');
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
