"""Safe model diagnostics and bounded recovery before any output is delivered."""
from __future__ import annotations
import asyncio
import logging
import re
import uuid

from integration import awake

log = logging.getLogger(__name__)


#: Contains 'safety check declined', which names this failure in every text.
DECLINED = "MODEL_DECLINED: The model's safety check declined this content. Word the question differently or choose another model."
# DeepSeek, Alibaba Cloud, OpenAI, Azure OpenAI; the last one is ours.
_DECLINED_WORDS = ('content exists risk','data_inspection_failed','datainspectionfailed','may contain inappropriate content',
                   'potentially violating our usage policy','content management policy','content_policy_violation','content_filter',
                   'limited access to this content for safety reasons','sensitive content','sensitive information','敏感内容',
                   'sensitivecontentdetected','riskdetection','considered high risk','new_sensitive','flagged as sensitive','content violates usage guidelines',
                   'input was flagged','safety check declined')


#: Contains 'does not support tools', by which the features of DeepTutor know that they may ask without them.
NO_TOOLS = 'MODEL_TOOLS_UNSUPPORTED: The selected model does not support tools, which a conversation needs. Choose a model that can call tools.'


# A key or a sign-in that has to be replaced, whatever the status says: GLM answers the key of another product with 429.
_WRONG_KEY = ('login expired','sign in','sign-in','authentication required','replace the api key','更换对应产品类型')


#: The rules and tools of DeepSteam alone need about 10,000 tokens.
SMALL_WINDOW=16_000
#: The address of the website of a service, or one with a part too much.
WRONG_ADDRESS='MODEL_ADDRESS_WRONG: There is no model service at the address of this connection. In model settings, enter the base URL from the documentation of the provider; it usually ends in /v1.'
#: The service or the protection of its website turned the request away before anybody looked at the key.
ACCESS_BLOCKED='MODEL_ACCESS_BLOCKED: The model service takes no requests from this network, or the protection of its website stopped this one. The API key is not the reason. Check where the proxy or VPN leads, or choose a model of another service.'
#: Ollama, LM Studio and llama.cpp, where the learner sets the size. The same as in integration/harness/model_failures.mjs.
SET_BY_THE_LEARNER=('larger context length','try increasing it','model_window_too_small')


def is_declined(words):
    """Whether a provider's safety check, not a fault of the request, stopped the answer."""
    return any(item in words for item in _DECLINED_WORDS)


#: A connection that never came about, in the words of Node, Python, Windows and undici. The same as in
#: integration/harness/model_failures.mjs.
UNREACHED=re.compile(r'connection refused|econnrefused|connection attempts failed|enotfound|eai_again|enetunreach|ehostunreach'
    r'|getaddrinfo|name or service not known|no address associated|name resolution|connect timeout|connect_timeout|http tunneling'
    r'|model service could not be reached')


#: MiniMax's own numbers, and the status that others give the same refusal.
_MINIMAX={1000:500,1001:504,1002:429,1004:401,1008:402,1013:500,1024:500,1033:500,1039:429,1041:429,1045:429,
          2022:404,2045:429,2046:429,2047:429,2049:401,2053:402,2064:503,2066:504}


def refusal_status(answer):
    """The status that an answer means, when a service refuses with the status 200.

    MiniMax says it in ``base_resp``, GLM and others with ``code`` and ``msg``. ``None``
    for a real answer. The same as in integration/harness/model_failures.mjs.
    """
    if not isinstance(answer,dict) or any(answer.get(part) for part in ('choices','data','output')):
        return None
    own=(answer.get('base_resp') or {}).get('status_code')
    if own:
        return _MINIMAX.get(own,400)
    code=answer.get('code');text=answer.get('msg') or answer.get('message')
    if not isinstance(text,str) or not text or answer.get('success') is not False and code in (None,'',0,200,'0','200'):
        return None
    number=re.match(r'\s*([45]\d\d)\b',text)
    number=number.group(1) if number else str(code)
    return int(number) if re.fullmatch(r'[45]\d\d',number) else 400


