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
