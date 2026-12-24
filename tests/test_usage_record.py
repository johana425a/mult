"""One record of what every model call used and cost, and the learner's limit (ADR 0101)."""
import asyncio
from datetime import datetime, timezone
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'upstream' / 'DeepTutor')]

from deeptutor.services.llm import spending_limit, usage_ledger  # noqa: E402
from deeptutor.services.llm.metrics import TurnUsage, current_usage, measure_provider_call  # noqa: E402
from deeptutor.services.llm.model_prices import PRICES, call_cost, listed_cost  # noqa: E402
from deeptutor.services.session.usage_statistics import aggregate_usage  # noqa: E402
from integration.model_usage import record_host_calls  # noqa: E402

QUIET = datetime(2026, 12, 23, 12, tzinfo=timezone.utc).timestamp()   # a Wednesday, 12:00 UTC
BUSY = datetime(2026, 12, 23, 2, tzinfo=timezone.utc).timestamp()
SUNDAY = datetime(2026, 12, 20, 2, tzinfo=timezone.utc).timestamp()


def call(provider='openai', model='gpt-6.2-sol', prompt=1_000, answer=100, **more):
    return {'resolved_provider_id': provider, 'resolved_model_id': model, 'prompt_tokens': prompt,
            'completion_tokens': answer, 'total_tokens': prompt + answer, **more}


@pytest.mark.parametrize('record, at, dollars', [
    # 600 new, 300 from the cache, 100 written to it, 100 answered.
    (call(cache_read_input_tokens=300, cache_creation_input_tokens=100), QUIET, (600 * 2 + 300 * .1 + 100 * 2.5 + 100 * 10) / 1e6),
    # The whole request takes the long rate, from 272,001 input tokens on.
    (call(prompt=272_000, answer=0), QUIET, .544), (call(prompt=272_001, answer=0), QUIET, 272_001 * 4 / 1e6),
    (call('deepseek', 'deepseek-flash'), QUIET, (1_000 * .15 + 100 * .6) / 1e6),
    (call('deepseek', 'deepseek-flash'), BUSY, (1_000 * .3 + 100 * 1.2) / 1e6),
    (call('deepseek', 'deepseek-v4-flash'), SUNDAY, (1_000 * .15 + 100 * .6) / 1e6),
    (call('anthropic', 'claude-haiku-4-5-20251001'), QUIET, (1_000 + 100 * 5) / 1e6),
    # A refused request costs nothing; an answer that broke off does.
    (call(status='failed', estimated=True), QUIET, 0),
    (call(status='interrupted', estimated=True), QUIET, (1_000 * 2 + 100 * 10) / 1e6),
])
def test_a_call_costs_what_the_provider_lists(record, at, dollars):
    assert call_cost(record, at) == pytest.approx(dollars)


@pytest.mark.parametrize('provider, model', [('openai', 'gpt-4o'), ('openai_codex', 'gpt-6.2-sol'), ('custom', 'gpt-6.2-sol'),
                                             ('openai', 'gpt-6.2-sol-mini'), ('ollama', 'qwen'), ('', ''), (None, None)])
def test_an_unknown_price_is_unknown_and_never_that_of_another_model(provider, model):
    assert call_cost(call(provider, model), QUIET) is None


def test_there_is_one_price_table():
    assert listed_cost('gpt-6.2-sol', 1_000_000, 0) == 2
    assert listed_cost('gpt-4o', 1_000_000, 0) == 0
    others = [path for path in (ROOT / 'upstream/DeepTutor/deeptutor').rglob('*.py')
              if 'MODEL_PRICING' in path.read_text(encoding='utf-8')]
    assert others == []
    for prices in PRICES.values():
        for price in prices.values():
            assert 0 < price.cache_read < price.input <= price.cache_write < price.output


@pytest.fixture
def ledger(tmp_path):
    path = tmp_path / 'usage.sqlite3'
    with patch.object(usage_ledger, 'ledger_path', return_value=path), patch.object(spending_limit, 'ledger_path', return_value=path):
        yield path


def host_call(identity='stream-1', **more):
    return {'call_id': identity, 'started_at': time.time(), 'owner': None, 'provider': 'openai', 'model': 'gpt-6.2-sol',
            'session_id': 'unified_1', 'source': 'deepsteam-chat', 'status': 'completed', 'estimated': False,
            'prompt_tokens': 1000, 'completion_tokens': 100, 'total_tokens': 1100, 'cache_read_input_tokens': 400,
            'duration_seconds': 2.5, 'ttft_seconds': .5, 'generation_seconds': 2.0, **more}


def statistics(history, ledger):
    now = time.time()
    records = usage_ledger.combined_usage_records(history, now - 86400, now + 86400)
    return aggregate_usage(records, year=datetime.now(timezone.utc).year, timezone='UTC')


def turn(*calls):
    usage = TurnUsage()
    usage.calls = [{'estimated': False, 'prompt_tokens': 1000, 'completion_tokens': 100, 'total_tokens': 1100, 'model': 'gpt-6.2-sol',
                    'provider': 'openai', **value} for value in calls]
    return {'session_id': 'unified_1', 'turn_id': 'turn_1', 'created_at': time.time(), 'summaries': [usage.summary()]}


