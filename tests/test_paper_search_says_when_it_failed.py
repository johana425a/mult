"""A search that failed must not read as "there are no such papers" (ADR 0024)."""
import asyncio
import datetime
import types

import arxiv
import pytest

from deeptutor.tools import paper_search_tool
from deeptutor.tools.builtin import PaperSearchToolWrapper
from deeptutor.tools.knowledge_frontier import _render_report, _search_papers


@pytest.fixture
def arxiv_answers(monkeypatch):
    def set_answer(answer):
        monkeypatch.setattr(arxiv.Client, 'results', lambda _self, _search: answer())
        monkeypatch.setattr(paper_search_tool, '_RETRY_DELAY_S', 0)
        monkeypatch.setattr(paper_search_tool, '_REQUEST_TIMEOUT_S', 0.05)
    return set_answer


def raises(error):
    def answer():
        raise error
    return answer


def silent():
    import time
    time.sleep(0.3)
    return []


def search(**arguments):
    return asyncio.run(PaperSearchToolWrapper().execute(query='ATP synthase', **arguments))


@pytest.mark.parametrize('answer', [silent, raises(ConnectionError('proxy')), raises(arxiv.HTTPError('u', 1, 503)), raises(arxiv.HTTPError('u', 1, 429))],
                         ids=['silent', 'no connection', 'down', 'too many requests'])
def test_a_failed_search_is_not_an_empty_one(arxiv_answers, answer):
    arxiv_answers(answer)
    result = search()
    assert not result.success and 'was not searched' in result.content and 'found' not in result.content
    papers, errors = asyncio.run(_search_papers(queries=['ATP synthase'], max_results=3, years_limit=3))
    report = _render_report(kb_name='生化', focus='', document_count=1, kb_summary='', queries=['ATP synthase'], papers=papers, query_errors=errors)
    assert 'not searched completely' in report and 'were found' not in report


def test_papers_left_out_for_their_age_are_mentioned(arxiv_answers):
    old = types.SimpleNamespace(published=datetime.datetime(1997, 1, 1), entry_id='http://arxiv.org/abs/9701.00001v1',
                                authors=[types.SimpleNamespace(name='P. Boyer')], title='Binding change', summary='')
    arxiv_answers(lambda: [old])
    assert 'years_limit 0' in search().content
    assert 'Binding change' in search(years_limit=0).content
    arxiv_answers(list)
    assert search(years_limit=0).content == 'No arXiv preprints found for this query.'
