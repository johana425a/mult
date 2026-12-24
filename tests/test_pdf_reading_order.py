"""A paper in two columns is read down one column and then down the next, and a table row by row."""

from __future__ import annotations

from pathlib import Path
import re
import sys
import unittest

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import workspace_document_reader as reader  # noqa: E402

LEFT = (
    'The enzyme was kept on ice until it was',
    'mixed with its substrate, and the first',
    'sample was taken after ten seconds from',
    'every tube. We stopped the reaction with',
    'cold acid and spun the tubes for a minute',
)
RIGHT = (
    'before the product was measured at once',
    'with a plate reader. The rate was plotted',
    'against the amount of substrate, and the',
    'curve was fitted with the equation that',
    'Michaelis and Menten gave in their paper.',
)
THIRD = (
    'All values are means of three assays that',
    'were done on different days with enzyme',
    'from the same batch, and the error bars',
    'show the standard deviation of the mean',
    'for each of the amounts of the substrate.',
)


def plain(text: str) -> str:
    return ' '.join(text.split())


class PdfReadingOrder(unittest.TestCase):
    def page(self, *pieces, rotate: int = 0, fontname: str = 'helv') -> pymupdf.Page:
        """A page with text at given places, written in the given order: (x, y, text) or (x, y, text, angle)."""
        document = pymupdf.open()
        self.addCleanup(document.close)
        page = document.new_page()
        for x, y, text, *angle in pieces:
            page.insert_text((x, y), text, fontsize=9, fontname=fontname, rotate=angle[0] if angle else 0)
        if rotate:
            page.set_rotation(rotate)
            page = document.reload_page(page)
        return page

    @staticmethod
    def column(x: float, y: float, lines, step: float = 12):
        return [(x, y + step * number, line) for number, line in enumerate(lines)]

    def test_two_columns_are_read_one_after_the_other(self) -> None:
        for name, shift in (('lines at one height', 0), ('lines half a line apart', 6)):
            with self.subTest(name):
                page = self.page(*self.column(50, 100, LEFT), *self.column(310, 100 + shift, RIGHT))
                # Row by row the two columns would be mixed.
                self.assertNotIn(' '.join(LEFT), plain(page.get_text('text', sort=True)))
                # The sentence that goes on in the next column stays whole, too.
                self.assertEqual(plain(reader.page_text(page)), ' '.join(LEFT + RIGHT))
                # PDFs can store the right column first, even with staggered baselines.
                reversed_page = self.page(*self.column(310, 100 + shift, RIGHT), *self.column(50, 100, LEFT))
                self.assertEqual(plain(reader.page_text(reversed_page)), ' '.join(LEFT + RIGHT))

    def test_a_sentence_goes_on_in_the_next_column_without_a_gap(self) -> None:
        text = reader.page_text(self.page(*self.column(50, 100, LEFT), *self.column(310, 100, RIGHT)))
        self.assertIn('spun the tubes for a minute\nbefore the product was measured', text)

    def test_three_columns_below_a_figure(self) -> None:
        labels = [(60, 80, 'Control'), (260, 80, '5 min'), (460, 80, '10 min')]
        page = self.page(*labels, *self.column(30, 300, LEFT[:3]), *self.column(220, 300, RIGHT[:3]),
                         *self.column(410, 300, THIRD[:3]))
        text = plain(reader.page_text(page))
        for column in (LEFT[:3], RIGHT[:3], THIRD[:3]):
            self.assertIn(' '.join(column), text)
        self.assertIn('Control 5 min 10 min', text)

    def test_a_page_in_one_column_stays_as_it_was(self) -> None:
        page = self.page((50, 60, 'Methods'), *self.column(50, 100, LEFT + RIGHT), (290, 780, '4'))
        self.assertEqual(reader.page_text(page), page.get_text('text', sort=True))

    def test_a_formula_with_its_number_is_no_second_column(self) -> None:
        page = self.page(*self.column(50, 100, LEFT), (180, 172, 'v = Vmax S / (Km + S)'), (500, 172, '(1)'),
                         *self.column(50, 200, RIGHT))
        self.assertRegex(reader.page_text(page), r'v = Vmax S / \(Km \+ S\) +\(1\)\n')

    def test_a_table_keeps_its_rows_however_it_was_written(self) -> None:
        rows = (('Enzyme', 'Km', 'Vmax'), ('Hexokinase', '0.1 mM', '8 U'), ('Glucokinase', '10 mM', '30 U'), ('PFK', '0.05 mM', '12 U'))
        cells = [(50 + 150 * column, 300 + 14 * row, cell) for row, line in enumerate(rows) for column, cell in enumerate(line)]
        text = [*self.column(50, 100, LEFT), *self.column(310, 100, RIGHT)]
        for name, order in (('row by row', cells), ('column by column', sorted(cells))):
            with self.subTest(name):
                read = reader.page_text(self.page(*text, *order))
                self.assertIn(' '.join(LEFT + RIGHT), plain(read))
                for line in rows:
                    self.assertRegex(read, r' {2,}'.join(map(re.escape, line)))

    def test_the_cells_of_a_table_that_take_several_lines(self) -> None:
        def cell(x: float, y: float, *lines: str):
            return self.column(x, y, lines)

        page = self.page(
            *cell(50, 100, 'Competitive', 'inhibitor'), *cell(170, 100, 'binds to the active site and keeps', 'the substrate out of its place there'),
            *cell(390, 100, 'more substrate can take away the', 'effect of it, so Vmax is the same'),
            *cell(50, 140, 'Uncompetitive', 'inhibitor'), *cell(170, 140, 'binds only to the complex of the', 'enzyme and the substrate, not before'),
            *cell(390, 140, 'both of the constants fall by one', 'and the same factor in every case'),
        )
        lines = [line for line in reader.page_text(page).splitlines() if line.strip()]
        self.assertEqual(len(lines), 4)
        self.assertRegex(lines[0], r'^Competitive +binds to the active site and keeps +more substrate can take away the$')
        self.assertRegex(lines[3], r'^inhibitor +enzyme and the substrate, not before +and the same factor in every case$')

    def test_a_table_on_its_side_is_read_as_it_is_held(self) -> None:
        # The text runs upwards: x is the line and y the place in it.
        rows = (('Strain', 'Growth', 'Colour'), ('Wild type', 'fast', 'white'), ('Mutant one', 'slow', 'red'), ('Mutant two', 'none', 'none'))
        page = self.page(*((100 + 14 * row, 700 - 150 * column, cell, 90)
                           for row, line in enumerate(rows) for column, cell in enumerate(line)))
        text = reader.page_text(page)
        for line in rows:
            self.assertRegex(text, r' {2,}'.join(line))

        # A title and two outside identifiers must not detach from the six data cells.
        records = [(f'S{n:03}', 'Pier', str(n + 150), '12.1', '17.5', 'SW', '41', f'K{n:03}')
                   for n in range(1, 15)]
        for angle, rotation in ((90, 0), (270, 0), (90, 90)):
            with self.subTest(angle=angle, rotation=rotation):
                def point(x, y):
                    return (y, 790 - x) if angle == 90 else (595 - y, 50 + x)
                pieces = [(*point(0, 60), 'Water stations on the coast', angle)]
                pieces.extend((*point(88 * j, 100 + 22 * i), row[j], angle)
                              for j in range(8) for i, row in enumerate(records))
                lines = reader.page_text(self.page(*pieces, rotate=rotation)).splitlines()
                self.assertEqual([line.split() for line in lines if line.lstrip().startswith('S0')],
                                 [list(row) for row in records])

    def test_a_turned_page_is_read_like_the_upright_one(self) -> None:
        pieces = [*self.column(50, 100, LEFT), *self.column(310, 100, RIGHT)]
        self.assertEqual(plain(reader.page_text(self.page(*pieces, rotate=90))), ' '.join(LEFT + RIGHT))

    def test_the_stamp_in_the_margin_does_not_cut_the_lines(self) -> None:
        page = self.page((20, 500, 'arXiv:2301.00001v1 [q-bio.BM] 1 Jan 2023', 90), *self.column(50, 100, LEFT + RIGHT))
        text = plain(reader.page_text(page))
        self.assertIn(' '.join(LEFT + RIGHT), text)
        self.assertIn('arXiv:2301.00001v1 [q-bio.BM] 1 Jan 2023', text)

    def test_the_numbers_beside_the_lines_of_a_manuscript(self) -> None:
        lines = LEFT + RIGHT
        page = self.page(*((30, 100 + 12 * number, str(number + 1)) for number in range(len(lines))), *self.column(50, 100, lines))
        read = [line.split(maxsplit=1) for line in reader.page_text(page).splitlines() if line.strip()]
        self.assertEqual(read, [[str(number + 1), line] for number, line in enumerate(lines)])

    def test_two_text_boxes_on_a_slide(self) -> None:
        page = self.page((50, 60, 'Two kinds of inhibitors'), *self.column(50, 120, LEFT[:4], step=20), *self.column(310, 120, RIGHT[:4], step=20))
        text = plain(reader.page_text(page))
        self.assertIn(' '.join(LEFT[:4]), text)
        self.assertIn(' '.join(RIGHT[:4]), text)

    def test_columns_of_chinese_text(self) -> None:
        left = ('竞争性抑制剂与底物争夺酶的活性中心，', '增加底物的浓度可以减弱这种抑制作用，', '所以最大反应速度并不改变，而表观的', '米氏常数变大，双倒数图上的直线')
        right = ('在纵轴上相交。非竞争性抑制剂与活性', '中心以外的部位结合，增加底物的浓度', '不能减弱抑制作用，最大反应速度变小，', '米氏常数不变，直线在横轴上相交。')
        page = self.page(*self.column(50, 100, left), *self.column(310, 100, right), fontname='china-s')
        self.assertEqual(''.join(reader.page_text(page).split()), ''.join(left + right))

    def test_the_order_of_the_file_is_kept_when_it_is_asked_for(self) -> None:
        page = self.page(*self.column(310, 100, RIGHT), *self.column(50, 100, LEFT))
        self.assertEqual(plain(reader.page_text(page, sort=False)), ' '.join(RIGHT + LEFT))


if __name__ == '__main__':
    unittest.main()
