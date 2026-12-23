/** Report every model call of the Host to the one usage record (ADR 0101).
 *
 * The record is the backend's `usage.sqlite3`. A call carries the id of its live
 * stream, which the history of the turn uses as well, so it is counted once.
 * Only names, times and numbers are sent, never text.
 */
const KEPT = 2000;
const count = value => Number.isSafeInteger(value) && value > 0 ? value : 0;
const lengthOf = value => typeof value === 'string' ? value.length : value == null ? 0
  : Array.isArray(value) ? value.reduce((sum, item) => sum + lengthOf(item), 0)
    // The size of a picture says nothing about its tokens.
    : typeof value === 'object' && value.type !== 'image' ? lengthOf(value.text) + lengthOf(value.content) + lengthOf(value.arguments) : 0;

/** Token counts under the names of the usage record, or null when the provider gave none. */
export function tokenCounts(usage) {
  if (!usage) return null;
  const prompt = count(usage.inputTokens) + count(usage.cacheReadTokens) + count(usage.cacheWriteTokens), output = count(usage.outputTokens);
  const total = count(usage.totalTokens) || prompt + output;
  if (!total) return null;
  const optional = { cache_read_input_tokens: usage.cacheReadTokens, cache_creation_input_tokens: usage.cacheWriteTokens, reasoning_tokens: usage.reasoningTokens };
  return { prompt_tokens: prompt, completion_tokens: output, total_tokens: total,
    ...Object.fromEntries(Object.entries(optional).filter(([, value]) => Number.isSafeInteger(value) && value >= 0)) };
}

export class ModelCalls {
  #waiting = []; #sending = null; #timer = null; #delay;
  /** @param send - `(calls) => Promise`, rejects while the record cannot be reached. */
  constructor(send, { delay = 5000 } = {}) { this.send = send; this.#delay = delay; }

  /** Measure one call: `chunk(value)` for each part of its stream, `end()` when the stream has closed. */
  begin(call, messages) {
    const started = Date.now(), clock = performance.now();
    let first = null, last = null, output = 0, usage = null, status = 'interrupted', ended = false;
    return {
      chunk: value => {
        if (value.type === 'usage') usage = value.usage;
        else if (value.type === 'finish') {
          status = value.reason?.kind === 'error' ? 'failed' : value.reason?.kind === 'aborted' ? 'interrupted' : 'completed';
        } else {
          const text = value.type === 'tool-call-delta' ? value.argumentsDelta : ['text-delta', 'reasoning-delta'].includes(value.type) ? value.text : '';
          if (text) { last = performance.now(); first ??= last; output += text.length; }
        }
      },
      end: () => {
        if (ended) return;
        ended = true;
        const reported = tokenCounts(usage), seconds = first === null ? 0 : (last - first) / 1000;
        // A provider bills nothing for a call that it refused.
        const prompt = reported || status === 'failed' && !output ? 0 : Math.ceil(lengthOf(messages) / 3.5), completion = Math.floor(output / 3.5);
        const counts = reported ?? { prompt_tokens: prompt, completion_tokens: completion, total_tokens: prompt + completion };
        this.#report({ ...call, started_at: started / 1000, status, estimated: !reported, ...counts,
          duration_seconds: (performance.now() - clock) / 1000, ttft_seconds: first === null ? null : (first - clock) / 1000,
          generation_seconds: seconds || null });
      },
    };
  }

  #report(call) {
    this.#waiting.push(call);
    if (this.#waiting.length > KEPT) this.#waiting.shift();
    void this.flush();
  }

  /** Send what is waiting. A call stays here until the record has it: writing it twice changes nothing. */
  flush() {
    clearTimeout(this.#timer);
    return this.#sending ??= (async () => {
      try {
        while (this.#waiting.length) {
          const batch = this.#waiting.slice(0, 100);
          await this.send(batch);
          this.#waiting = this.#waiting.filter(call => !batch.includes(call));
        }
      } catch (error) {
        console.warn(`Usage record not reached code=${error?.code ?? error?.name} waiting=${this.#waiting.length}`);
        this.#timer = setTimeout(() => void this.flush(), this.#delay);
        this.#timer.unref?.();
      } finally { this.#sending = null; }
    })();
  }
}
