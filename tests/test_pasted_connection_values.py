"""A key or an address pasted with one character too many works, or is named as what it is.

The settings kept a zero-width space or a full stop with the key and said nothing. No request can carry such a
key: every question ended with "the connection was interrupted" after three attempts, however often it was asked.
"""
import asyncio
import json
from pathlib import Path
import sys
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'upstream' / 'DeepTutor'), str(ROOT)]

from deeptutor.services.config import provider_runtime  # noqa: E402
from deeptutor.services.config.model_catalog import ModelCatalogService  # noqa: E402
from deeptutor.services.config.pasted_values import clean_address, clean_key, clean_name  # noqa: E402

KEY = 'sk-0123456789abcdef'
ADDRESS = 'https://api.example.com/v1'


def catalog(*profiles, service='llm', connections=()):
    return {'connections': list(connections), 'services': {service: {
        'active_profile_id': 'p0', 'active_model_id': 'm0',
        'profiles': [{'id': f'p{index}', 'name': f'P{index}', 'binding': 'custom', 'api_key': KEY, 'base_url': ADDRESS,
                      'models': [{'id': f'm{index}', 'name': 'M', 'model': 'model-a'}], **profile}
                     for index, profile in enumerate(profiles)]}}}


@pytest.mark.parametrize('typed', [
    KEY + '\u200b', '\ufeff' + KEY, KEY[:3] + '\u00a0' + KEY[3:], KEY + '。', f'“{KEY}”', f'"{KEY}",', f' {KEY}\r\n', KEY + '\u3000',
    KEY.replace('-', '－')])
def test_a_key_loses_what_was_pasted_along(typed):
    assert clean_key(typed) == KEY


@pytest.mark.parametrize('key', [KEY, 'bce-v3/ALTAK-x1/y2==', 'id:secret', 'a.b.c', '***', ''])
def test_a_good_key_stays_as_it_is(key):
    assert clean_key(key) == key


@pytest.mark.parametrize('typed,meant', [
    (ADDRESS + '。', ADDRESS), (ADDRESS + '\u200b', ADDRESS), ('https：／／api.example.com/v1', ADDRESS), (f' <{ADDRESS}> ', ADDRESS),
    ('api。example。com/v1', ADDRESS), ('api.example.com/v1', ADDRESS), ('https:/api.example.com/v1', ADDRESS),
    ('https//api.example.com/v1', ADDRESS), (ADDRESS + '/chat/completions', ADDRESS), (ADDRESS + '/responses/', ADDRESS), ('localhost:11434/v1', 'http://localhost:11434/v1'),
    ('192.168.1.5:1234/v1', 'http://192.168.1.5:1234/v1'), ('[::1]:1234/v1', 'http://[::1]:1234/v1'),
    ('nas:11434', 'http://nas:11434')])
def test_an_address_becomes_one_that_can_be_opened(typed, meant):
    assert clean_address(typed) == meant


@pytest.mark.parametrize('address', [
    ADDRESS, ADDRESS + '/', 'http://127.0.0.1:1234/v1', 'http://[::1]:11434', 'wss://dashscope.aliyuncs.com/api-ws/v1/realtime',
    'https://x.example.com/v1/chat/completions?api-version=2024-10-21', 'deepseek', ''])
def test_a_good_address_and_a_mere_word_stay_as_they_are(address):
    assert clean_address(address) == address


@pytest.mark.parametrize('address', ['relay.example.com:3000/v1', '43.12.3.4:3000/v1'])
def test_a_guess_never_sends_the_key_unencrypted_through_the_internet(address):
    assert clean_address(address) == 'https://' + address


def test_a_model_name_keeps_its_spaces():
    assert clean_name(' Qwen 3 72B\u200b\n') == 'Qwen 3 72B'


def test_the_settings_store_what_was_meant(tmp_path):
    path = tmp_path / 'model_catalog.json'
    pasted = catalog({'api_key': [KEY + '\u200b', 'sk-second。'], 'base_url': ADDRESS + '。',
                      'models': [{'id': 'm0', 'name': 'M', 'model': 'model-a\u200b'}]},
                     connections=[{'id': 'c1', 'provider': 'custom', 'api_key': KEY + '。', 'base_url': 'api.example.com/v1',
                                   'service_overrides': {'tts': {'enabled': True, 'base_url': 'voice.example.com'}}}])
    stored = ModelCatalogService(path).save(pasted)
    profile, connection = stored['services']['llm']['profiles'][0], stored['connections'][0]
    assert profile['api_key'] == [KEY, 'sk-second']
    assert (profile['base_url'], profile['models'][0]['model']) == (ADDRESS, 'model-a')
    assert (connection['api_key'], connection['base_url']) == (KEY, ADDRESS)
    assert connection['service_overrides']['tts']['base_url'] == 'https://voice.example.com'