def failure_details(exc):
    from fastapi import HTTPException
    from deeptutor.services.llm.provider_core.base import LLMProvider
    from deeptutor.services.llm.turn_recovery import MODEL_ADDRESS_WRONG, calls_no_tools, is_access_blocked, is_missing_model, is_oversized_request, is_used_up, reads_no_pictures, names_used_up_account, no_service_there, stated_context_limit, stated_wait
    if isinstance(exc, ModelExecutionFailure):
        return dict(exc.details)
    chain=[]; current=exc
    while current is not None and len(chain)<6 and current not in chain:
        chain.append(current); current=current.__cause__ or current.__context__
    words=' '.join(str(item).lower() for item in chain)
    names=' '.join(type(item).__name__.lower() for item in chain)
    status=next((value for item in chain if (value:=LLMProvider._status_code_from_exception(item))),None)
    status=status or LLMProvider._status_code_from_message(words)
    if isinstance(exc,HTTPException): status=exc.status_code
    code,phase,retryable='model_execution_failed','model',False
    message='The model request did not complete. Retry once; if it persists, use the diagnostic reference.'
    if 'spending_limit_reached' in words:
        # The learner's own limit (services/llm/spending_limit.py): nothing was asked.
        status=402;code='spending_limit_reached';phase='configuration'
        message="SPENDING_LIMIT_REACHED: The month's model cost has reached the limit in the settings."
    elif is_access_blocked(status, words) and not names_used_up_account(words) and not is_declined(words):
        status=status or 403;code='model_access_blocked';phase='connection'
        message=ACCESS_BLOCKED
    elif not names_used_up_account(words) and not is_declined(words) and (status in (401,403) or any(x in words for x in _WRONG_KEY)):
        # Many services answer an empty account with 403 too, and xAI and OpenRouter
        # a declined question; those have other words.
        status=403 if status==403 else 401; code='model_authentication_required'; phase='authentication'
        message='The selected model account needs authorization. Reconnect it in model settings.'
    elif any(x in words for x in ('certificate_verify_failed','tls certificate verification failed')) or 'sslcertverificationerror' in names:
        status=502;code='model_tls_failed';phase='connection'
        message='The model TLS certificate could not be verified. Check the system clock and trusted network or proxy certificate.'
    elif names_used_up_account(words) or status in (402,429) or 'rate limit' in words:
        code='model_rate_or_quota_limit';phase='provider'
        # A plain rate limit clears by itself; an exhausted quota does not.
        retryable=status!=402 and not is_used_up(words)
        status=429
        message=('The model service is busy. Wait a moment and try again.' if retryable else
                 'The selected provider reports a usage limit for this account. Check that account quota.')
    elif is_declined(words):
        # The same words are declined again; the Host leaves out what was
        # declined before it asks the next question (declined_history.mjs).
        status=400;code='model_declined';phase='request'
        message=DECLINED
    elif no_service_there(status, words):
        status=status or 404;code=MODEL_ADDRESS_WRONG;phase='configuration'
        message=WRONG_ADDRESS
    elif calls_no_tools(words):
        # OpenRouter says it with 404, llama.cpp with 500. Work without tools goes on with this model.
        status=status or 400;code='model_tools_unsupported';phase='configuration'
        message=NO_TOOLS
    elif reads_no_pictures(words):
        status=status or 400;code='model_vision_unsupported';phase='request'
        message='MODEL_VISION_UNSUPPORTED: The selected model does not read pictures. Choose one that does, or ask without the picture.'
    elif status==404 or status in (400,422) and is_missing_model(words):
        # Only the name and the address in the settings can be wrong here.
        code='model_not_found';phase='configuration'
        message='MODEL_NOT_FOUND: The provider does not offer the selected model. Check its name and address in model settings.'
    elif status==413 or status in (None,400,422) and is_oversized_request(words):
        # The Host recognizes "exceeds the context window" and shortens the
        # conversation before it asks again.
        status=status or 400;code='model_context_exceeded';phase='request'
        message='The request exceeds the context window of the selected model.'
        # With the size, the Host needs no further attempts to find it out.
        if limit:=stated_context_limit(words):message+=f' Its maximum context length is {limit} tokens.'
        if limit<SMALL_WINDOW if limit else any(x in words for x in SET_BY_THE_LEARNER):
            code='model_window_too_small'
            message=f'MODEL_WINDOW_TOO_SMALL: {message} Give it a larger one in the program that runs it, such as Ollama or LM Studio, or choose another model.'
    elif status in (400,413,422) or any(x in words for x in ('invalid_request','invalid request','context_length_exceeded','could not accept this request')):
        status=status if status in (400,413,422) else 400
        code='model_request_rejected';phase='request'
        message='The model could not accept this request as sent. It was not retried unchanged.'
    elif status in (500,503,529) or status is None and any(x in words for x in ('overloaded','server is busy','server_error','api_error','internal server error','server error','temporarily unavailable','had an error')):
        # The provider itself answered: nothing is wrong with the connection.
        # An error inside a stream that has begun carries no status, only these words.
        status=status or 503;code='model_overloaded';phase='provider';retryable=True
        message='The model service is overloaded right now. Wait a moment and try again.'
    elif status is None and (UNREACHED.search(words) or any(x in names for x in ('connecterror','connecttimeout','clientconnector'))):
        # Nothing was sent: no network, a name that does not exist, or a proxy that is
        # set in the system while its program is closed. That lasts until the learner acts.
        code='model_unreachable';phase='connection';retryable=True
        message='MODEL_UNREACHABLE: The model service could not be reached. Check the network, and whether your proxy or VPN is running; the selected model has not been changed.'
    elif status in (408,502,504,520,522,524) or any(type(item).__name__ in LOST for item in chain) or any(x in names+' '+words for x in ('connecterror','connectionerror','connection failed','connection error','connection reset','connection refused','connection aborted','connection attempts failed','peer closed connection','transport request failed','remoteprotocolerror','connecttimeout','readtimeout','timed out','timeout','stream stalled')):
        status=status or 502;code='model_connection_interrupted';phase='connection';retryable=True
        message='The model connection was interrupted. Check the network or proxy and retry; the selected model has not been changed.'
    elif status==409:
        phase='configuration';message='The saved model selection changed or expired. Select the intended model again.'
    status=status or 502
    hint=retry_after_hint(exc)
    if hint is None and retryable:hint=stated_wait(words)
    # What other work may conclude from it (ADR 0104): when the same request can
    # succeed, and what else on this connection or model will fail the same way.
    return {'code':code,'status':status,'phase':phase,'retryable':retryable,'message':message,
            'again':AGAIN.get(code,'later' if retryable else 'never'),'scope':SCOPE.get(code,'request'),
            **({'retry_after_ms':round(hint*1000)} if hint is not None else {})}


