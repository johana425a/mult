"""A report that could not be finished continues from the sources already read."""
import asyncio
import json
import os
import time
from types import SimpleNamespace as NS

import pytest

from deeptutor.agents.research import checkpoint as checkpoints
from deeptutor.agents.research import pipeline as research
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.stream_bus import StreamBus

LLM = NS(binding='openai', model='gpt-x', api_key='k', base_url='u', api_version=None, extra_headers={},
         reasoning_effort=None, max_output_tokens=None)
OUTLINE = [research.SubTopicItem(title=title, overview='') for title in ('酶的结构', '酶动力学', '酶抑制')]


@pytest.fixture
def study(monkeypatch, tmp_path):
    """Run the confirmed outline as one turn; the blocks and the writer are scripted."""
    monkeypatch.setattr(research, 'get_llm_config', lambda: LLM)
    state = NS(looked_up=[], failing=set(), turn=0, write_fails=True, events=[], cited=[], known=[])

    async def block_research(self, *, block, queue, citations, **_kwargs):
        queue.mark_researching(block.block_id)
        state.looked_up.append(block.sub_topic)
        cite = citations.generate_research_citation_id(block.block_id)
        citations._citations[cite] = {'citation_id': cite, 'title': block.sub_topic}
        citations._save_citations()
        if block.sub_topic in state.failing:
            raise RuntimeError('the search is down')
        if block.sub_topic == '酶的结构' and len(queue.blocks) == 3:
            queue.append_child(parent=block, sub_topic='辅酶')
        queue.mark_completed(block.block_id)
        return research.ResearchedBlock(block=block, knowledge=f'{block.sub_topic}的资料 [{cite}]')

    async def write(self, *, blocks, citations, **_kwargs):
        state.known = [(block.block.sub_topic, block.knowledge) for block in blocks]
        state.cited = sorted(citations.get_all_citations())
        if state.write_fails:
            raise research.IncompleteReportError('报告未能完成')
        return '报告'
    monkeypatch.setattr(research.ResearchPipeline, '_research_block', block_research)
    monkeypatch.setattr(research.ResearchPipeline, '_write_report', write)

    def run(outline=OUTLINE, topic='酶', **changes):
        state.turn += 1
        state.looked_up.clear()
        folder = tmp_path / 'outputs' / 'deep_research' / 's' / f'turn-{state.turn}'
        folder.mkdir(parents=True)
        context = UnifiedContext(session_id='s', user_message=topic, **changes)
        context.runtime = NS(workspace=NS(output_dir=str(folder)))
        stream = StreamBus()
        pipeline = research.ResearchPipeline(language='zh', runtime_config={'queue': {'max_length': 5}})
        try:
            return asyncio.run(pipeline._run_inner(
                context=context, topic=topic, image_attachments=[], confirmed_outline=list(outline), stream=stream, client=None))
        except research.IncompleteReportError:
            return None
        finally:
            state.events = [event.content for event in stream._history if event.type.value == 'progress']
    state.run = run
    state.kept = lambda: sorted((tmp_path / 'outputs' / 'deep_research' / 's').glob('research-*'))
    return state


def test_after_a_failed_report_nothing_is_looked_up_again(study):
    assert study.run() is None
    assert study.looked_up == ['酶的结构', '酶动力学', '酶抑制', '辅酶']
    first, cited = study.known, study.cited
    study.write_fails = False
    assert study.run()['response'] == '报告'
    assert study.looked_up == [] and (study.known, study.cited) == (first, cited)
    assert '接着上次的研究：4 个子主题里有 4 个已经查完，直接沿用。' in study.events
    # A complete report has no use for them, and the next one is researched anew.
    assert study.kept() == []
    study.run()
    assert len(study.looked_up) == 4


def test_only_the_sub_topic_that_failed_is_looked_up_again(study):
    study.failing, study.write_fails = {'酶动力学'}, False
    assert study.run()['metadata']['partial'] is True
    study.failing = set()
    assert study.run()['metadata']['partial'] is False
    assert study.looked_up == ['酶动力学']
    assert [topic for topic, text in study.known if text] == ['酶的结构', '酶动力学', '酶抑制', '辅酶']
    # The source of the failed attempt is gone; the numbers start again.
    assert study.cited == ['CIT-1-01', 'CIT-2-01', 'CIT-3-01', 'CIT-4-01']


@pytest.mark.parametrize('change', [{'topic': '核酸'}, {'outline': OUTLINE[:2]}, {'knowledge_bases': ['生化']}])
def test_another_request_starts_its_own_research(study, change):
    study.run()
    study.run(**change)
    assert '酶的结构' in study.looked_up and len(study.kept()) == 2


def test_old_or_damaged_findings_are_looked_up_again(study, monkeypatch):
    study.run()
    file = study.kept()[0] / 'blocks.json'
    past = time.time() - checkpoints.MAX_AGE_SECONDS - 60
    os.utime(file, (past, past))
    study.run()
    assert len(study.looked_up) == 4
    for name, text in (('blocks.json', '{"blocks": ['), ('citations.json', '{'), ('blocks.json', json.dumps({'blocks': [{'block': {}, 'knowledge': 'x'}]}))):
        (study.kept()[0] / name).write_text(text, encoding='utf-8')
        study.run()
        assert len(study.looked_up) == 4 and study.cited[0] == 'CIT-1-01'


def test_research_goes_on_when_nothing_can_be_kept(study, monkeypatch):
    def refuse(*_args):
        raise OSError('disk full')
    monkeypatch.setattr(checkpoints, 'atomic_write_json', refuse)
    study.write_fails = False
    assert study.run()['response'] == '报告'


def test_without_a_workspace_nothing_is_kept(study):
    pipeline = research.ResearchPipeline(language='zh', runtime_config={})
    context = UnifiedContext(session_id='s', user_message='酶')
    context.runtime = NS(workspace=None)
    assert pipeline._checkpoint(context, '酶', OUTLINE) is None
