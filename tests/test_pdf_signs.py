"""Publishers' fonts for signs: the text of the PDF says "10 mg/mL", the page shows "10 μg/mL"."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import workspace_document_reader as reader  # noqa: E402

PLAIN = 'Helvetica'


def a_page(*pieces, names: dict[str, str] | None = None, characters: dict[str, dict[int, str]] | None = None,
           inside: bool = False) -> bytes:
    """A line made of pieces (font, text, raised); a font can name its glyphs, or say which characters they are.

    ``inside`` writes the fonts into the page, instead of a pointer to them.
    """
    names, characters = names or {}, characters or {}
    fonts = list(dict.fromkeys([PLAIN, *(font for font, *_ in pieces)]))
    show, x = '', 72.0
    for font, text, *raised in pieces:
        size, rise = (7, 5) if raised else (11, 0)
        show += f'BT /F{fonts.index(font)} {size} Tf 1 0 0 1 {x:.2f} {700 + rise} Tm <{text.encode("latin-1").hex()}> Tj ET\n'
        x += 0.6 * size * len(text) + 0.1
    objects = ['<</Type/Catalog/Pages 2 0 R>>', '<</Type/Pages/Kids[3 0 R]/Count 1>>', '', f'<</Length {len(show)}>>stream\n{show}endstream']
    places = []
    for font in fonts:
        extra = '/Encoding/WinAnsiEncoding' if font == PLAIN else ''
        if font in names:
            extra = f'/Encoding<</Type/Encoding/Differences[{names[font]}]>>'
        if font in characters:
            table = ''.join(f'<{code:02x}> <{character.encode("utf-16-be").hex()}> ' for code, character in characters[font].items())
            text = ('/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /A def /CMapType 2 def '
                    '1 begincodespacerange <00> <FF> endcodespacerange '
                    f'{len(characters[font])} beginbfchar {table}endbfchar endcmap end end')
            objects.append(f'<</Length {len(text)}>>stream\n{text}\nendstream')
            extra += f'/ToUnicode {len(objects)} 0 R'
        # Every glyph is 0.6 of the size wide, so that the pieces stand side by side; a control character of a text has no width.
        widths = '0 ' * 32 + '600 ' * 224 if font == PLAIN else '600 ' * 256
        objects.append(f'<</Type/Font/Subtype/Type1/BaseFont/{font}/FirstChar 0/LastChar 255/Widths[{widths}]{extra}>>')
        places.append(len(objects))
    resources = ' '.join(f'/F{index} ' + (objects[place - 1] if inside else f'{place} 0 R') for index, place in enumerate(places))
    objects[2] = f'<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<<{resources}>>>>>>'
    return ('%PDF-1.4\n' + ''.join(f'{number} 0 obj\n{content}\nendobj\n' for number, content in enumerate(objects, 1))
            + 'trailer<</Root 1 0 R>>').encode('latin-1')


class PdfSigns(unittest.TestCase):
    def read(self, *pieces, **fonts) -> str:
        """What the reader says; the same in the order of the page and in that of the file."""
        with pymupdf.open(stream=a_page(*pieces, **fonts), filetype='pdf') as document:
            text, written = (reader.page_text(document[0], sort=sort).strip() for sort in (True, False))
        self.assertEqual(text, written)
        return text

    def test_a_sign_with_a_name_that_only_its_publisher_knows(self) -> None:
        # Journal of Cell Biology, Journal of Biological Chemistry, Cell … up to about 2010.
        for font, name, sign in (
            ('ABCDEF+MathematicalPi-One', 'H9262', 'μ'), ('ABCDEF+MathematicalPi-One', 'H11006', '±'),
            # The library cuts this name at its 31st character.
            ('ABCDEF+Universal-GreekwithMathPi', 'H9251', 'α'), ('ABCDEF+Universal-GreekwithMathPi', 'H11011', '∼'),
            ('ABCDEF+AdvP4C4E74', 'C0', '−'), ('ABCDEF+AdvP4C4E74', 'C6', '±'), ('ABCDEF+AdvPSSym', 'C109', 'μ'),
            ('ABCDEF+MathPackEleven', 'afii9826', 'β'), ('ABCDEF+AdvminionSymbols', 'equals', '='),
        ):
            with self.subTest(font=font, name=name):
                self.assertEqual(self.read((PLAIN, 'of 10 '), (font, '\x01'), (PLAIN, 'M'), names={font: f'1/{name}'}), f'of 10 {sign}M')

    def test_a_letter_that_is_a_sign_in_one_font_only(self) -> None:
        greek, minus = 'AdvP3F4C13', 'AdvPS44A44B'
        self.assertEqual(self.read((PLAIN, '5 mg and 10 '), (greek, 'm'), (PLAIN, 'g in 20'), (minus, 'e'), (PLAIN, '30 mL, mean')),
                         '5 mg and 10 μg in 20–30 mL, mean')
        self.assertEqual(self.read((PLAIN, 'p '), ('AdvPS3FDD77', 'Z'), (PLAIN, ' 0'), ('AdvP4C4E51', ':'), (PLAIN, '05: Z')), 'p = 0.05: Z')

    def test_the_layouts_of_tex(self) -> None:
        self.assertEqual(self.read((PLAIN, 'p '), ('AdvP4C4E74', '\x14'), (PLAIN, ' 0.05 and n '), ('AdvP4C4E74', '\x15'), (PLAIN, ' 3')), 'p ≤ 0.05 and n ≥ 3')
        # In this one the PDF says itself what a bracket and an equals sign are.
        self.assertEqual(self.read((PLAIN, 'f'), ('TeX_CM_Maths_Symbols', '('), (PLAIN, 'x'), ('TeX_CM_Maths_Symbols', ')='), (PLAIN, '2')), 'f(x)=2')

    def test_a_minus_from_another_font_belongs_to_the_exponent(self) -> None:
        font = 'MathematicalPi-One'
        text = self.read((PLAIN, 'Kd of 10'), (font, '\x01', True), (PLAIN, '6', True), (PLAIN, ' M'), names={font: '1/H11002'})
        self.assertEqual(text, 'Kd of 10⁻⁶ M')

    def test_the_ends_of_a_strand_are_no_powers(self) -> None:
        self.assertEqual(self.read((PLAIN, 'from the 5'), ('AdvP4C4E74', '0', True), (PLAIN, ' to the 3'), ('AdvP4C4E74', '0', True), (PLAIN, ' end')),
                         'from the 5′ to the 3′ end')

    def test_private_characters_and_numbers_of_glyphs(self) -> None:
        self.assertEqual(self.read((PLAIN, '10 '), ('MathematicalPi-One', '\x6d'), (PLAIN, 'M'),
                                   characters={'MathematicalPi-One': {0x6D: '\ue06d'}}), '10 μM')
        self.assertEqual(self.read(('Calibri', 'ac\x01vity'), characters={'Calibri': {1: '\u019f'}}), 'activity')

    def test_plain_letters_for_what_was_drawn_in_another_way(self) -> None:
        self.assertEqual(self.read((PLAIN, 'speci'), ('AdvText', '\x01'), (PLAIN, 'c'), names={'AdvText': '1/fi'}), 'specific')
        self.assertEqual(self.read((PLAIN, '10 \xb5M')), '10 μM')
        self.assertEqual(self.read(('MathFont', '\x01\x02'), characters={'MathFont': {1: '𝑉', 2: '𝛼'}}), 'Vα')

    def test_the_marks_of_a_layout_program_are_no_text(self) -> None:
        self.assertEqual(self.read((PLAIN, 'one\x08two\x03 three\x07')), 'onetwo three')

    def test_the_line_above_a_root(self) -> None:
        self.assertEqual(self.read(('CMEX10', 'p\x21\x21\x21'), (PLAIN, 'n'), characters={'CMEX10': {0x70: 'p', 0x21: '\ufb03'}}), '√n')

    def test_rings_that_are_degrees(self) -> None:
        ring = {'Rings': {1: '\u25e6', 2: '\u02da'}}
        self.assertEqual(self.read((PLAIN, 'at 37'), ('Rings', '\x01'), (PLAIN, 'C and '), ('Rings', '\x02'), (PLAIN, 'C'), characters=ring), 'at 37°C and °C')
        self.assertEqual(self.read((PLAIN, 'at 2 '), ('Rings', '\x02'), (PLAIN, 'A'), characters=ring), 'at 2 ˚A')

    def test_letters_that_are_only_numbered(self) -> None:
        # The European Molecular Biology Organization's journal of 2000 says nothing about its letters.
        self.assertEqual(self.read(('AdvP6F00', '\x01\x02\x03'), names={'AdvP6F00': '1/C69/C117/C114'}), 'Eur')

    def test_a_font_that_is_written_into_the_page_itself(self) -> None:
        # Nobody can ask for the names of its glyphs, and the question made the whole document "damaged".
        self.assertEqual(self.read(('Symbol', 'a'), (PLAIN, ' and 10 '), ('AdvP3F4C13', 'm'), (PLAIN, 'M'), inside=True), 'α and 10 μM')

    def test_a_font_without_a_proof_stays_as_it_is(self) -> None:
        self.assertEqual(self.read((PLAIN, '10 '), ('AdvUnknown', 'm'), (PLAIN, 'M')), '10 mM')
        # The names of these glyphs are numbers without a meaning; the letters are right.
        self.assertEqual(self.read(('AdvPS_TTR', 'gel-'), names={'AdvPS_TTR': '45/C228 103/C252 108/C243'}), 'gel-')

    def test_no_table_changes_a_space(self) -> None:
        for font, layout in reader._PUBLISHERS_FONTS.items():
            self.assertNotIn(' ', layout, font)


if __name__ == '__main__':
    unittest.main()
