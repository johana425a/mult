"""The chat searches with the learner's own service when the model is not DeepSeek (ADR 0056)."""
import asyncio
from types import SimpleNamespace as NS

import httpx
import pytest
from fastapi import FastAPI

from deeptutor.services import search
from deeptutor.services.config import provider_runtime
from integration.web_search_route import install_web_search_route

HITS = [{'title': '线粒体', 'url': 'https://example.org/a', 'snippet': '产生 ATP', 'date': '2026-01-02'},
        {'title': 'script', 'url': 'javascript:alert(1)', 'snippet': 'x'}]


@pytest.fixture
def ask(monkeypatch):
    monkeypatch.setattr(provider_runtime, 'resolve_search_runtime_config',
                        lambda *a, **k: NS(api_key='secret-key-123', proxy=None))

    def run(answer, body=None):
        def web_search(query):
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(search, 'web_search', web_search)
        app = FastAPI()
        install_web_search_route(app, lambda request: None)

        async def post():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://test') as client:
                return await client.post('/api/contest/internal/web-search', json=body or {'query': '线粒体'})
        return asyncio.run(post())
    return run


def test_hits_reach_the_model_once_with_title_text_and_date(ask):
    reply = ask({'provider': 'duckduckgo', 'answer': '写了第二遍的结果', 'search_results': HITS,
                 'citations': [{'url': 'https://example.org/a', 'title': '线粒体'}, {'url': 'https://example.org/b', 'title': 'B'}]})
    assert reply.json() == {'provider': 'duckduckgo', 'sources': [
        {'url': 'https://example.org/a', 'title': '线粒体', 'snippet': '产生 ATP', 'publishedAt': '2026-01-02'},
        {'url': 'https://example.org/b', 'title': 'B'}]}


def test_the_answer_of_a_service_that_writes_one_is_kept(ask):
    reply = ask({'provider': 'perplexity', 'answer': '线粒体产生 ATP [1]', 'citations': [{'url': 'https://example.org/a'}]})
    assert reply.json()['content'] == '线粒体产生 ATP [1]'


def test_a_failed_search_says_so_where_to_change_it_and_no_key(ask):
    reply = ask(RuntimeError('searxng: GET http://127.0.0.1:1/?api_key=abc&q=x refused, secret-key-123'))
    detail = reply.json()['detail']
    assert (reply.status_code, detail['code']) == (502, 'web_search_failed')
    assert 'nothing was looked up' in detail['message'] and 'refused' in detail['message'] and 'Settings > Search' in detail['message']
    assert 'secret-key-123' not in detail['message'] and 'abc' not in detail['message']


def test_a_search_that_is_switched_off_is_no_empty_result(ask):
    reply = ask({'provider': 'none', 'error_code': 'search_provider_not_configured', 'answer': '...'})
    assert (reply.status_code, reply.json()['detail']['code']) == (409, 'web_search_off')


@pytest.mark.parametrize('body', [{'query': ' '}, {'query': 3}, {'query': 'x', 'provider': 'none'}, ['x']])
def test_only_a_query_is_accepted(ask, body):
    assert ask({}, body).status_code == 422


def test_a_searxng_whose_engines_all_refuse_is_no_empty_result(monkeypatch):
    from deeptutor.services.search.providers import searxng

    def answers(payload):
        reply = NS(status_code=200, json=lambda: payload)
        monkeypatch.setattr(searxng.requests, 'get', lambda *_, **__: reply)
        return searxng.SearxngProvider().search('ATP', base_url='http://127.0.0.1:8080')

    with pytest.raises(searxng.SearxngResponseError, match='CAPTCHA'):
        answers({'results': [], 'unresponsive_engines': [['google', 'Suspended: CAPTCHA']]})
    assert answers({'results': [], 'unresponsive_engines': []}).search_results == []
    found = answers({'results': [{'title': 'ATP', 'url': 'https://a.b'}], 'unresponsive_engines': [['google', 'timeout']]})
    assert [row.title for row in found.search_results] == ['ATP']
