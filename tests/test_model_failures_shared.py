"""One provider failure has one name in every layer (ADR 0101)."""
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'upstream' / 'DeepTutor')]

from deeptutor.services.llm import turn_recovery as recovery  # noqa: E402
from integration.model_failures import failure_details, refusal_status  # noqa: E402

EXAMPLES = json.loads((ROOT / 'tests' / 'fixtures' / 'model_failures.json').read_text(encoding='utf-8'))


class ProviderAnswer(Exception):
    def __init__(self, text, status):
        super().__init__(text)
        if status:
            self.status_code = status


def learner_side(expected, *, code, text=''):
    cause = recovery.cause_of(code=code, text=text)
    assert cause == expected.get('cause', '')
    if not cause or 'kind' in expected:
        assert recovery.classify_failure(code=code, text=text) == expected['kind']


@pytest.mark.parametrize('case', EXAMPLES['cases'], ids=lambda case: f"{case['status']}-{case['text'][:24]}")
def test_the_backend_names_a_provider_failure(case):
    details = failure_details(ProviderAnswer(case['text'], case['status']))
    assert {name: details[name] for name in ('code', 'again', 'scope')} == {name: case[name] for name in ('code', 'again', 'scope')}
    assert details.get('retry_after_ms') == case.get('wait_ms')
    if 'window' in case:
        # With the size, the Host needs no further attempts to find it out.
        assert recovery.stated_context_limit(details['message']) == case['window']
    # Only the name and the sentence travel on to the turn.
    learner_side(case, code=details['code'], text=details['message'])


@pytest.mark.parametrize('case', EXAMPLES['answers_with_status_200'], ids=lambda case: json.dumps(case['answer'])[:40])
def test_a_refusal_with_the_status_200_is_known_as_one(case):
    assert refusal_status(case['answer']) == case['status']
    if case['code']:
        assert failure_details(ProviderAnswer(json.dumps(case['answer'], ensure_ascii=False), case['status']))['code'] == case['code']


@pytest.mark.parametrize('case', EXAMPLES['library'], ids=lambda case: case['code'])
def test_the_turn_knows_the_names_of_the_hosts_library(case):
    learner_side(case, code=case['code'])


@pytest.mark.parametrize('cause', ['model_tls_failed', 'spending_limit_reached', 'model_repeats_itself', 'model_tools_unsupported', 'image_input_unsupported'])
def test_new_causes_are_explained_and_not_repeated(cause):
    assert recovery.cause_blocks_retry(cause)
    assert recovery.terminal_retryable(cause=cause)
    texts = {recovery.cause_message(cause, language) for language in ('en', 'zh', 'ja')}
    assert len(texts) == 3 and all(recovery.is_learner_safe(text) for text in texts)


def _features_ask(monkeypatch, replies, delays=(5, 10, 20)):
    """One question of a feature (a book, a quiz) to a provider that answers with ``replies`` in turn."""
    import asyncio
    import httpx
    import openai
    from deeptutor.services.llm.provider_core import base
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    waits, left = [], list(replies)

    async def sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(base.asyncio, 'sleep', sleep)

    async def chat(**_):
        status, text, *headers = left.pop(0)
        if status == 200:
            return base.LLMResponse(content=text)
        answer = httpx.Response(status, text=text, headers=dict(*headers), request=httpx.Request('POST', 'https://a.example'))
        return OpenAICompatProvider._handle_error(openai.APIStatusError(text, response=answer, body={'message': text}))
    provider = OpenAICompatProvider(api_key='sk-1', api_base='http://127.0.0.1:9/v1', default_model='m')
    monkeypatch.setattr(provider, 'chat', chat)
    answer = asyncio.run(provider.chat_with_retry(messages=[{'role': 'user', 'content': 'x'}], retry_delays=delays))
    return answer, waits, left


def test_a_feature_does_not_repeat_when_the_balance_is_used_up(monkeypatch):
    # It is a 429 like a passing limit; books and quizzes asked for two minutes.
    answer, waits, left = _features_ask(monkeypatch, [(429, 'insufficient_quota: You exceeded your current quota'), (200, 'never')])
    assert answer.finish_reason == 'error' and waits == [] and len(left) == 1


def test_a_feature_waits_as_long_as_the_provider_asks(monkeypatch):
    answer, waits, _ = _features_ask(monkeypatch, [(429, 'slow down', {'Retry-After': '31'}), (529, 'Overloaded'), (200, 'done')])
    assert answer.content == 'done' and waits == [31, 10]


