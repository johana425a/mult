"""Loading a large library takes seconds, and must not stop the chats and screens of the app (ADR 0104, case 12)."""
import asyncio
import threading

import pytest

from deeptutor.services.llm import provider_factory
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.rag import service as rag


@pytest.mark.parametrize('binding, more, wanted', [
    ('openai', {}, ['openai_compat_provider', 'openai.resources']),
    ('openai', {'api_version': '2026-01-01'}, ['azure_openai_provider', 'openai.resources']),
    ('anthropic', {}, ['anthropic_provider', 'anthropic.resources']),
])
def test_a_provider_is_loaded_once_and_in_a_thread(monkeypatch, binding, more, wanted):
    loaded = []
    monkeypatch.setattr(provider_factory, '_loaded', set())
    monkeypatch.setattr(provider_factory, 'import_module',
                        lambda name: loaded.append((name.removeprefix('deeptutor.services.llm.provider_core.'), threading.current_thread())))
    config = LLMConfig(model='m', api_key='k', base_url='http://127.0.0.1:9/v1', binding=binding, provider_name=binding, **more)

    async def twice():
        await provider_factory.load_library(config)
        await provider_factory.load_library(config)
    asyncio.run(twice())
    assert [name for name, _ in loaded] == wanted
    assert threading.main_thread() not in {thread for _, thread in loaded}


def test_every_library_that_is_named_exists():
    names = {name for names in (*provider_factory._LIBRARIES.values(), provider_factory._OPENAI_COMPATIBLE) for name in names}
    for name in names:
        provider_factory.import_module(f'deeptutor.services.llm.provider_core.{name}' if name.endswith('_provider') else name)


def test_a_knowledge_base_is_opened_in_a_thread(monkeypatch, tmp_path):
    opened = []

    class Pipeline:
        async def search(self, **_asked):
            return {'answer': 'found'}
    monkeypatch.setattr(rag, 'get_pipeline', lambda **_asked: opened.append(threading.current_thread()) or Pipeline())
    service = rag.RAGService(kb_base_dir=str(tmp_path), provider='llamaindex')

    async def twice():
        await service._ready_pipeline('llamaindex')
        return await service._ready_pipeline('llamaindex')
    assert isinstance(asyncio.run(twice()), Pipeline)
    assert len(opened) == 1 and opened[0] is not threading.main_thread()


def test_the_library_of_alibabas_embeddings_is_loaded_in_a_thread(monkeypatch):
    from types import SimpleNamespace

    from deeptutor.services.embedding.adapters import dashscope_native as native
    from deeptutor.services.embedding.adapters.base import EmbeddingRequest

    loaded = []
    answer = SimpleNamespace(status_code=200, output={'embeddings': [{'embedding': [0.5], 'text_index': 0}]}, usage={})
    sdk = SimpleNamespace(TextEmbedding=SimpleNamespace(call=lambda **_asked: answer),
                          MultiModalEmbedding=SimpleNamespace(call=lambda **_asked: answer))
    monkeypatch.setattr(native, 'import_module', lambda _name: loaded.append(threading.current_thread()) or sdk)
    for model in ('text-embedding-v4', 'qwen3-vl-embedding'):
        adapter = native.DashScopeMultiModalEmbeddingAdapter({'model': model, 'api_key': 'k', 'dimensions': 0})
        told = asyncio.run(adapter.embed(EmbeddingRequest(texts=['酶'], model=model)))
        assert told.embeddings == [[0.5]]
    assert len(loaded) == 2 and threading.main_thread() not in loaded


def test_a_screen_that_needs_a_library_does_not_hold_up_the_answers():
    """Opening "new knowledge base" for the first time stopped every running answer for seconds."""
    from unittest import mock

    with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
        from deeptutor.api.routers import knowledge, tools
    for route in (knowledge.get_llamaindex_pipeline_config, tools.list_builtin_tools):
        assert not asyncio.iscoroutinefunction(route), f'{route.__name__} would load it on the event loop'


def test_the_web_pages_that_are_due_are_looked_up_in_a_thread(monkeypatch, tmp_path):
    from deeptutor.multi_user import paths
    from deeptutor.services.web_source.scheduler import WebSourceSyncScheduler

    monkeypatch.setattr(paths, 'USERS_ROOT', tmp_path)
    looked, kept = [], []

    class Bases:
        def __init__(self):
            looked.append(threading.current_thread())

        def get_all_web_sources(self):
            looked.append(threading.current_thread())
            return [('生化', {'id': 's1'}), ('生化', {'id': 's2', 'enabled': False})]

    class Jobs:
        def reconcile_sources(self, keys, *, scanned_owner_ids):
            kept.append(sorted(key[1:] for key in keys))
    asyncio.run(WebSourceSyncScheduler(repository=Jobs(), manager_factory=Bases)._synchronize_sources())
    assert looked and threading.main_thread() not in looked
    assert kept == [[('生化', 's1')]]


def test_looking_through_the_bases_reads_their_list_once(monkeypatch, tmp_path):
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    manager = KnowledgeBaseManager(base_dir=str(tmp_path))
    for number in range(6):
        folder = tmp_path / f'课程{number}'
        (folder / 'raw').mkdir(parents=True)
        (folder / 'metadata.json').write_text(
            f'{{"web_sources": [{{"id": "s{number}"}}], "github_sources": [{{"id": "g{number}"}}]}}', encoding='utf-8')
        manager.config['knowledge_bases'][folder.name] = {'path': folder.name}
    manager._save_config()
    asked = []
    known = manager.list_knowledge_bases
    monkeypatch.setattr(manager, 'list_knowledge_bases', lambda: asked.append(1) or known())
    for sources, letter in ((manager.get_all_web_sources, 's'), (manager.get_all_github_sources, 'g')):
        asked.clear()
        assert [(name, source['id']) for name, source in sources()] == [
            (f'课程{number}', f'{letter}{number}') for number in range(6)]
        assert len(asked) == 1


def test_the_repositories_that_are_due_are_looked_up_in_a_thread(monkeypatch, tmp_path):
    from deeptutor.knowledge import manager
    from deeptutor.services.github_source.sync_service import GitHubSourceSyncService

    looked = []

    class Bases:
        def __init__(self, base_dir):
            looked.append(threading.current_thread())

        def get_all_github_sources(self):
            looked.append(threading.current_thread())
            return []
    monkeypatch.setattr(manager, 'KnowledgeBaseManager', Bases)
    service = GitHubSourceSyncService(owner=object())
    service._base_dir = str(tmp_path)
    asyncio.run(service._sync_one_cycle())
    assert len(looked) == 2 and threading.main_thread() not in looked
