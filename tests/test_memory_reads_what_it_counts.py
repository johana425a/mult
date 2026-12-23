"""Memory counts a record as read only when the model has read it (ADR 0096)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))
sys.path.insert(0, str(ROOT))

from deeptutor.services.memory import paths  # noqa: E402
from deeptutor.services.memory.consolidator import tidy_work  # noqa: E402
from deeptutor.services.memory.consolidator.line_doc import parse_edits_payload  # noqa: E402
from deeptutor.services.memory.consolidator.meta import load_l2_meta, load_l3_meta  # noqa: E402
from deeptutor.services.memory.consolidator.modes import _runtime, dedup, update  # noqa: E402
from deeptutor.services.memory.consolidator.runs import get_run_manager, reset_run_manager_for_tests  # noqa: E402
from deeptutor.services.memory.settings import MemorySettings  # noqa: E402
from deeptutor.services.memory.snapshot.entity import Entity  # noqa: E402

NOTHING = '{"facts": []}'


def fact(number: int, text: str = '在学渗透压') -> str:
    return json.dumps({'facts': [{'text': f'{text} {number}', 'section': '', 'refs': [f'notebook:n{number}']}]},
                      ensure_ascii=False)


class UpdateMemory(unittest.TestCase):
    """Three records, one per part, and a model that answers as the test says."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.asked: list[dict] = []
        self.answers: list = []
        self.events: list[dict] = []
        settings = MemorySettings()
        records = [Entity(id=f'n{i}', label=f'笔记 {i}', ts=f'2026-12-2{i}T08:00:00+00:00', content='渗透压。' * 260)
                   for i in (1, 2, 3)]

        async def stream(*, outcome=None, **request):
            self.asked.append(request)
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            text, cut = answer if isinstance(answer, tuple) else (answer, False)
            if text:
                yield text
            if outcome is not None:
                outcome.finish_reason = 'length' if cut else 'stop'

        async def complete(**request):
            self.asked.append(request)
            raise self.offline

        self.offline = ConnectionError('connection reset by peer')
        for target, name, value in (
            (paths, 'memory_root', lambda: Path(folder.name)),
            (update, 'load_memory_settings', lambda: settings),
            (update.snap, 'read_snapshot', lambda _surface: records),
            (_runtime, 'llm_stream', stream),
            (_runtime, 'llm_complete', complete),
        ):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch('deeptutor.services.llm.get_llm_config', return_value=mock.Mock(model='mock'))
        patch.start()
        self.addCleanup(patch.stop)

    def update(self, *answers, layer: str = 'L2', key: str = 'notebook'):
        self.answers = list(answers)

        async def note(event: dict) -> None:
            self.events.append(event)

        return asyncio.run(update.update_records(layer, key, language='zh', budget=3, on_event=note))

    def seen(self) -> set[str]:
        return load_l2_meta('notebook').seen_entity_refs

    def document(self) -> str:
        path = paths.l2_file('notebook')
        return path.read_text('utf-8') if path.exists() else ''

    def test_the_records_go_to_the_model_in_three_parts(self) -> None:
        self.update(fact(1), fact(2), fact(3))
        self.assertEqual(self.seen(), {'notebook:n1', 'notebook:n2', 'notebook:n3'})
        self.assertEqual([event['parts_unread'] for event in self.events if event['stage'] == 'done'], [0])

    def test_a_model_that_cannot_be_reached_ends_the_run_and_says_why(self) -> None:
        with self.assertRaises(_runtime.ModelDidNotAnswer) as stopped:
            self.update(self.offline)
        self.assertIn('The model connection was interrupted.', str(stopped.exception))
        self.assertEqual(self.seen(), set())
        self.assertNotIn('done', [event['stage'] for event in self.events])

    def test_the_next_run_goes_on_where_this_one_stopped(self) -> None:
        with self.assertRaises(_runtime.ModelDidNotAnswer):
            self.update(fact(1), self.offline)
        self.assertIn('在学渗透压 1', self.document())
        self.assertIn('notebook:n1', self.seen())
        self.assertNotIn('notebook:n3', self.seen())
        asked = len(self.asked)
        self.update(NOTHING, fact(3), NOTHING)
        self.assertNotIn('笔记 1', self.asked[asked]['prompt'])
        self.assertIn('在学渗透压 3', self.document())
        self.assertEqual(self.document().count('在学渗透压 1'), 1)

    def test_a_model_that_spent_its_budget_thinking_is_asked_once_more(self) -> None:
        self.update('', fact(1), fact(2), fact(3))
        self.assertIsNone(self.asked[0].get('reasoning_effort'))
        self.assertEqual(self.asked[1]['reasoning_effort'], 'low')
        self.assertIn('在学渗透压 1', self.document())

    def test_a_part_without_a_readable_answer_is_read_next_time(self) -> None:
        self.update('好的，我来整理。', ('{"facts": [{"text": "在学', True), fact(2), fact(3))
        self.assertNotIn('notebook:n1', self.seen())
        self.assertIn('notebook:n3', self.seen())
        self.assertIn('no_answer', [event['stage'] for event in self.events])
        self.assertEqual([event['parts_unread'] for event in self.events if event['stage'] == 'done'], [1])

    def test_nothing_to_remember_is_an_answer(self) -> None:
        self.update(NOTHING, NOTHING, NOTHING)
        self.assertEqual(len(self.asked), 3)
        self.assertEqual(len(self.seen()), 3)

    def test_a_formula_does_not_lose_the_fact(self) -> None:
        self.update(r'{"facts": [{"text": "会用 $\Pi = iMRT$", "section": "", "refs": ["notebook:n1"]}]}', NOTHING, NOTHING)
        self.assertIn(r'会用 $\Pi = iMRT$', self.document())

    def test_the_summary_about_the_learner_keeps_the_same_rule(self) -> None:
        self.update(fact(1), fact(2), fact(3))
        with self.assertRaises(_runtime.ModelDidNotAnswer):
            self.update(self.offline, layer='L3', key='recent')
        self.assertEqual(load_l3_meta('recent').seen_l2_entry_ids, {})
        self.update('{"facts": [{"text": "在学渗透压", "section": "", "refs": ["notebook"]}]}', layer='L3', key='recent')
        self.assertEqual(len(load_l3_meta('recent').seen_l2_entry_ids['notebook']), 3)

    def test_a_learner_is_not_kept_waiting_by_many_repeats(self) -> None:
        with self.assertRaises(_runtime.ModelDidNotAnswer):
            self.update(self.offline)
        self.assertEqual([request['max_retries'] for request in self.asked], [1, 1])

    def test_removing_repeats_does_not_call_a_silent_model_finished(self) -> None:
        self.update(fact(1), fact(2), fact(3))
        self.answers = [self.offline]
        with self.assertRaises(_runtime.ModelDidNotAnswer):
            asyncio.run(dedup.dedup_round('L2', 'notebook', 1, 2, language='zh'))

    def test_the_run_ends_as_an_error_with_that_sentence(self) -> None:
        for name in ('activate_llm_selection', 'reset_llm_selection'):
            patch = mock.patch(f'deeptutor.services.model_selection.runtime.{name}', return_value=(None, None))
            patch.start()
            self.addCleanup(patch.stop)

        async def run():
            reset_run_manager_for_tests()
            manager = get_run_manager()
            with mock.patch.object(tidy_work, 'ask', side_effect=tidy_work.HostAway('no ledger')):
                handle = await manager.start(layer='L2', key='notebook', mode='update', language='zh', budget=3)
            while handle.active:
                await asyncio.sleep(0.01)
            return handle
        self.answers = [self.offline]
        handle = asyncio.run(run())
        self.assertEqual(handle.status, 'error')
        self.assertIn('The model connection was interrupted.', handle.error)


class Edits(unittest.TestCase):
    def test_a_formula_does_not_lose_the_correction(self) -> None:
        edits = parse_edits_payload(r'```json' '\n' r'{"edits": [{"op": "replace", "line": 3, "text": "会用 $\Pi$"}]}' '\n```')
        self.assertEqual(len(edits), 1)


if __name__ == '__main__':
    unittest.main()
