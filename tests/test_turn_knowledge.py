"""Every library that was chosen is used, or the learner is told which one was not.

A conversation keeps the names that it was started with. Quizzes, reports and audio overviews
took the first name alone, and failed for good once that library had been deleted.
"""
import asyncio
import functools
import inspect
from types import SimpleNamespace as NS

import pytest

from deeptutor.agents._shared.turn_knowledge import library_name, turn_knowledge
from deeptutor.agents.research import pipeline as research
from deeptutor.agents.research.utils.citation_manager import CitationManager
from deeptutor.book.blocks._rag_helpers import optional_rag_lookup
from deeptutor.book.blocks.base import BlockContext
from deeptutor.book.engine import _source_limits
from deeptutor.book.export import render_book_markdown
from deeptutor.book.models import Block, BlockType, Book, Chapter, ExplorationReport, Page
from deeptutor.book.overview_copy import overview_copy
from deeptutor.capabilities.audio_overview import pipeline as overview
from deeptutor.capabilities.audio_overview.request_config import AudioOverviewRequestConfig
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.registry.tool_registry import get_tool_registry
from deeptutor.runtime.stream_bus import StreamBus
from tests.library_shelf import shelf


def _run_async_tests(names):
    """The release test runner has plain pytest without an asyncio plugin."""

    def runner(test):
        @functools.wraps(test)
        def run(*args, **kwargs):
            return asyncio.run(test(*args, **kwargs))

        return run

    for name, test in list(names.items()):
        if name.startswith('test_') and inspect.iscoroutinefunction(test):
            names[name] = runner(test)


def paged_library(monkeypatch, *opening):
    """PageIndex libraries without PageIndex: each opens with one tool of its provider."""
    async def bundle(name, _base_dir, *, provider):
        if name not in opening:
            raise ConnectionError('the service does not answer')
        tool = NS(name=f"{provider.replace('-', '_')}_read", get_definition=lambda: None)
        return NS(tools=(tool,), documents={f'{name}.pdf': f'doc-{name}'}, instructions=f'{provider}：先看目录。')
    monkeypatch.setattr('deeptutor.services.rag.pipelines.pageindex.tools.build_sdk_tool_bundle', bundle)


async def test_each_library_goes_to_the_tool_that_reads_it(monkeypatch):
    paged_library(monkeypatch, '手册', '图谱')
    chosen = ['生化', 'workspace:ws_1:kb:细胞', '手册', '图谱', '笔记', '助手', '生化', '', None]
    with shelf(生化='llamaindex', 细胞='lightrag', 手册='pageindex', 图谱='pageindex', 笔记='obsidian', 助手='subagent'):
        found = await turn_knowledge(chosen, registry=get_tool_registry())
    assert found.searched == ('生化', 'workspace:ws_1:kb:细胞') and found.vault == ('笔记', 'D:/Vault')
    assert [(library.name, library.documents) for library in found.paged] == [('手册', {'手册.pdf': 'doc-手册'}), ('图谱', {'图谱.pdf': 'doc-图谱'})]
    assert found.tool_names() == ['pageindex_read', 'obsidian_search', 'obsidian_read', 'obsidian_list']
    assert found.registry.get('pageindex_read') and found.registry.get('rag')
    # A connected agent is chosen in the same list and holds no documents: nothing to report.
    assert found.found and found.left_out == {} and found.notice('zh') == ''
    note = found.note('zh')
    for part in ('生化', '细胞', '每个都要查', '手册.pdf (doc_id: doc-手册)', '图谱.pdf', '先看目录', '只读的 Obsidian vault'):
        assert part in note
    assert note.count('先看目录') == 1


async def test_the_model_names_a_chosen_library_and_never_the_folder_of_a_vault():
    with shelf(生化='llamaindex', 细胞='llamaindex', 笔记='obsidian'):
        found = await turn_knowledge(['生化', '细胞', '笔记'], registry=get_tool_registry())
    schemas = found.registry.build_openai_schemas(['rag', 'web_search', 'obsidian_read'])
    found.narrow(schemas)
    named = {row['function']['name']: row['function']['parameters']['properties'] for row in schemas}
    assert named['rag']['kb_name']['enum'] == ['生化', '细胞'] and 'enum' not in named['web_search'].get('query', {})
    forgotten, chosen, forged = {'query': '酶'}, {'kb_name': '细胞'}, {'_vault_path': 'C:/', 'note': 'a'}
    found.bind('rag', forgotten), found.bind('rag', chosen), found.bind('obsidian_read', forged)
    assert forgotten['kb_name'] == '生化' and chosen['kb_name'] == '细胞' and forged['_vault_path'] == 'D:/Vault'