#: A connection that is lost in the middle often says nothing, or only the words of Windows in its own language.
LOST={'ReadError','WriteError','CloseError','ConnectionResetError','ConnectionAbortedError','BrokenPipeError','SSLEOFError'}
#: The same tables as in integration/harness/model_failures.mjs.
AGAIN={'model_connection_interrupted':'soon','model_unreachable':'soon'}
SCOPE={'model_authentication_required':'connection','model_access_blocked':'connection','model_tls_failed':'connection','model_rate_or_quota_limit':'connection',
       'spending_limit_reached':'connection',
       'model_connection_interrupted':'connection','model_unreachable':'connection','model_address_wrong':'connection','model_not_found':'model','model_overloaded':'model'}


class ModelExecutionFailure(RuntimeError):
    def __init__(self,details):
        self.details=dict(details);self.status_code=details['status']
        super().__init__(details['message'])


#: The longest provider Retry-After this adapter waits for before a retry.
#: A longer hint ends the attempt; the turn's own recovery decides what next.
MAX_RETRY_AFTER_SECONDS=20.0


def retry_after_hint(exc):
    """Seconds the provider asked to wait (Retry-After), if it said so."""
    current=exc;seen=[]
    while current is not None and len(seen)<6 and current not in seen:
        seen.append(current)
        value=getattr(current,'retry_after',None)
        if value is None:
            headers=getattr(getattr(current,'response',None),'headers',None)
            get=getattr(headers,'get',None)
            value=(get('Retry-After') or get('retry-after')) if callable(get) else None
        if isinstance(value,str):
            try:value=float(value.strip())
            except ValueError:value=None
        if isinstance(value,(int,float)) and not isinstance(value,bool) and 0<=value<float('inf'):
            return float(value)
        current=current.__cause__ or current.__context__
    return None


async def invoke_with_recovery(call,*,on_content=None,on_reasoning=None,delays=(0.6,1.4)):
    """Never retry after content/reasoning is delivered, or after cancellation.

    The callback invokes inference only. Tools are returned to the caller and
    are never executed here. Provider-level retries must be disabled by caller.
    """
    from deeptutor.services.llm.provider_core.base import RETRY_WINDOW_S
    delivered=False;trace=uuid.uuid4().hex[:16];started=awake.seconds()
    async def content(value):
        nonlocal delivered
        if value:delivered=True
        if on_content:await on_content(value)
    async def reasoning(value):
        nonlocal delivered
        if value:delivered=True
        if on_reasoning:await on_reasoning(value)
    for attempt in range(len(delays)+1):
        try:
            response=await call(content,reasoning)
            if response.finish_reason=='error':
                raise RuntimeError(response.content or 'Model execution failed') from getattr(response,'failure',None)
            return response
        except asyncio.CancelledError:raise
        except Exception as exc:
            details=failure_details(exc)
            details.update(trace_id=trace,attempts=attempt+1,partial_output=delivered)
            # No request text, endpoints, credentials or raw provider payloads.
            log.warning('Model failure trace=%s code=%s status=%s attempt=%s partial=%s',trace,details['code'],details['status'],attempt+1,delivered)
            if (details['retryable'] and not delivered and attempt<len(delays)
                    and awake.seconds()-started<=RETRY_WINDOW_S):
                hint=details.get('retry_after_ms',0)/1000
                if hint<=MAX_RETRY_AFTER_SECONDS:
                    # Honour the provider's Retry-After (429/503) when it is
                    # longer than our own short backoff.
                    await asyncio.sleep(max(delays[attempt],hint));continue
            if delivered:
                details['message']+=' A partial response was retained; it was not automatically replayed.'
            raise ModelExecutionFailure(details) from exc