def test_a_feature_does_not_ask_again_before_a_long_wait_is_over(monkeypatch):
    answer, waits, left = _features_ask(monkeypatch, [(429, 'slow down', {'Retry-After': '3600'}), (200, 'never')])
    assert answer.finish_reason == 'error' and waits == [] and len(left) == 1


def test_a_feature_keeps_the_reason_of_its_failure(monkeypatch):
    """A certificate problem behind "Connection error." is still named when a book or a quiz fails."""
    import asyncio
    import contextlib
    import httpx
    from openai import APIConnectionError
    from deeptutor.services.llm import factory
    from deeptutor.services.llm.config import LLMConfig
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    from integration.model_failures import failure_details
    provider = OpenAICompatProvider(api_key='sk-1', api_base='http://127.0.0.1:9/v1', default_model='m')

    async def broken(**_):
        try:
            raise httpx.ConnectError('[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed')
        except httpx.ConnectError as cause:
            error = APIConnectionError(request=httpx.Request('POST', 'https://a.example'))
            error.__cause__ = cause
            return OpenAICompatProvider._handle_error(error)
    monkeypatch.setattr(provider, 'chat', broken)
    monkeypatch.setattr(provider, 'chat_stream', broken)
    monkeypatch.setattr(factory, 'borrow_runtime_provider', lambda _: contextlib.nullcontext(provider))
    monkeypatch.setattr(factory, 'build_isolated_provider', lambda _: provider)
    config = LLMConfig(model='m', api_key='sk-1', base_url='http://127.0.0.1:9/v1', binding='custom', provider_name='custom')

    async def whole():
        await factory.complete_with_config(config, 'x', max_retries=0)

    async def streamed():
        async for _ in factory.stream('x', model='m', api_key='sk-1', base_url='http://127.0.0.1:9/v1', binding='custom', max_retries=0):
            pass
    for ask in (whole, streamed):
        with pytest.raises(Exception) as caught:
            asyncio.run(ask())
        assert failure_details(caught.value)['code'] == 'model_tls_failed'


def test_a_page_hears_what_a_feature_waits_for(monkeypatch):
    from deeptutor.services.llm.patience import tell_model_waits
    told = []

    async def tell(seconds, *, limited):
        told.append((seconds, limited))
        raise RuntimeError('the page has gone')
    with tell_model_waits(tell):
        answer, waits, _ = _features_ask(monkeypatch, [(429, 'Rate limit reached. Please try again in 12s.'), (503, 'busy'), (200, 'done')])
    assert answer.content == 'done' and waits == [12, 10]
    assert told == [(12, True), (10, False)]
    _features_ask(monkeypatch, [(503, 'busy'), (200, 'done')])
    assert len(told) == 2


def test_a_connection_lost_without_a_word_is_known_as_one():
    import ssl
    import httpx
    for error in (httpx.ReadError(''), httpx.WriteError(''), httpx.CloseError(''), ConnectionResetError(), BrokenPipeError(),
                  ConnectionAbortedError(10053, '你的主机中的软件中止了一个已建立的连接。'), ssl.SSLEOFError(8, 'EOF occurred in violation of protocol')):
        details = failure_details(error)
        assert (details['code'], details['again']) == ('model_connection_interrupted', 'soon'), error
        assert recovery.classify_failure(error) == recovery.TRANSIENT, error
    # A file that cannot be read is something else.
    assert failure_details(type('PdfReadError', (Exception,), {})('broken file'))['code'] == 'model_execution_failed'


def test_the_learners_own_limit_has_a_name_too():
    from deeptutor.services.llm.spending_limit import SpendingLimitReached
    details = failure_details(SpendingLimitReached())
    assert (details['code'], details['again'], details['scope'], details['retryable']) == ('spending_limit_reached', 'never', 'connection', False)
    learner_side({'cause': 'spending_limit_reached'}, code=details['code'], text=details['message'])


def test_a_number_inside_another_one_is_not_a_status():
    # Services write the number and the time of a request into their refusals.
    from deeptutor.book.blocks.base import _classify_failure
    from deeptutor.book.engine import _generation_error_category
    from deeptutor.services.llm.error_mapping import LLMRateLimitError, map_error

    refusal = 'Invalid value for messages (request id: 20261223204299651)'
    assert not isinstance(map_error(RuntimeError(refusal)), LLMRateLimitError)
    assert isinstance(map_error(RuntimeError('Error code: 429 - slow down')), LLMRateLimitError)
    assert 'rate_limit' not in (_classify_failure(refusal), _generation_error_category(refusal))
    assert _classify_failure('HTTP 429') == _generation_error_category('HTTP 429') == 'rate_limit'
