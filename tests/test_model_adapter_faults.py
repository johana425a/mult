"""Small faults of the model and speech adapters that made an answer, a text or a bill wrong."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import httpx
import pytest

from deeptutor.runtime.agentic.client import _ProviderOpenAIAdapter
from deeptutor.services.llm.metrics import CallMeasurement, MeasuredStream, TurnUsage, current_usage, measure_provider_call
from deeptutor.services.llm.provider_core.base import LLMResponse, ToolCallRequest
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.provider_registry import _matches_model_family
from deeptutor.services.voice.adapters import dashscope
from deeptutor.services.voice.adapters.openai_compat import OpenAICompatSTTAdapter
from deeptutor.services.voice.config import STTConfig

CALL = [ToolCallRequest(id='c', name='write', arguments={'text': 'half'})]


@pytest.mark.parametrize('said, calls, heard', [
    ('length', CALL, 'length'), ('max_tokens', CALL, 'max_tokens'),
    ('stop', CALL, 'tool_calls'), (None, CALL, 'tool_calls'), ('length', [], 'length'), (None, [], 'stop')])
@pytest.mark.parametrize('stream', [True, False])
def test_a_tool_call_that_was_cut_off_is_not_a_finished_one(said, calls, heard, stream):
    class Provider:
        async def chat(self, **_):
            return LLMResponse(content='', tool_calls=calls, finish_reason=said)
        chat_with_retry = chat_stream = chat_stream_with_retry = chat

    async def ask():
        answer = await _ProviderOpenAIAdapter(Provider())._create_completion(model='m', messages=[], stream=stream)
        if not stream:
            return answer.choices[0].finish_reason
        return [choice.finish_reason async for chunk in answer for choice in chunk.choices if choice.finish_reason][-1]
    assert asyncio.run(ask()) == heard


def test_a_family_of_models_holds_its_versions():
    assert all(_matches_model_family('k3', name) for name in ('k3', 'k3-256k', 'k3.1-pro'))
    assert not any(_matches_model_family('k3', name) for name in ('k30', 'k3x', 'sk3'))


@pytest.mark.parametrize('keys', [['a'], ['a', 'b', 'c']])
def test_a_busy_service_is_asked_once_with_each_key(keys):
    asked = []

    class Busy(Exception):
        status_code = 429

    async def create(**request):
        asked.append(request['extra_headers']['Authorization'])
        raise Busy

    provider = OpenAICompatProvider(api_key=keys, api_base='http://127.0.0.1:9/v1', default_model='m', configure_env=False)
    with pytest.raises(Busy):
        asyncio.run(provider._send_with_key_rotation(create, {}))
    assert asked == [f'Bearer {key}' for key in keys]


def test_the_words_of_a_refusal_are_no_output():
    async def refused(**_):
        return LLMResponse(content='Error: ' + 'your account has no credit ' * 20, finish_reason='error')

    async def ask():
        usage = TurnUsage(source='test')
        token = current_usage.set(usage)
        try:
            await measure_provider_call(refused, model='m', messages=[{'role': 'user', 'content': 'x'}])
        finally:
            current_usage.reset(token)
        return usage.calls[0]
    record = asyncio.run(ask())
    assert (record['status'], record['completion_tokens']) == ('failed', 0)


@pytest.mark.parametrize('ended, status', [('stop', 'completed'), (None, 'interrupted')])
def test_a_stream_that_is_left_after_its_answer_is_complete(ended, status):
    async def chunks():
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content='a'), finish_reason=ended)])
        yield SimpleNamespace(choices=[])

    async def read():
        usage = TurnUsage(source='test')
        token = current_usage.set(usage)
        try:
            stream = MeasuredStream(chunks(), CallMeasurement(model='m'))
            await anext(stream)
            await stream.aclose()
        finally:
            current_usage.reset(token)
        return usage.calls[0]['status']
    assert asyncio.run(read()) == status


def test_dictation_does_not_repeat_a_sentence_that_grows():
    def told(event, *sentence):
        return SimpleNamespace(type=aiohttp.WSMsgType.TEXT, json=lambda: {
            'header': {'event': event}, 'payload': {'output': {'sentence': sentence[0]} if sentence else {}}})

    def part(begin, text, **more):
        return told('result-generated', {'begin_time': begin, 'text': text, **more})
    events = [told('task-started'), part(0, '细胞'), part(0, '细胞膜'), part(0, '细胞膜由磷脂组成。', sentence_end=True),
              part(0, '', heartbeat=True), part(900, '它'), part(900, '它会流动。', sentence_end=True), told('task-finished')]

    class Socket:
        async def send_str(self, _):
            pass
        send_bytes = send_str

        async def receive(self):
            return events.pop(0)
    adapter = dashscope.DashScopeSTTAdapter()
    adapter._require_started = lambda *_: None
    text = asyncio.run(adapter._run_recognition(Socket(), b'x', STTConfig(model='paraformer-realtime-v2')))
    assert text == '细胞膜由磷脂组成。它会流动。'


def test_a_wav_is_not_converted_into_itself(monkeypatch):
    named = []

    async def ffmpeg(*command, **_):
        source, target = command[command.index('-i') + 1], command[-1]
        named.append(source != target)
        Path(target).write_bytes(b'RIFF')

        async def communicate():
            return b'', b''
        return SimpleNamespace(returncode=0, communicate=communicate)
    monkeypatch.setattr(dashscope.asyncio, 'create_subprocess_exec', ffmpeg)
    adapter = dashscope.DashScopeSTTAdapter()
    monkeypatch.setattr(adapter, '_is_canonical_wav', lambda audio: audio == b'RIFF')
    asyncio.run(adapter._prepare_wav(b'8 kHz', 'voice.wav', 'audio/wav'))
    assert named == [True]


@pytest.mark.parametrize('model, field', [('gpt-transcribe', 'languages[]'), ('gpt-4o-mini-transcribe', 'language'), ('whisper-1', 'language')])
def test_the_language_is_named_as_the_model_wants_it(model, field):
    sent = []

    def answer(request):
        sent.append(request.content.decode('utf-8', 'replace'))
        return httpx.Response(200, json={'text': 'ok'})

    async def ask():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            await OpenAICompatSTTAdapter()._post_multipart(
                client, 'https://api.openai.com/v1/audio/transcriptions', {}, b'x', 'a.wav', 'audio/wav', STTConfig(model=model, language='zh'))
    asyncio.run(ask())
    assert [name for name in ('languages[]', 'language') if json.dumps(name) in sent[0]] == [field]
