/** What a model holds that runs in Ollama (ADR 0036).
 *
 * Ollama gives a model 4,096 tokens on most computers, whatever the model could
 * hold, and its Chat Completions endpoint does not let the caller ask for more.
 * One question of DeepSteam needs about 10,000. Newer versions refuse rules that
 * do not fit, but every version leaves out the older messages without a word,
 * older ones also the middle of the rules, and answers as if nothing was
 * missing. So the Host asks for the size and refuses what cannot fit itself, in
 * the words of a provider. Then a long conversation is shortened as for every
 * other model, and the learner is told how to raise the size.
 */
import { fetch } from 'undici';
import { ProviderError } from './model_failures.mjs';
import { wayOut } from './model_network.mjs';
import { requestTokens } from './token_estimate.mjs';

/** Ollama's own port. A connection is often set up as "OpenAI compatible", so its name says nothing. On any other port
 * Ollama is known by the signature under each of its answers: nobody else is asked anything for it. */
const PORT = '11434', SIGNATURE = 'fp_ollama';
const LOOK_MS = 2_000;
/** The size of a request is an estimate, and the answer needs room as well. */
const FULL = 0.9;

const signed = new Set();
const isOllama = url => { try { const { port, origin } = new URL(url); return port === PORT || signed.has(origin); } catch { return false; } };
/** Who signed an answer. True when it is the first that shows Ollama here: its question was not measured. */
export function showsOllama(url, signature) {
  if (signature !== SIGNATURE || isOllama(url)) return false;
  signed.add(new URL(url).origin);
  return true;
}
/** Whether a request to this address may be cut. Texts for an index are not one conversation. */
export const mayBeCut = url => isOllama(url) && /\/(?:chat\/completions|responses)$/.test(new URL(url).pathname);
/** Ollama lists `qwen3` as `qwen3:latest`. */
const tagged = name => /:[^/]*$/.test(name) ? name : `${name}:latest`;

/** Its answer, or null: an unknown size must not keep a question back. */
async function asked(url, path, { body, network, headers, signal, limit }) {
  try {
    const response = await fetch(new URL(path, url), { method: body ? 'POST' : 'GET', dispatcher: wayOut(network ?? {}),
      headers: { ...headers, 'Content-Type': 'application/json' }, ...(body ? { body: JSON.stringify(body) } : {}),
      signal: AbortSignal.any([signal, limit && AbortSignal.timeout(limit)].filter(Boolean)) });
    return response.ok ? await response.json() : (await response.body?.cancel(), null);
  } catch { signal?.throwIfAborted(); return null; }
}

/** The tokens that `model` holds now: 0 when it is not loaded, null when Ollama does not say. */
async function loadedWindow(url, model, options = {}) {
  const running = await asked(url, '/api/ps', { ...options, limit: LOOK_MS });
  if (!Array.isArray(running?.models)) return null;
  const found = running.models.find(item => [item?.name, item?.model].includes(tagged(model)));
  return !found ? 0 : Number.isSafeInteger(found.context_length) ? found.context_length : null;
}

/** The window for the budget of a turn: what the learner has set in Ollama by now, when the model is loaded. */
export async function windowNow({ base_url, shape, keys, ...connection }, declared, signal) {
  const window = isOllama(base_url) ? await loadedWindow(base_url, shape.model, { ...withKey(connection, keys[0]), signal }) : null;
  return window ? Math.min(window, declared ?? Infinity) : declared;
}
export const withKey = ({ headers, network }, key) => ({ network, headers: { ...headers, Authorization: `Bearer ${key}` } });

/** Refuse a request that this model cannot hold. The size is known once the model is loaded, which the answer needs anyway. */
export async function refuseWhatIsCut(url, request, options = {}) {
  if (!mayBeCut(url) || typeof request?.model !== 'string') return;
  const size = requestTokens(request);
  let window = await loadedWindow(url, request.model, options);
  if (window === 0 && await asked(url, '/api/generate', { ...options, body: { model: request.model } }))
    window = await loadedWindow(url, request.model, options);
  if (window && size >= window * FULL)
    throw new ProviderError(`This model's maximum context length is ${window} tokens. This request has about ${size}.`, { status: 400 });
}
