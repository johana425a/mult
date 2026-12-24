"""A draft of the settings is the learner's changes, not a copy of all services (ADR 0067)."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace

import pytest

from deeptutor.api.routers import settings as routes
from deeptutor.services.config.model_catalog import CATALOG_SECRET_MASK, ModelCatalogService, redact_catalog_secrets
from deeptutor.services.config.settings_draft import SettingsDraftService


def provider(name, *models, key='key-of-'):
    return {'id': name, 'name': name, 'binding': 'openai', 'base_url': 'https://example.test/v1', 'api_key': key + name,
            'models': [{'id': one, 'name': one, 'model': one} for one in models]}


@pytest.fixture
def services(tmp_path, monkeypatch):
    live, draft = ModelCatalogService(tmp_path / 'catalog.json'), SettingsDraftService(tmp_path / 'draft.json')
    monkeypatch.setattr(routes, 'get_model_catalog_service', lambda: live)
    monkeypatch.setattr(routes, 'get_settings_draft_service', lambda: draft)
    monkeypatch.setattr(routes, 'get_current_user', lambda: SimpleNamespace(is_admin=True))
    monkeypatch.setattr(routes, '_runtime_catalog_write', nullcontext)

    def seed(catalog):
        catalog['services']['llm'] = {'active_profile_id': 'one', 'active_model_id': 'a',
                                      'profiles': [provider('one', 'a', 'b'), provider('two', 'c')]}
        catalog['services']['tts'] = {'active_profile_id': 'voice', 'active_model_id': 'v', 'profiles': [provider('voice', 'v')]}
    live.update(seed)
    return SimpleNamespace(live=live, draft=draft)


def page(services):
    """What the settings page holds after it was opened."""
    return redact_catalog_secrets(services.live.load())


def keep(services, catalog, base):
    return asyncio.run(routes.update_settings_draft(routes.SettingsDraftPayload(catalog=catalog, base=base)))


def llm(services):
    return services.live.load()['services']['llm']


def named(items):
    return {item['id']: item for item in items}


def test_applying_an_old_draft_changes_only_what_the_learner_changed(services):
    seen = page(services)
    mine = deepcopy(seen)
    mine['services']['tts']['profiles'][0]['name'] = 'my voice'
    mine['services']['llm']['profiles'][0]['api_key'] = 'typed later'
    keep(services, mine, seen)

    def meanwhile(catalog):  # A conversation chose another model, a sign-in added a service, a check found a window.
        bucket = catalog['services']['llm']
        bucket.update(active_profile_id='two', active_model_id='c')
        bucket['profiles'].append(provider('three', 'd'))
        bucket['profiles'][0]['models'][1]['context_window'] = '200000'
        bucket['profiles'][1]['api_key'] = 'a new key'
        del bucket['profiles'][0]['models'][0]
    services.live.update(meanwhile)

    shown = asyncio.run(routes.get_settings_draft())['draft']
    assert 'base' not in shown and shown['catalog']['services']['llm']['active_profile_id'] == 'two'
    assert shown['catalog']['services']['tts']['profiles'][0]['name'] == 'my voice'
    assert all(item['api_key'] == CATALOG_SECRET_MASK for item in shown['catalog']['services']['llm']['profiles'])

    asyncio.run(routes.apply_catalog())
    bucket = llm(services)
    profiles = named(bucket['profiles'])
    assert (bucket['active_profile_id'], bucket['active_model_id']) == ('two', 'c') and set(profiles) == {'one', 'two', 'three'}
    assert (profiles['one']['api_key'], profiles['two']['api_key']) == ('typed later', 'a new key')
    assert [(item['id'], item.get('context_window')) for item in profiles['one']['models']] == [('b', '200000')]
    assert services.live.load()['services']['tts']['profiles'][0]['name'] == 'my voice'
    assert services.draft.load()['catalog'] is None


def test_what_the_learner_chose_removed_or_added_in_the_draft_counts(services):
    seen = page(services)
    mine = deepcopy(seen)
    mine['services']['llm'].update(active_model_id='b')
    mine['services']['llm']['profiles'] = [mine['services']['llm']['profiles'][0], provider('mine', 'm')]
    keep(services, mine, seen)
    services.live.update(lambda catalog: catalog['services']['llm'].update(active_profile_id='two', active_model_id='c'))
    asyncio.run(routes.apply_catalog())
    bucket = llm(services)
    assert (bucket['active_profile_id'], bucket['active_model_id']) == ('one', 'b')
    assert set(named(bucket['profiles'])) == {'one', 'mine'}


def test_a_draft_of_an_earlier_version_is_applied_as_before(services):
    mine = page(services)
    mine['services']['llm'].update(active_model_id='b')
    keep(services, mine, None)
    services.live.update(lambda catalog: catalog['services']['llm'].update(active_profile_id='two', active_model_id='c'))
    asyncio.run(routes.apply_catalog())
    assert llm(services)['active_model_id'] == 'b'