def test_settings_from_before_heal_when_they_are_read(tmp_path):
    path = tmp_path / 'model_catalog.json'
    path.write_text(json.dumps(catalog({'base_url': ADDRESS + '\u200b'}), ensure_ascii=False), encoding='utf-8')
    assert ModelCatalogService(path).load()['services']['llm']['profiles'][0]['base_url'] == ADDRESS
    assert '\u200b' not in path.read_text(encoding='utf-8')


def test_a_draft_is_tried_with_the_same_values(tmp_path):
    service = ModelCatalogService(tmp_path / 'model_catalog.json')
    for name in ('llm', 'search'):
        draft = catalog({'api_key': KEY + '\u200b', 'base_url': 'api.example.com/v1'}, service=name)
        profile = service.resolve_connections(draft)['services'][name]['profiles'][0]
        assert (profile['api_key'], profile['base_url']) == (KEY, ADDRESS)
        assert draft['services'][name]['profiles'][0]['api_key'] == KEY + '\u200b'


def test_the_tests_of_the_settings_page_use_the_same_values(tmp_path):
    with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
        from deeptutor.api.routers import settings
    from deeptutor.services.llm import factory
    from deeptutor.services.settings import provider_probe

    asked = []

    async def probe(binding, base_url, key, *rest):
        asked.append((base_url, key))
        return {'status': 'connected', 'models': []}

    async def models(binding, base_url, key, api_format):
        asked.append((base_url, key))
        return []

    service = ModelCatalogService(tmp_path / 'model_catalog.json')
    pasted = {'binding': 'custom', 'base_url': 'api.example.com/v1。', 'api_key': KEY + '\u200b'}
    with mock.patch.object(settings, 'get_model_catalog_service', return_value=service), \
         mock.patch.object(settings, 'get_settings_draft_service', return_value=mock.Mock(load=dict)), \
         mock.patch.object(settings, '_require_settings_admin'), \
         mock.patch.object(provider_probe, 'probe_provider', probe), mock.patch.object(factory, 'fetch_models', models):
        asyncio.run(settings.test_provider_connection(settings.ProviderProbePayload(**pasted)))
        asyncio.run(settings.fetch_models_from_provider(settings.FetchModelsPayload(**pasted)))
    assert asked == [(ADDRESS, KEY)] * 2


@pytest.mark.parametrize('service,resolve', [
    ('llm', provider_runtime.resolve_llm_runtime_config), ('embedding', provider_runtime.resolve_embedding_runtime_config),
    ('tts', provider_runtime.resolve_tts_runtime_config), ('stt', provider_runtime.resolve_stt_runtime_config),
    ('imagegen', provider_runtime.resolve_imagegen_runtime_config), ('videogen', provider_runtime.resolve_videogen_runtime_config)])
def test_a_key_that_no_request_can_carry_is_refused_like_a_wrong_one(service, resolve):
    # The service answers 401 to a request without a key, and the learner reads that the key is wrong.
    assert resolve(catalog({'api_key': f'密钥:{KEY}'}, service=service)).api_key == ''
    assert resolve(catalog({}, service=service)).api_key == KEY


def test_a_header_that_cannot_be_sent_does_not_stop_the_request():
    headers = {'X-Title': '我的笔记', 'X-Team\u200b': 'a\u00a0b', 'X Bad': '1', 'X-None': None}
    for written in (headers, json.dumps(headers)):
        config = provider_runtime.resolve_llm_runtime_config(catalog({'extra_headers': written}))
        assert config.extra_headers == {'X-Team': 'a b'}


@pytest.mark.parametrize('service,resolve', [
    ('llm', provider_runtime.resolve_llm_runtime_config), ('embedding', provider_runtime.resolve_embedding_runtime_config)])
def test_the_key_of_one_address_never_goes_to_another(service, resolve):
    saved = {'api_key': KEY, 'base_url': 'https://api.example.com/v1/embeddings', 'extra_headers': {'X-Team': 'a'}}
    here = {'api_key': '', 'base_url': 'http://192.168.1.5:1234/v1/embeddings'}
    config = resolve(catalog(here, saved, service=service))
    assert (config.api_key, config.extra_headers) == ('', {})
    # A second profile of the same address may still leave the key to the first.
    config = resolve(catalog({'api_key': '', 'base_url': 'https://API.example.com/v2/embeddings'}, saved, service=service))
    assert (config.api_key, config.extra_headers) == (KEY, {'X-Team': 'a'})