def test_a_host_call_and_its_turn_are_one_call(ledger):
    assert record_host_calls([host_call()]) == {'recorded': 1}
    assert record_host_calls([host_call()]) == {'recorded': 1}   # the Host sends again when it got no answer
    result = statistics([turn({'call_id': 'stream-1', 'recorded_by': 'host'})], ledger)
    assert (result.totals.total_calls, result.turns, result.sessions) == (1, 1, 1)
    assert result.totals.cost_usd == pytest.approx((600 * 2 + 400 * .1 + 100 * 10) / 1e6)
    assert result.totals.priced_calls == 1
    assert result.models[0].cost_usd == result.totals.cost_usd == sum(day.cost_usd for day in result.days)


def test_a_call_that_the_history_names_differently_after_a_restart_is_still_one(ledger):
    record_host_calls([host_call()])
    assert statistics([turn({'call_id': '17', 'recorded_by': 'host'})], ledger).totals.total_calls == 1


def test_answers_that_earlier_versions_recorded_twice_count_once(ledger):
    import json
    import sqlite3
    record_host_calls([host_call('a'), host_call('b', prompt_tokens=7)])
    with sqlite3.connect(ledger) as conn:   # as an earlier version wrote them: another id, no cost
        for identity, raw in conn.execute('SELECT call_id, usage_json FROM llm_calls').fetchall():
            old = {name: value for name, value in json.loads(raw).items() if name != 'cost_usd'}
            conn.execute("UPDATE llm_calls SET source = 'deepsteam-workspace', usage_json = ? WHERE call_id = ?", (json.dumps(old), identity))
    result = statistics([turn({'call_id': 'from-the-turn'})], ledger)
    assert result.totals.total_calls == 2   # 'a' is the turn's own call, 'b' is only here
    assert result.totals.priced_calls == 2


def test_only_numbers_of_known_accounts_are_kept(ledger):
    bad = [None, {}, host_call(started_at='soon'), host_call(call_id=''), host_call('x', owner='somebody-else')]
    assert record_host_calls([*bad, host_call('good', model='sk-secret', provider='https://relay', extra='text')]) == {'recorded': 1}
    content = ledger.read_bytes()
    assert b'sk-secret' not in content and b'relay' not in content and b'extra' not in content
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        record_host_calls('calls')


def provider_call(turn=None):
    async def answer(**_):
        return SimpleNamespace(finish_reason='stop', content='x', usage={'prompt_tokens': 10, 'completion_tokens': 1})

    async def run():
        token = current_usage.set(turn)
        try:
            return await measure_provider_call(answer, provider='openai', model='gpt-6.2-sol', messages=[])
        finally:
            current_usage.reset(token)
    return asyncio.run(run())


def test_the_limit_holds_back_new_work_and_never_a_running_turn(ledger):
    provider_call()
    spent = spending_limit.spent_this_month()
    assert spent == pytest.approx(30 / 1e6)
    spending_limit.set_monthly_limit(spent * 1.5)
    provider_call()
    with pytest.raises(spending_limit.SpendingLimitReached) as stopped:
        provider_call()
    provider_call(TurnUsage(session_id='unified_1', turn_id='turn_1'))   # was allowed to begin
    from deeptutor.services.llm import turn_recovery as recovery
    assert recovery.cause_of(stopped.value) == recovery.cause_of(text=str(stopped.value)) == 'spending_limit_reached'
    spending_limit.check_spending('ollama', 'qwen')   # costs nothing that we know of
    spending_limit.set_monthly_limit(None)
    provider_call()


def test_last_month_does_not_count(ledger):
    record_host_calls([host_call(started_at=time.time() - 32 * 86400)])
    assert spending_limit.spent_this_month() == 0


def test_a_turn_over_the_limit_ends_with_the_reason_before_any_call(ledger):
    from deeptutor.core.context import UnifiedContext
    from deeptutor.core.stream import StreamEventType
    from deeptutor.runtime.orchestrator import ChatOrchestrator
    ran = []

    class Capability:
        async def run(self, context, bus):
            ran.append(context)

    async def run():
        flow = ChatOrchestrator.__new__(ChatOrchestrator)
        flow._cap_registry = SimpleNamespace(get=lambda name: Capability(), list_capabilities=list)
        with patch('deeptutor.services.llm.spending_limit.check_spending_for_turn', side_effect=spending_limit.SpendingLimitReached):
            return [event async for event in flow.handle(UnifiedContext(session_id='s', user_message='x', language='zh', metadata={'turn_id': 't'}))]
    events = asyncio.run(run())
    failed = next(event for event in events if event.type == StreamEventType.ERROR)
    assert ran == [] and '花费' in failed.content and failed.metadata['cause_code'] == 'spending_limit_reached'


def test_a_damaged_limit_file_stops_nothing(ledger):
    spending_limit.set_monthly_limit(1)
    ledger.with_name('spending-limit.json').write_text('{', encoding='utf-8')
    assert spending_limit.monthly_limit() is None
    provider_call()
    with pytest.raises(ValueError):
        spending_limit.set_monthly_limit(-1)