async def test_a_library_that_cannot_be_used_is_named_with_the_reason(monkeypatch):
    paged_library(monkeypatch)
    chosen = ['account:kb:旧资料', 'default', '生化', '手册', '摘录', '坏的', '笔记', '另一个笔记']
    with shelf(生化='llamaindex', 手册='pageindex', 摘录='marginnote4', 坏的='broken', 笔记='obsidian', 另一个笔记='obsidian'):
        found = await turn_knowledge(chosen, registry=get_tool_registry())
        only_searching = await turn_knowledge(chosen)
    assert found.searched == ('生化',) and found.vault[0] == '笔记'
    assert found.left_out == {'missing': ('旧资料',), 'unreadable': ('摘录', '另一个笔记'), 'failed': ('坏的', '手册')}
    told = found.notice('zh')
    assert '「旧资料」已经不在了' in told and '「摘录」「另一个笔记」里的内容这里还读不了' in told and '「坏的」「手册」这次没能打开' in told
    assert '“旧资料”' in found.notice('en') and 'kb:' not in told
    # Without tools of its own a caller can only search: the vault and the paged library are left out too.
    assert only_searching.searched == ('生化',) and only_searching.vault is None and only_searching.tool_names() == []
    assert set(only_searching.left_out['unreadable']) == {'摘录', '另一个笔记', '手册', '笔记'}
    assert (await turn_knowledge([])).notice('zh') == '' and library_name('workspace:ws_1:kb:细胞') == '细胞'


LLM = NS(binding='openai', model='gpt-x', api_key='k', base_url='u', api_version=None, extra_headers={}, reasoning_effort=None, max_output_tokens=None)


def text_of(stream, kind='content'):
    return ''.join(str(event.content) for event in stream._history if event.type.value == kind)


async def report(tmp_path, monkeypatch, chosen, outline):
    monkeypatch.setattr(research, 'get_llm_config', lambda: LLM)
    pipeline, stream = research.ResearchPipeline(language='zh', knowledge_bases=chosen), StreamBus()

    async def nothing(*_args, **_kwargs):
        return None

    async def planned(**_kwargs):
        return [research.SubTopicItem('酶的本质')]

    async def refined(*, topic, **_kwargs):
        return topic

    async def drive(**_kwargs):
        return []

    async def report_outline(**_kwargs):
        return research.ReportOutline(title='酶', sections=())

    async def step(*, expected_section_number, expected_title, **_kwargs):
        return f'## {expected_section_number}. {expected_title}\n\n酶是生物催化剂。'
    for name, value in {'_prepare_research_providers': nothing, '_decompose': planned, '_rephrase': refined, '_drive_queue': drive,
                        '_gen_report_outline': report_outline, '_stream_report_step': step}.items():
        monkeypatch.setattr(pipeline, name, value)
    monkeypatch.setattr(pipeline, '_build_client', lambda: None)
    monkeypatch.setattr(research, 'CitationManager', lambda research_id, cache_dir=None: CitationManager(research_id, cache_dir=tmp_path))
    result = await pipeline.run(context=UnifiedContext(session_id='s', user_message='酶', language='zh'), topic='酶', stream=stream,
                                confirmed_outline=[research.SubTopicItem('酶的本质')] if outline else None)
    return pipeline, stream, result


async def test_a_report_goes_on_without_a_library_that_was_deleted(tmp_path, monkeypatch):
    with shelf(生化='llamaindex', 细胞='llamaindex'):
        # The learner reads it below the outline, before a report of several minutes begins.
        _, stream, result = await report(tmp_path, monkeypatch, ['旧资料', '生化', '细胞'], outline=False)
        assert result['outline_preview'] and '「旧资料」已经不在了' in text_of(stream)
        pipeline, stream, result = await report(tmp_path, monkeypatch, ['旧资料', '生化', '细胞'], outline=True)
    shown = text_of(stream)
    assert shown.index('# 酶') < shown.index('「旧资料」已经不在了') < shown.index('未经查证')
    assert '「旧资料」已经不在了' in result['response'] and shown.count('「旧资料」') == 1
    # What the parts of the report search: every library that is there.
    monkeypatch.setattr(research, 'can_use_native_tool_calling', lambda **_kwargs: True)
    rag = next(row['function'] for row in pipeline._build_block_tool_schemas(['rag']))
    assert rag['parameters']['properties']['kb_name']['enum'] == ['生化', '细胞'] and 'rag' in pipeline._block_tool_names()
    assert '生化、细胞' in pipeline._kb_system_note() and '旧资料' not in pipeline._kb_system_note()


async def test_a_report_with_all_its_libraries_says_nothing_about_them(tmp_path, monkeypatch):
    with shelf(生化='llamaindex'):
        _, stream, _ = await report(tmp_path, monkeypatch, ['生化'], outline=True)
    assert '知识库' not in text_of(stream)


# --- audio overview ----------------------------------------------------------


def overview_of(answers, chunks=6):
    asked = {}

    async def search(_query, name, top_k):
        asked[name] = top_k
        if isinstance(answers[name], Exception):
            raise answers[name]
        return answers[name]
    pipeline = overview.AudioOverviewPipeline(language='zh', system_prompt='', instruction_prompt='', rag_search_func=search)
    config = AudioOverviewRequestConfig(max_context_chunks=chunks)
    return pipeline.retrieve(topic='酶', knowledge_bases=tuple(answers), request_config=config), asked


