"""An index that was not finished does not pay for the same vectors twice."""
from __future__ import annotations

import asyncio

import pytest

from deeptutor.knowledge.indexing_run import IndexingRun
from deeptutor.knowledge.kept_vectors import KeptVectors, forget_vectors

TEXTS = ['酶', 'the Michaelis constant', '\ud800']
VECTORS = [[0.5, -1.0, 2.0], [1.5, 0.0, 0.25], [3.0, 4.0, 5.0]]


def test_vectors_are_found_again_by_text_and_model(tmp_path):
    kept = KeptVectors(tmp_path, ('m', 3))
    assert kept.get(TEXTS) == [None] * 3
    kept.keep(TEXTS[:2], VECTORS[:2])
    kept.keep(TEXTS[2:], VECTORS[2:])
    assert kept.get(TEXTS[::-1]) == VECTORS[::-1]
    assert KeptVectors(tmp_path, ('m', 3)).get(['new', *TEXTS]) == [None, *VECTORS]
    assert KeptVectors(tmp_path, ('other', 3)).get(TEXTS) == [None] * 3
    forget_vectors(tmp_path)
    forget_vectors(tmp_path)
    assert KeptVectors(tmp_path, ('m', 3)).get(TEXTS) == [None] * 3


@pytest.mark.parametrize('harm', [lambda data: data[:-1], lambda data: data[:-20], lambda data: data[:-4] + b'\0\0\0\1', lambda data: data + b'\0' * 100])
def test_a_record_that_was_not_written_to_its_end_is_asked_for_again(tmp_path, harm):
    KeptVectors(tmp_path, 'm').keep(TEXTS, VECTORS)
    path = tmp_path / '.indexing-vectors'
    whole = path.read_bytes()
    path.write_bytes(harm(whole))
    kept = KeptVectors(tmp_path, 'm')
    there = kept.get(TEXTS)
    assert there[:2] == VECTORS[:2]
    if there[2] is None:
        kept.keep(TEXTS[2:], VECTORS[2:])
    kept.keep(['more'], [[7.0, 8.0, 9.0]])
    assert KeptVectors(tmp_path, 'm').get([*TEXTS, 'more']) == [*VECTORS, [7.0, 8.0, 9.0]]
    assert path.read_bytes()[:len(whole)] == whole


class Client:
    class config:
        binding, model, dim, effective_url, batch_size = 'custom', 'm', 3, 'u', 10

    def __init__(self):
        self.asked, self.out = [], False

    async def embed(self, texts, progress_callback=None, input_type=None):
        if self.out and len(self.asked) > 0:
            raise ConnectionError('out')
        self.asked.append(list(texts))
        return [[float(len(text)), 1.0, 2.0] for text in texts]


def test_a_build_after_a_failure_asks_only_for_the_rest(tmp_path, monkeypatch):
    from deeptutor.services.rag.pipelines.llamaindex import embedding_adapter as adapter

    client = Client()
    monkeypatch.setattr(adapter, 'get_embedding_client', lambda *_a: client)
    model = adapter.CustomEmbedding()

    async def build(ends):
        async with IndexingRun(tmp_path, [], task_id='t') as run:
            made = [await model._aget_text_embeddings(['a', 'bb']), await model._aget_text_embeddings(['bb', 'ccc'])]
            run.finish(ends)
            return made
    client.out = True
    with pytest.raises(ConnectionError):
        asyncio.run(build('completed'))
    client.out = False
    assert asyncio.run(build('completed')) == [[[1.0, 1.0, 2.0], [2.0, 1.0, 2.0]], [[2.0, 1.0, 2.0], [3.0, 1.0, 2.0]]]
    assert client.asked == [['a', 'bb'], ['ccc']]
    # The index is published, so nothing is left behind, and a question is never kept.
    assert not (tmp_path / '.indexing-vectors').exists()
    asyncio.run(model._aget_text_embeddings(['a']))
    assert client.asked[-1] == ['a'] and not (tmp_path / '.indexing-vectors').exists()


def test_a_thread_whose_run_was_stopped_asks_for_nothing_more(tmp_path, monkeypatch):
    from contextvars import copy_context

    from deeptutor.knowledge.indexing_run import IndexingCancelled
    from deeptutor.services.rag.pipelines.llamaindex import embedding_adapter as adapter

    client = Client()
    monkeypatch.setattr(adapter, 'get_embedding_client', lambda *_a: client)
    model = adapter.CustomEmbedding()

    async def story():
        async with IndexingRun(tmp_path, [], task_id='t') as run:
            thread = copy_context()
            await asyncio.to_thread(thread.run, model._get_text_embeddings, ['a'])
            run.finish('cancelled')
        with pytest.raises(IndexingCancelled):
            await asyncio.to_thread(thread.run, model._get_text_embeddings, ['b'])
    asyncio.run(story())
    assert client.asked == [['a']]
