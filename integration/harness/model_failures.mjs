/** Name what went wrong with a model call, in one way for every provider (ADR 0101).
 *
 * The same codes and sentences as integration/model_failures.py, which still
 * serves the connections that the backend calls. Both run the same examples:
 * tests/fixtures/model_failures.json.
 */
import { awake } from './awake.mjs';

/** What a provider or the network answered: `status` when there was one, `text` as it was sent. */
export class ProviderError extends Error {
  constructor(text, { status = null, headers = null, network = false, cause } = {}) {
    super(String(text || 'Model request failed').slice(0, 2000), { cause });
    this.name = 'ProviderError';
    this.status = status;
    this.text = String(text ?? '');
    this.retryAfter = seconds(headers?.get?.('retry-after'));
    this.network = network;
  }
}

/** A failure under its public name. The message never repeats the provider's own text. */
export class ModelFailure extends Error {
  constructor(details, cause) { super(details.message, { cause }); this.name = 'ModelFailure'; this.details = details; this.code = details.code; }
}

const seconds = value => { const number = Number.parseFloat(value); return Number.isFinite(number) && number >= 0 ? number : null; };
const any = (text, words) => words.some(word => text.includes(word));
const CERTIFICATE = /^(?:CERT_|DEPTH_ZERO_|SELF_SIGNED_|UNABLE_TO_(?:GET|VERIFY)_|ERR_TLS_)/;
export const isCertificateCode = code => CERTIFICATE.test(code ?? '');
const CONTEXT_LIMITS = [
  /maximum context length(?: of| is)?\s*\(?([\d,]+)/i,
  /\bn_ctx\W{1,5}([\d,]+)/i,
  /context length of only ([\d,]+)/i,
  /(?:maximum (?:prompt|model|allowed input) length|maximum number of tokens allowed|configured limit|context (?:length|window|size)|token limit|exceeds the limit)(?: of| is|:)?\s*\(?([\d,]+)/i,
  /input length should be \[\d+,\s*([\d,]+)\]/i,
  /([\d,]+)(?: tokens?)? maximum\b/i,
  /_tokens\b.{0,60}max_seq_len\s*\(?([\d,]+)/i,
  /max_model_seq_len\w*, [\d,]+ vs ([\d,]+)/i,
  /context limit: [\d,]+ \+ [\d,]+ > ([\d,]+)/i,
];

/** The window that a provider names when it refuses a text that is too long. */
export function statedContextLimit(text) {
  for (const pattern of CONTEXT_LIMITS) {
    const digits = pattern.exec(text)?.[1].replaceAll(',', '');
    if (digits) return Number(digits);
  }
  return null;
}

const missingModel = text => /\bmodel\b[^\n]{0,160}?\b(?:not exist|not found|not available)\b|not found the model|\bunknown model\b|模型不存在/i.test(text);
/** How providers say it without the usual words: GLM, SiliconFlow, Volcengine, Alibaba Cloud, Gemini, xAI,
 * Kimi, Claude, Groq, vLLM, llama.cpp. They speak of the text, so a picture beside it changes nothing.
 * The same as in deeptutor/services/llm/turn_recovery.py. */
const TOO_LONG = new RegExp('prompt (?:exceeds max length|超长)|(?:prompt_|total_|input)token\\w*\\W.{0,60}max_(?:model_)?seq_len'
  + '|(?:prompt |input )token count.{0,40}exceeds|(?:model token|token length exceed model) limit'
  + '|maximum (?:prompt|model|allowed input) length|range of input length|max message tokens'
  + '|reduce the length of (?:the|your) (?:messages|prompt|input)|context (?:size|limit)|max input characters'
  + '|(?:输入|提示词|内容)(?:超长|过长)|上下文(?:长度|窗口)?.{0,6}(?:超|过长)|超[过出].{0,12}上下文', 'i');
const tooLong = text => TOO_LONG.test(text) || (/\b413\b/.test(text) || any(text, ['context length', 'context_length', 'context window', 'maximum context', 'too many tokens',
  'prompt is too long', 'too large', 'too long']))
  && !any(text, ['image', 'vision', 'multimodal', 'multi-modal', 'picture']);
/** The rules and tools of DeepSteam alone need about 10,000 tokens. */
const SMALL_WINDOW = 16_000;
/** Ollama, LM Studio and llama.cpp, where the learner sets the size. The same as in integration/model_failures.py. */
const SET_BY_THE_LEARNER = ['larger context length', 'try increasing it', 'model_window_too_small'];
/** A model that reads no pictures: Ollama, DeepSeek, OpenRouter, vLLM, xAI, OpenAI, SiliconFlow, GLM. */
const NO_PICTURES = new RegExp('model_vision_unsupported|(?:does not|doesn\'t) support (?:the )?(?:vision|images?\\b(?! (?:larger|bigger|above|over|in|of|with))|image[ _-]?(?:input|content|url)|multi-?modal)'
  + '|image(?:_url|s| inputs?| content)?[\'"`]? (?:is |are )?not (?:supported|enabled)'
  + '|no endpoints found that support image input|image_url is only supported by|unknown variant [\'"`]image_url'
  + '|missing data required for image input|at most 0 image|not a (?:multi-?modal|vision) model|not a vlm\\b'
  + '|content(?:\\[\\d+\\])?\\.type[^\\n]*取值范围\\W*text\\W*\\]|不支持 ?(?:图片|图像|视觉|多模态)');
export const readsNoPictures = text => NO_PICTURES.test(String(text ?? '').toLowerCase());
/** What the learner's agent gets; the name in front is how every later layer knows it. */
export const WITHOUT_SIGHT = 'MODEL_VISION_UNSUPPORTED: The selected model does not read pictures. Choose one that does, or ask without the picture.';
/** The address of the website of a service, or one with a part too much: a relay answers it with its start page and the
 * status 200, others with the 404 or 405 of their web server. The same as in deeptutor/services/llm/turn_recovery.py. */
const NO_SERVICE = /invalid url \(|404 page not found|404 not_found|cannot post \/|<!doctype html|<html/;
export const WRONG_ADDRESS = 'MODEL_ADDRESS_WRONG: There is no model service at the address of this connection. In model settings, enter the base URL from the documentation of the provider; it usually ends in /v1.';
const noServiceThere = (status, text) => text.includes('model_address_wrong') || status === 405 || status === 404 && NO_SERVICE.test(text);
/** Refusals because of the place that a request comes from, with a key that is in order: OpenAI, Claude, Gemini, Groq,
 * OpenRouter, Cloudflare, relays that tie a key to addresses; and the protection of a website, in the words of Cloudflare,
 * Alibaba Cloud and BaoTa. The same as in deeptutor/services/llm/turn_recovery.py. */
const ACCESS_BLOCKED = new RegExp('model_access_blocked|unsupported_country|country, region, or territory not supported|user location is not supported|unsupported_location'
  + '|not (?:currently )?(?:available|supported) in your (?:country|region|location)|unavailable in this region'
  + '|check your network settings|denied by security policy|request not allowed(?! (?:for|by|with|in|on)\\b)|不在令牌允许访问'
  + '|your request was blocked(?! (?:by|due|because|for)\\b)|you have been blocked|just a moment\\.\\.\\.|error code: 10(?:0[6-9]|1[0-2]|20)\\b'
  + '|访问被阻断|网站管理员设置拦截');
export const BLOCKED = 'MODEL_ACCESS_BLOCKED: The model service takes no requests from this network, or the protection of its website stopped this one. The API key is not the reason. Check where the proxy or VPN leads, or choose a model of another service.';
/** Whoever checks a key answers in JSON. A web page comes from what stands before the service; the bare page of nginx does
 * not say what for. */
const accessBlocked = (status, text) => status === 451 || ACCESS_BLOCKED.test(text)
  || status === 403 && /<!doctype html|<html/.test(text) && !/<center>(?:nginx|openresty)/.test(text);
/** MiniMax's own numbers, and the status that others give the same refusal. */
const MINIMAX = { 1000: 500, 1001: 504, 1002: 429, 1004: 401, 1008: 402, 1013: 500, 1024: 500, 1033: 500, 1039: 429, 1041: 429, 1045: 429,
  2022: 404, 2045: 429, 2046: 429, 2047: 429, 2049: 401, 2053: 402, 2064: 503, 2066: 504 };

/** The status that an answer means, when a service refuses with the status 200: MiniMax in `base_resp`, GLM and others with
 * `code` and `msg`. Null for a real answer. The same as in integration/model_failures.py. */
export function refusalStatus(answer) {
  if (!answer || typeof answer !== 'object' || ['choices', 'data', 'output'].some(part => answer[part] && Object.keys(answer[part]).length)) return null;
  const own = answer.base_resp?.status_code;
  if (own) return MINIMAX[own] ?? 400;
  const { code, success } = answer, text = answer.msg ?? answer.message;
  if (typeof text !== 'string' || !text || success !== false && [undefined, null, '', 0, 200, '0', '200'].includes(code)) return null;
  const status = Number(/^\s*([45]\d\d)\b/.exec(text)?.[1] ?? code);
  return status >= 400 && status <= 599 ? status : 400;
}

/** What the learner's agent gets; it contains 'safety check declined', which names this failure in every text. */
export const DECLINED = "MODEL_DECLINED: The model's safety check declined this content. Word the question differently or choose another model.";
/** A provider's safety check, not a fault of the request, stopped the answer: DeepSeek, Alibaba Cloud, OpenAI (the second
 * sentence is for biology and chemistry), Azure OpenAI, GLM, Volcengine, Kimi, MiniMax, xAI, OpenRouter, and our own sentence. */
export const isDeclined = text => any(String(text ?? '').toLowerCase(), ['content exists risk', 'data_inspection_failed', 'datainspectionfailed',
  'may contain inappropriate content', 'potentially violating our usage policy', 'content management policy', 'content_policy_violation',
  'content_filter', 'limited access to this content for safety reasons', 'sensitive content', 'sensitive information', '敏感内容',
  'sensitivecontentdetected', 'riskdetection', 'considered high risk', 'new_sensitive', 'flagged as sensitive', 'content violates usage guidelines',
  'input was flagged', 'safety check declined']);
/** What the learner's agent gets when a model cannot call tools. The same as in integration/model_failures.py. */
const NO_TOOLS = 'MODEL_TOOLS_UNSUPPORTED: The selected model does not support tools, which a conversation needs. Choose a model that can call tools.';
/** Ollama, vLLM, llama.cpp, OpenRouter, Mistral, Groq, DeepSeek, SiliconFlow, Alibaba Cloud. The same as in turn_recovery.py. */
const LACKS_TOOLS = new RegExp('model_tools_unsupported'
  + '|(?:does not|doesn\'t|do not) support (?:native )?(?:tools?\\b(?! choice)|tool[ -]?(?:use|call)|function[ -]?call)'
  + '|(?<!parallel )\\b(?:tools?|tool use|tool call(?:s|ing)?|function[ -]?call(?:s|ing)?)[`\'"]?(?: is| are)? not (?:supported|enabled)'
  + '|(?:unknown|unsupported|unrecognized) (?:request )?(?:parameter|argument|field)s?(?: supplied)?:? ?[\'"`]?tools\\b(?![.[])'
  + '|endpoints found that support (?:tool use|the provided .?tool_choice)|tool choice requires|tools param requires'
  + '|不支持 ?(?:工具|函数调用|function|tools?\\b)');
/** A provider answers only so many requests of this account at once, and others were under way: Kimi, Claude, relays,
 * and GLM, whose limits count nothing else and whose words speak of a rate. */
const FULL = /concurren|simultaneous|并发|同时请求|\b1302\b/i;
export function isFull(error) {
  for (let item = error, depth = 0; item && depth < 6; item = item.cause, depth += 1) if (item.status === 429 && FULL.test(item.text ?? item.message)) return true;
  return false;
}
const STATUS_IN_TEXT = [
  /\bhttp(?:\/\d+(?:\.\d+)?)?\s+([1-5]\d{2})\b/i,
  /\b(?:error\s+code|http_status|status(?:\s+code)?|status_code)\s*[:=]\s*['"]?([1-5]\d{2})\b|['"](?:code|status|status_code|http_status)['"]\s*:\s*['"]?([1-5]\d{2})\b/i,
  /^\s*(?:error(?: calling llm)?[: ]\s*)?([1-5]\d{2})\s+(?:bad request|unauthorized|forbidden|not found|too many requests|internal server error|bad gateway|service unavailable|gateway timeout)\b/i,
];

/** The first status that a message names itself, for an error inside a stream that has begun. */
function statusInText(text) {
  const found = STATUS_IN_TEXT.map(pattern => pattern.exec(text)).filter(Boolean).sort((a, b) => a.index - b.index)[0];
  return found ? Number(found[1] ?? found[2]) : null;
}

const WAIT = /(?:retry|try again) (?:in|after) (?:(\d+)h)?(?:(\d+)m(?!s))?(?:(\d+(?:\.\d+)?) ?(ms|s)(?:ec(?:ond)?s?)?\b)?/g;

/** Seconds that the text itself asks to wait: "Please retry in 34.2s", "try again after 26 seconds". */
export function statedWait(words) {
  for (const [, hours, minutes, number, unit] of words.matchAll(WAIT))
    if (hours || minutes || number) return Number(hours ?? 0) * 3600 + Number(minutes ?? 0) * 60 + Number(number ?? 0) / (unit === 'ms' ? 1000 : 1);
  return null;
}

/** An account with nothing left, or a plan that has ended, whatever the status says: Alibaba Cloud answers
 * with 400, Volcengine, SiliconFlow and most relays with 403, GLM with the 429 of a limit that passes.
 * The words are those of their error pages. The same as in deeptutor/services/llm/turn_recovery.py. */
const USED_UP = new RegExp('insufficient[ _](?:user[ _])?(?:quota|balance|credits?|funds)|(?:balance|quota) is (?:insufficient|not enough)'
  + '|(?<!disk )quota exceeded|exceeded_current_quota|exceeded your current quota|requires billing|credit balance|a usage limit for this account'
  + '|overdue|arrear|in good standing|unpaid fees|free tier of the model has been exhausted'
  + '|key limit exceeded|set usage limit|budgetlimitexceeded|free-models-per-day'
  + '|欠费|余额不足|额度不足|额度已|额度失败|使用上限|套餐已|订阅套餐|公平使用策略'
  + '|usage[ _]limit (?:has been )?reached|limit exhausted|(?:subscription|package) has expired|plan does not yet include|fair usage policy');
/** With the status of a limit these mean the same. Elsewhere they are too common. */
const OF_AN_ACCOUNT = /quota|balance|billing|余额/;
const OF_A_DAY = /per[ -]?day|\b[rt]pd\b|daily|每日|每天/;
/** Limits that pass by themselves although they speak of a quota: of requests at one time, of a minute
 * (Gemini), and of Alibaba Cloud, which has the sentence of OpenAI's empty account for it. */
const PASSING = new RegExp('concurren|simultaneous|并发|同时请求|per ?minute|每分钟'
  + '|(?<!free )(?<!hour )(?<!week )(?<!month )allocated quota exceeded|current quota.*(?:aliyun|alibabacloud|qwencloud)', 's');

/** Whether a refused account has to be topped up, or passes by itself. Gemini names a wait of half a minute even
 * when the allowance of the day is used up, so the name of the limit counts before the wait. */
function usedUp(words) {
  const account = USED_UP.test(words) || OF_AN_ACCOUNT.test(words), wait = statedWait(words);
  if (OF_A_DAY.test(words)) return wait === null || account;
  return account && wait === null && !PASSING.test(words);
}

/** A key or a sign-in that has to be replaced, whatever the status says: GLM answers the key of another product with 429. */
const WRONG_KEY = ['login expired', 'sign in', 'sign-in', 'authentication required', 'replace the api key', '更换对应产品类型'];

/** A connection that never came about, in the words of Node, Python, Windows and undici. The same as in integration/model_failures.py. */
const UNREACHED = new RegExp('connection refused|econnrefused|connection attempts failed|enotfound|eai_again|enetunreach|ehostunreach'
  + '|getaddrinfo|name or service not known|no address associated|name resolution|connect timeout|connect_timeout|http tunneling|model service could not be reached');
/** What the learner's agent gets; the name in front is how every later layer knows it. */
export const UNREACHABLE = 'MODEL_UNREACHABLE: The model service could not be reached. Check the network, and whether your proxy or VPN is running; the selected model has not been changed.';

/** Whether the same request can succeed: at once, after a while, or not before something changes. */
const AGAIN = { model_connection_interrupted: 'soon', model_unreachable: 'soon', model_overloaded: 'later' };
/** What the failure says about other work: nothing on this connection, on this model, or only this request. */
const SCOPE = { model_authentication_required: 'connection', model_access_blocked: 'connection', model_tls_failed: 'connection', model_rate_or_quota_limit: 'connection',
  model_connection_interrupted: 'connection', model_unreachable: 'connection', model_address_wrong: 'connection', model_not_found: 'model', model_overloaded: 'model' };

export function failureDetails(error) {
  if (error instanceof ModelFailure) return { ...error.details };
  const causes = []; for (let item = error; item && causes.length < 6 && !causes.includes(item); item = item.cause) causes.push(item);
  const words = causes.map(item => `${item.text ?? item.message ?? item}`).join(' ').toLowerCase();
  const network = causes.some(item => item.network || item.name === 'TimeoutError');
  const status = causes.find(item => Number.isInteger(item.status))?.status ?? statusInText(words);
  const wait = causes.find(item => item.retryAfter != null)?.retryAfter;
  const details = (code, phase, number, message, retryable = false, asked = wait ?? (retryable ? statedWait(words) : null)) => ({ code, status: number, phase, retryable, message,
    again: retryable && code === 'model_rate_or_quota_limit' ? 'later' : AGAIN[code] ?? 'never', scope: SCOPE[code] ?? 'request', ...(asked != null ? { retry_after_ms: Math.round(asked * 1000) } : {}) });
  const empty = USED_UP.test(words);
  if (!empty && !isDeclined(words) && accessBlocked(status, words)) return details('model_access_blocked', 'connection', status || 403, BLOCKED);
  // Many services answer an empty account with 403 too, and xAI and OpenRouter a declined question; those have other words.
  if (!empty && !isDeclined(words) && ([401, 403].includes(status) || any(words, WRONG_KEY)))
    return details('model_authentication_required', 'authentication', status === 403 ? 403 : 401,
      'The selected model account needs authorization. Reconnect it in model settings.');
  if (causes.some(item => isCertificateCode(item.code)) || any(words, ['certificate_verify_failed', 'tls certificate verification failed']))
    return details('model_tls_failed', 'connection', 502,
      'The model TLS certificate could not be verified. Check the system clock and trusted network or proxy certificate.');
  if (empty || [402, 429].includes(status) || words.includes('rate limit')) {
    // A plain rate limit clears by itself; an exhausted quota does not.
    const passing = status !== 402 && !usedUp(words), asked = wait ?? statedWait(words);
    // Only the sentence reaches the turn, which waits as long as it says (asked_wait in turn_recovery.py).
    return details('model_rate_or_quota_limit', 'provider', 429, passing ? `The model service is busy. ${asked >= 1 ? `Try again in ${Math.ceil(asked)}s.` : 'Wait a moment and try again.'}`
      : 'The selected provider reports a usage limit for this account. Check that account quota.', passing);
  }
  if (isDeclined(words)) return details('model_declined', 'request', 400, DECLINED);
  if (noServiceThere(status, words)) return details('model_address_wrong', 'configuration', status === 200 ? 404 : status || 404, WRONG_ADDRESS);
  // OpenRouter says it with 404, llama.cpp with 500. Work without tools goes on with this model.
  if (LACKS_TOOLS.test(words)) return details('model_tools_unsupported', 'configuration', status || 400, NO_TOOLS);
  if (NO_PICTURES.test(words)) return details('model_vision_unsupported', 'request', status || 400, WITHOUT_SIGHT);
  if (status === 404 || [400, 422].includes(status) && missingModel(words))
    return details('model_not_found', 'configuration', status,
      'MODEL_NOT_FOUND: The provider does not offer the selected model. Check its name and address in model settings.');
  if (status === 413 || [null, 400, 422].includes(status) && tooLong(words)) {
    // The Host recognizes "exceeds the context window" and shortens the conversation before it asks again.
    const limit = statedContextLimit(words), small = limit ? limit < SMALL_WINDOW : any(words, SET_BY_THE_LEARNER);
    return details(small ? 'model_window_too_small' : 'model_context_exceeded', 'request', status || 400,
      (small ? 'MODEL_WINDOW_TOO_SMALL: ' : '') + 'The request exceeds the context window of the selected model.' + (limit ? ` Its maximum context length is ${limit} tokens.` : '')
      + (small ? ' Give it a larger one in the program that runs it, such as Ollama or LM Studio, or choose another model.' : ''));
  }
  if ([400, 413, 422].includes(status) || any(words, ['invalid_request', 'invalid request', 'context_length_exceeded', 'could not accept this request']))
    return details('model_request_rejected', 'request', [400, 413, 422].includes(status) ? status : 400,
      'The model could not accept this request as sent. It was not retried unchanged.');
  if ([500, 503, 529].includes(status) || status === null && any(words, ['overloaded', 'server is busy', 'server_error', 'api_error', 'internal server error', 'server error', 'temporarily unavailable', 'had an error']))
    return details('model_overloaded', 'provider', status || 503, 'The model service is overloaded right now. Wait a moment and try again.', true);
  // Nothing was sent: no network, a name that does not exist, or a proxy that is set in the system while its program
  // is closed. That lasts until the learner acts.
  if (status === null && UNREACHED.test(words + ' ' + causes.map(item => item.code ?? '').join(' ').toLowerCase()))
    return details('model_unreachable', 'connection', 502, UNREACHABLE, true);
  if ([408, 502, 504, 520, 522, 524].includes(status) || network || any(words, ['connection failed', 'connection error', 'connection reset',
    'connection refused', 'connection aborted', 'connection attempts failed',
    'peer closed connection', 'transport request failed', 'timed out', 'timeout', 'stream stalled']))
    return details('model_connection_interrupted', 'connection', status || 502,
      'The model connection was interrupted. Check the network or proxy and retry; the selected model has not been changed.', true);
  return details('model_execution_failed', 'model', status || 502,
    'The model request did not complete. Retry once; if it persists, use the diagnostic reference.');
}

/** What the failures of the Host's own library answer to, when the provider gave no status. */
const LIBRARY = { AUTH: 401, INVALID_CREDENTIAL: 401, MISSING_CREDENTIAL: 401, ACCOUNT_SIGN_IN_REQUIRED: 401, ACCOUNT_TOKEN_INVALID: 401,
  QUOTA: 402, ACCOUNT_QUOTA: 402, RATE_LIMIT: 429, SERVER: 503, TIMEOUT: 504, TRANSPORT: 504, EMPTY_RESPONSE: 504,
  CONTEXT_WINDOW_EXCEEDED: 413, INVALID_REQUEST: 400 };

/** The same names for a failure `{ code, status, message }` of the Host's own library (DeepSeek). */
export function libraryFailure(failure) {
  const status = failure?.status ?? (UNREACHED.test(failure?.message?.toLowerCase()) ? undefined : LIBRARY[failure?.code]);
  return failureDetails(new ProviderError(failure?.message ?? '', { ...(Number.isInteger(status) ? { status } : {}) }));
}

/** The longest wait that a provider may ask for before a retry here. */
const LONGEST_WAIT_S = 20;
/** After a failure that took longer the learner has already waited: the turn decides. Nobody waits before a closed lid. */
const RETRY_WINDOW_MS = 120_000;

/** Repeat `call(delivered)` after a failure that passes, but never once a part of the answer has arrived.
 * `onWait` hears before every wait how many milliseconds it takes, and the name of the failure. */
export async function withRecovery(call, { signal, delays = [600, 1400], sleep = pause, now = awake.now, onWait } = {}) {
  const started = now(), delivered = { any: false };
  for (let attempt = 0; ; attempt += 1) {
    try { return await call(delivered); }
    catch (error) {
      signal?.throwIfAborted();
      const details = { ...failureDetails(error), attempts: attempt + 1, partial_output: delivered.any };
      const asked = (details.retry_after_ms ?? 0) / 1000;
      if (details.retryable && !delivered.any && attempt < delays.length && now() - started <= RETRY_WINDOW_MS && asked <= LONGEST_WAIT_S) {
        const wait = Math.max(delays[attempt], asked * 1000);
        onWait?.(wait, details.code);
        await sleep(wait, signal);
        continue;
      }
      // No request text, address, key or provider answer goes into the log.
      console.warn(`Model failure code=${details.code} status=${details.status} attempts=${details.attempts} partial=${delivered.any}`);
      if (delivered.any) details.message += ' A partial response was retained; it was not automatically replayed.';
      throw new ModelFailure(details, error);
    }
  }
}

function pause(ms, signal) {
  return new Promise((resolve, reject) => {
    const stop = () => { clearTimeout(timer); reject(signal.reason); };
    const timer = setTimeout(() => { signal?.removeEventListener('abort', stop); resolve(); }, ms);
    signal?.addEventListener('abort', stop, { once: true });
  });
}