async def test_an_overview_draws_on_every_library_with_one_numbering():
    long = '酶' * 20_000
    call, asked = overview_of({
        '生化': {'answer': long, 'sources': [{'title': '生化.pdf', 'page': 3}, {'title': '生化.pdf', 'page': 9}]},
        'workspace:ws_1:kb:细胞': {'answer': '细胞器。', 'sources': [{'title': '细胞.pdf'}]}})
    found = await call
    assert [(row.source_id, library_name(row.kb_name), row.locator) for row in found.citations] == [('S1', '生化', '3'), ('S2', '生化', '9'), ('S3', '细胞', '')]
    assert '## 生化\n酶' in found.answer and '## 细胞\n细胞器。' in found.answer and len(found.answer) < 16_100
    assert set(asked.values()) == {3} and found.failed == ()
    script = overview.parse_script('{"segments": [{"speaker": "host", "text": "你好", "source_ids": ["S3"]}]}', found.citation_ids, '酶')
    assert '- [S3] 细胞.pdf（细胞）' in overview._transcript(script, found.citations, 'zh')
    call, asked = overview_of({'生化': {'answer': '酶', 'sources': [{'title': '生化.pdf'}]}}, chunks=1)
    found = await call
    assert asked == {'生化': 1} and found.answer == '酶'
    assert '- [S1] 生化.pdf\n' in overview._transcript(script, found.citations, 'zh')


async def test_one_library_without_an_answer_does_not_stop_the_overview():
    good, empty, broken = {'answer': '酶是蛋白质。'}, {'answer': '', 'sources': []}, {'needs_reindex': True, 'answer': 'stale'}
    call, _ = overview_of({'空的': empty, '生化': good, '旧的': broken, '断线': ConnectionError('offline')})
    found = await call
    assert found.answer == '酶是蛋白质。' and found.failed == ('旧的', '断线')
    for answers, reason in (({'空的': empty, '旧的': broken}, 'kb_unreadable'), ({'空的': empty, '也空': empty}, 'kb_empty')):
        with pytest.raises(overview.AudioOverviewError) as error:
            await overview_of(answers)[0]
        assert error.value.reason == reason


# --- books -------------------------------------------------------------------


async def test_a_page_of_a_book_asks_every_library(monkeypatch):
    texts = {'生化': '酶的活性中心降低反应的活化能。', '细胞': '酶在溶酶体里分解蛋白质，活性受 pH 影响。', '历史': '唐朝的科举制度。'}

    async def search(*, query, kb_name):
        if kb_name == '断线':
            raise ConnectionError('offline')
        return {'answer': texts[kb_name], 'sources': [{'id': f'{kb_name}-{n}', 'text': texts[kb_name]} for n in (1, 2)]}
    monkeypatch.setattr('deeptutor.tools.rag_tool.rag_search', search)
    names = ['旧资料', '生化', '断线', '历史', '细胞', '手册']
    ctx = BlockContext(book_id='b', chapter=Chapter(title='酶'), page=Page(book_id='b'), block=Block(type=BlockType.TEXT),
                       language='zh', knowledge_bases=names)
    with shelf(生化='llamaindex', 细胞='llamaindex', 历史='llamaindex', 断线='llamaindex', 手册='pageindex'):
        found = await optional_rag_lookup(query='酶的活性中心与活性', ctx=ctx)
        assert found.used and texts['生化'] in found.text and texts['细胞'] in found.text
        assert texts['历史'] not in found.text  # its nearest passage, but about something else
        assert [(anchor.kb_name, anchor.ref) for anchor in found.anchors] == [('生化', '生化-1'), ('细胞', '细胞-1'), ('生化', '生化-2'), ('细胞', '细胞-2')]
        ctx.knowledge_bases = ['历史']
        assert (await optional_rag_lookup(query='酶的活性中心与活性', ctx=ctx)).text == texts['历史']
        ctx.knowledge_bases = ['旧资料']
        assert not (await optional_rag_lookup(query='酶', ctx=ctx)).used


async def test_a_book_names_the_libraries_that_it_does_not_contain():
    exploration = ExplorationReport(unread_knowledge_bases=['account:kb:旧资料'])
    assert _source_limits(None, exploration, overview_copy('zh')) == ['这些资料没能读出来，书里没有用到：**旧资料**。']
    book = Book(id='b', title='酶学', language='zh', knowledge_bases=['account:kb:生化', '细胞'])
    assert '生化、细胞' in render_book_markdown(book, None, []) and 'account:' not in render_book_markdown(book, None, [])


async def test_a_deleted_library_does_not_take_the_page_tools_of_another_from_a_chat(monkeypatch):
    from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
    paged_library(monkeypatch, '手册')
    pipeline = AgenticLoopPipeline.__new__(AgenticLoopPipeline)
    monkeypatch.setattr(pipeline, '_selected_kbs', lambda _context: ['旧资料', '生化', '手册'], raising=False)
    with shelf(生化='llamaindex', 手册='pageindex'):
        bundles = await pipeline._pageindex_sdk_tool_bundles(NS())
    assert [name for name, _bundle in bundles] == ['手册']


_run_async_tests(globals())
