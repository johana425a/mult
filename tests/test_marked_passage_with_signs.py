"""A passage that the learner marks in a paper whose text says other letters than its pages (ADR 0103)."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'upstream/DeepTutor'), str(ROOT)]

from deeptutor.reading._grounding import grounding_context, selection_range, shown_passage  # noqa: E402

PAGE = ('Cells were kept in 10 mM Tris and 5 μM inhibitor (50 μg/mL) for 10–20 min at 37 °C,\n'
        'where p = 0.05 and α-tubulin was at 10⁻⁶ M. The activity\nof β-gal was ≥ 3-fold. 细胞在 5 μM 中培养。')


class MarkedPassage(unittest.TestCase):
    def test_the_signs_of_the_page_take_the_place_of_the_copied_letters(self) -> None:
        for copied, shown in (
            ('5 mM inhibitor (50 mg/mL) for 10e20 min', '5 μM inhibitor (50 μg/mL) for 10–20 min'),
            ('p Z 0:05 and a-tubulin', 'p = 0.05 and α-tubulin'), ('at 37 8C', 'at 37 °C'),
            # Older papers: a control character, or nothing at all.
            ('\x01-tubulin was at 10\x026 M', 'α-tubulin was at 10⁻⁶ M'), ('5 M inhibitor (50 g/mL)', '5 μM inhibitor (50 μg/mL)'),
            ('acƟvity of b-gal was 3-fold', 'activity of β-gal was ≥ 3-fold'), ('细胞在 5 mM 中培养', '细胞在 5 μM 中培养'),
        ):
            with self.subTest(copied=copied):
                self.assertEqual(shown_passage(PAGE, copied), shown)

    def test_a_passage_that_the_page_holds_stays_as_it_was_copied(self) -> None:
        for copied in ('10 mM Tris', '10-20 min', 'The activity of', '细胞在 5 μM 中'):
            self.assertEqual(shown_passage(PAGE, copied), copied)

    def test_a_passage_that_is_not_on_the_page_is_not_found(self) -> None:
        for copied in ('5 nM inhibitor', '细胞在 5 mM 中培育', 'nothing of this', '\x01', ''):
            self.assertIsNone(selection_range(PAGE, copied))
            self.assertEqual(shown_passage(PAGE, copied), copied)

    def test_a_few_letters_that_can_be_two_things_stay_as_they_are(self) -> None:
        self.assertEqual(shown_passage('5 μM and αM', '\x01M'), '\x01M')
        self.assertEqual(shown_passage('5 μM and 6 μM', '\x01M'), 'μM')

    def test_a_row_of_signs_does_not_take_for_ever(self) -> None:
        self.assertIsNone(selection_range('−' * 4000 + '≥' * 4000, 'e' * 1000 + '\x01' * 900 + '-' * 1000 + 'x'))

    def test_an_extension_works_with_the_words_of_the_page(self) -> None:
        with patch('deeptutor.services.config.load_config_with_main', return_value={}):
            from deeptutor.api.routers.reading_extensions import _verified_selection

        self.assertEqual(_verified_selection('5 mM inhibitor (50 mg/mL)', PAGE), '5 μM inhibitor (50 μg/mL)')
        self.assertEqual(_verified_selection('5 nM inhibitor', PAGE), '')

    def test_the_part_around_the_passage_is_the_context(self) -> None:
        text = 'x ' * 3000 + PAGE + ' y' * 3000
        self.assertIn('50 μg/mL', grounding_context(text, '5 mM inhibitor (50 mg/mL)', max_chars=400))

    def test_the_question_carries_the_passage_as_the_page_shows_it(self) -> None:
        with patch('deeptutor.services.config.load_config_with_main', return_value={}):
            from deeptutor.api.routers import reading
        from deeptutor.capabilities.reading.capability import MATERIAL_ID_KEY, VIEWPORT_KEY, ReadingCapability
        from deeptutor.core.context import UnifiedContext
        from deeptutor.reading.source_revision import resolve_media_revision
        from deeptutor.reading.store import ReadingStore
        from deeptutor.services.session._turn_runtime_shared import _reading_action_context, _request_snapshot_metadata
        from tests.test_pdf_signs import PLAIN, a_page

        folder = tempfile.TemporaryDirectory(prefix='marked-passage-')
        self.addCleanup(folder.cleanup)
        store = ReadingStore(Path(folder.name) / 'store')
        paper = Path(folder.name) / 'paper.pdf'
        paper.write_bytes(a_page((PLAIN, 'Cells grew with 10 '), ('AdvP3F4C13', 'm'), (PLAIN, 'M of it')))
        with pymupdf.open(paper) as document:
            copied = document[0].get_text().strip()
        self.assertIn('10 mM', copied)
        material = store.ingest(paper).material_id
        viewport = {'locator': 1, 'selection': '10 mM of it'}
        revision = store.manifest(material).revision
        with patch.object(reading, '_store', return_value=store), patch.object(
            reading, 'assert_learning_material'
        ) as authorize, patch.object(store, 'unit_text', side_effect=AssertionError) as extract:
            preview = asyncio.run(reading.selection_quote(
                material, reading.PassageSelection(revision=revision, **viewport)
            ))
            authorize.assert_called_once_with(material)
            resolved, admitted, _ = resolve_media_revision(store, material, revision, viewport)
            extract.assert_not_called()
        self.assertEqual(preview['quote'], '10 μM of it')
        self.assertEqual(viewport['selection'], '10 mM of it')
        self.assertEqual(resolved, revision)
        snapshot = _request_snapshot_metadata(
            payload={'reading_material_id': material, 'reading_material_revision': resolved,
                     'reading_viewport': admitted},
            content='この箇所を説明してください。', capability='reading', config={}, attachments=[],
            notebook_references=[], history_references=[], partner_group_references=[],
            question_notebook_references=[], book_references=[], persona='', memory_references=[],
            llm_selection=None,
        )['request_snapshot']
        self.assertEqual(snapshot['readingMaterialRevision'], revision)
        self.assertEqual(snapshot['readingSelection'], {'locator': 1, 'quote': preview['quote']})
        self.assertEqual(snapshot['readingViewport'], {'locator': 1, 'selection': preview['quote']})
        with patch('deeptutor.reading.ReadingStore', return_value=store):
            context = UnifiedContext(user_message='这是什么意思', language='zh',
                                     metadata={MATERIAL_ID_KEY: material, VIEWPORT_KEY: viewport})
            self.assertIn('>10 μM of it</selection>', ReadingCapability().pre_loop_seed(context))
            with patch.object(store, 'unit_text', return_value='Cells grew with 10 μM of it'):
                self.assertIn('Selected quote at page 1: 10 μM of it', _reading_action_context(material, viewport, '浓度'))


if __name__ == '__main__':
    unittest.main()
