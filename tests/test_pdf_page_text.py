"""The text of a PDF page must say what stands there: 10⁶ is not 106, and α is a letter."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'upstream' / 'DeepTutor'), str(ROOT)]

from deeptutor.reading._grounding import evidence_key, selection_range  # noqa: E402
from deeptutor.reading.models import TextQuoteSelector  # noqa: E402
from deeptutor.reading.search import locate_quote  # noqa: E402
from deeptutor.reading.store import _find_all_quote_spans, _find_quote_span  # noqa: E402
from scripts import workspace_document_reader as reader  # noqa: E402


def with_symbol_font(code: str, character: str) -> bytes:
    """A page in the font Symbol whose text layer names its codes as private characters."""
    show = f'BT /F1 12 Tf 20 60 Td <{code}> Tj ET'.encode()
    names = (
        '/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /A def /CMapType 2 def '
        '1 begincodespacerange <00> <FF> endcodespacerange '
        f'1 beginbfchar <{code}> <{character}> endbfchar endcmap end end'
    ).encode()
    objects = [
        b'<</Type/Catalog/Pages 2 0 R>>', b'<</Type/Pages/Kids[3 0 R]/Count 1>>',
        b'<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 100]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>',
        b'<</Length %d>>stream\n%s\nendstream' % (len(show), show),
        b'<</Type/Font/Subtype/Type1/BaseFont/Symbol/ToUnicode 6 0 R>>',
        b'<</Length %d>>stream\n%s\nendstream' % (len(names), names),
    ]
    body = b'%PDF-1.4\n'
    for number, content in enumerate(objects, 1):
        body += b'%d 0 obj\n%s\nendobj\n' % (number, content)
    return body + b'trailer<</Root 1 0 R>>'


class PdfPageText(unittest.TestCase):
    def page(self, *lines) -> pymupdf.Page:
        """A page of lines; a piece is (text, raised)."""
        document = pymupdf.open()
        self.addCleanup(document.close)
        page = document.new_page()
        for row, line in enumerate(lines):
            x, y = 72.0, 72.0 + 30 * row
            for text, raised in line:
                size = 7 if raised else 11
                page.insert_text((x, y - 5 * raised), text, fontsize=size)
                x += pymupdf.get_text_length(text, fontsize=size)
        return page

    def test_exponents_are_not_glued_to_their_number(self) -> None:
        page = self.page(
            [('Each mL holds 10', 0), ('6', 1), (' cells; Kd = 3.2 x 10', 0), ('-8', 1), (' mol/L', 0)],
            [('After n divisions there are 2', 0), ('n', 1), (' cells', 0)],
            [('At 37', 0), ('o', 1), ('C the yield was 35.2', 0), ('1', 1), (' %', 0)],
        )
        for sort in (True, False):
            text = reader.page_text(page, sort=sort)
            self.assertIn('Each mL holds 10⁶ cells; Kd = 3.2 x 10⁻⁸ mol/L', text)
            self.assertIn('there are 2ⁿ cells', text)
            self.assertIn('At 37°C the yield was 35.2¹ %', text)

    def test_charges_units_and_ordinals_stay_as_they_are(self) -> None:
        page = self.page([('Ca', 0), ('2+', 1), (' enters, area 5 cm', 0), ('2', 1), (', the 21', 0), ('st', 1), (' day', 0)])
        self.assertIn('Ca2+ enters, area 5 cm2, the 21st day', reader.page_text(page))

    def test_the_same_phrase_twice_keeps_both_exponents(self) -> None:
        page = self.page([('about 10', 0), ('6', 1), (' cells', 0)], [('about 10', 0), ('6', 1), (' cells', 0)])
        self.assertEqual(reader.page_text(page).count('about 10⁶ cells'), 2)

    def test_neighbouring_exponents_and_a_plain_number_with_the_same_digits(self) -> None:
        page = self.page([('10', 0), ('6', 1), (' to 10', 0), ('7', 1), (' cells', 0)], [('room 106', 0)])
        self.assertIn('10⁶ to 10⁷ cells\n', reader.page_text(page))
        self.assertIn('room 106', reader.page_text(page))
        # Two cells of a table with the same digits: nothing is changed by a guess.
        self.assertEqual(reader.page_text(self.page([('106', 0)], [('10', 0), ('6', 1)])).split(), ['106', '106'])

    def test_letters_of_the_symbol_font(self) -> None:
        for code, private, sign in (('61', 'F061', 'α'), ('AE', 'F0AE', '→'), ('E6', 'F8EB', '⎛')):
            with self.subTest(sign), pymupdf.open(stream=with_symbol_font(code, private), filetype='pdf') as document:
                self.assertEqual(document[0].get_text().strip(), chr(int(private, 16)))
                self.assertEqual(reader.page_text(document[0]).strip(), sign)

    def test_a_read_document_has_them(self) -> None:
        page = self.page([('Each mL holds 10', 0), ('6', 1), (' cells', 0)])
        with tempfile.TemporaryDirectory() as folder:
            page.parent.save(Path(folder) / 'cells.pdf')
            result = reader.handle_request({'action': 'read', 'root': folder, 'path': 'cells.pdf', 'ocr': 'off'})
        self.assertIn('10⁶ cells', result['text'])

    def test_a_quote_copied_from_the_page_is_still_found(self) -> None:
        # A browser copies the raised digits as plain ones.
        text = '每毫升 10⁶ 个细胞，Kd = 3.2 × 10⁻⁸ mol/L。'
        for quote in ('Kd = 3.2 × 10−8 mol/L', 'Kd = 3.2 × 10-8 mol/L', 'Kd = 3.2 × 10⁻⁸ mol/L'):
            with self.subTest(quote):
                start, end = selection_range(text, quote)
                self.assertEqual(text[start:end], 'Kd = 3.2 × 10⁻⁸ mol/L')
                self.assertGreaterEqual(locate_quote(text, quote), 0)
                self.assertIn(evidence_key(quote), evidence_key(text))
                selector = TextQuoteSelector(exact=quote, prefix='106 个细胞，', suffix='。')
                self.assertEqual(_find_quote_span(text, selector), (start, end))
                self.assertEqual(_find_all_quote_spans(text, selector), [(start, end)])

    def test_a_formula_is_found_without_its_lowered_numbers(self) -> None:
        text = '溶液里有 SO₄²⁻ 和 Ca2+。'
        for quote in ('SO42- 和 Ca2+', 'SO42− 和 Ca2+', 'SO₄²⁻ 和 Ca2+'):
            with self.subTest(quote):
                self.assertEqual(text[slice(*selection_range(text, quote))], 'SO₄²⁻ 和 Ca2+')
                self.assertIn(evidence_key(quote), evidence_key(text))


if __name__ == '__main__':
    unittest.main()
