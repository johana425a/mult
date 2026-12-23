"""Which pages of a PDF have to be seen, and which only have rules and boxes (ADR 0099)."""
from __future__ import annotations

import importlib.util
import io
from pathlib import Path
import tempfile

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('page_look_reader', ROOT / 'scripts/workspace_document_reader.py')
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)
BLUE, GREY, YELLOW = (0.1, 0.2, 0.5), (0.9, 0.9, 0.95), (1, 1, 0.4)


def picture(colour=(20, 80, 160)):
    from PIL import Image
    stream = io.BytesIO()
    Image.new('RGB', (120, 80), colour).save(stream, 'PNG')
    return stream.getvalue()


def text(page):
    """A page of a lecture: words at the left edge, line by line."""
    for number in range(12):
        page.insert_text((60, 420 + 20 * number), 'The enzyme binds its substrate before it reacts.', fontsize=11)


def read(draw, *, pages=1):
    document = pymupdf.open()
    for number in range(pages):
        page = document.new_page()
        text(page)
        draw(page, number)
    with tempfile.TemporaryDirectory(prefix='page-look-') as folder:
        (Path(folder) / 'lecture.pdf').write_bytes(document.tobytes())
        result = reader.handle_request({'root': folder, 'path': 'lecture.pdf', 'ocr': 'off', 'max_units': pages})
    assert result['ok'], result
    assert len(result['units']) == pages
    return result


def seen(draw, *, pages=1):
    """The numbers of the pages that a model has to look at."""
    return [unit['locator']['page'] for unit in read(draw, pages=pages)['units'] if unit.get('visual_pending')]


# What decorates a page. Its text says everything.

def rule_below_the_title(page, _):
    page.insert_text((60, 60), 'Enzyme kinetics', fontsize=20)
    page.draw_line((60, 70), (535, 70), color=BLUE, width=1.5)


def tinted_box(page, _):
    page.draw_rect((60, 100, 535, 160), color=BLUE, fill=GREY)
    page.insert_text((70, 130), 'Remember: Km is a concentration.', fontsize=11)


def round_boxes(page, _):
    for top in (100, 180):
        page.draw_rect((60, top, 535, top + 60), color=BLUE, radius=0.2)
        page.insert_text((70, top + 30), 'Remember: Km is a concentration.', fontsize=11)


def marker_behind_words(page, _):
    for number, start in enumerate((92, 150, 210, 97, 170)):
        page.draw_rect((start, 408 + 20 * number, start + 60, 423 + 20 * number), color=None, fill=YELLOW)


def underlined_words(page, _):
    for number in range(4):
        page.draw_line((92 + 9 * number, 422 + 20 * number), (140 + 9 * number, 422 + 20 * number), width=0.7)


def lines_between_sections(page, _):
    for top in (100, 220, 340, 400):
        page.draw_line((60, top), (535, top), color=(0.7, 0.7, 0.7))


def numbers_in_rings(page, _):
    for number in range(4):
        page.draw_circle((70, 100 + 40 * number), 9, color=BLUE)
        page.insert_text((67, 104 + 40 * number), str(number + 1), fontsize=10)


def quotation_bars(page, _):
    for top in (100, 150, 200, 250):
        page.draw_rect((60, top, 63, top + 30), color=None, fill=(0.8, 0.8, 0.8))
        page.insert_text((70, top + 18), 'A quotation.', fontsize=11)


def frame_of_the_paper(page, _):
    page.draw_rect(page.rect, color=None, fill=(1, 1, 1), overlay=False)


@pytest.mark.parametrize('draw', [rule_below_the_title, tinted_box, round_boxes, marker_behind_words, underlined_words,
                                  lines_between_sections, numbers_in_rings, quotation_bars, frame_of_the_paper])
def test_a_page_whose_text_says_everything_is_no_picture(draw):
    result = read(draw)
    unit = result['units'][0]
    assert not unit.get('visual_pending') and unit['visual_review_required'] is False
    assert unit.get('status') != 'partial' and result['coverage']['document_fully_read']
    assert 'visual_content_requires_model' not in unit['coverage']['unresolved']


# What only the page itself shows.

def photograph(page, _):
    page.insert_image((60, 100, 260, 240), stream=picture())


def curve(page, _):
    page.draw_line((60, 380), (300, 380))
    page.draw_line((60, 380), (60, 200))
    page.draw_bezier((60, 380), (90, 230), (150, 210), (300, 205), color=(0.8, 0, 0))


def curve_of_many_steps(page, _):
    page.draw_polyline([(60 + 2 * step, 380 - 170 * step / (step + 12)) for step in range(100)], color=(0.8, 0, 0))


def bars(page, _):
    for number, height in enumerate((60, 90, 40, 120)):
        page.draw_rect((80 + 50 * number, 380 - height, 110 + 50 * number, 380), color=None, fill=BLUE)


def thin_bars(page, _):
    for number in range(30):
        page.draw_rect((80 + 6 * number, 380 - 3 * (number % 9 + 1), 84 + 6 * number, 380), color=None, fill=BLUE)


def steps_with_arrows(page, _):
    for left, name in ((60, 'Glucose'), (300, 'G6P')):
        page.draw_rect((left, 200, left + 120, 240), color=BLUE)
        page.insert_text((left + 20, 224), name)
    page.draw_line((180, 220), (300, 220))
    page.draw_polyline([(290, 214), (300, 220), (290, 226)])


def steps_without_arrows(page, _):
    for left, name in ((60, 'Glucose'), (220, 'G6P'), (380, 'F6P')):
        page.draw_rect((left, 200, left + 100, 240), color=BLUE)
        page.insert_text((left + 20, 224), name)


def cycle(page, _):
    page.draw_circle((300, 250), 100, color=BLUE)
    page.insert_text((260, 250), 'Citric acid cycle')


def ring_of_a_molecule(page, _):
    points = [(300, 200), (326, 215), (326, 245), (300, 260), (274, 245), (274, 215)]
    for number in range(6):
        page.draw_line(points[number], points[(number + 1) % 6])


def table_with_a_grid(page, _):
    for row in range(4):
        page.draw_line((60, 100 + 30 * row), (360, 100 + 30 * row))
    for column in range(4):
        page.draw_line((60 + 100 * column, 100), (60 + 100 * column, 190))
        if column < 3:
            for row in range(3):
                page.insert_text((70 + 100 * column, 120 + 30 * row), f'{row}.{column}')


def table_with_level_rules(page, _):
    for top in (100, 124, 220):
        page.draw_line((60, top), (360, top))
    for row in range(4):
        for column in range(3):
            page.insert_text((70 + 100 * column, 116 + 28 * row), f'{row}.{column}')


def fraction(page, _):
    page.insert_text((60, 200), 'v =')
    page.insert_text((88, 192), 'Vmax [S]')
    page.draw_line((86, 197), (142, 197), width=0.6)
    page.insert_text((88, 208), 'Km + [S]')


@pytest.mark.parametrize('draw', [photograph, curve, curve_of_many_steps, bars, thin_bars, steps_with_arrows, steps_without_arrows, cycle,
                                  ring_of_a_molecule, table_with_a_grid, table_with_level_rules, fraction])
def test_a_figure_a_table_and_a_fraction_have_to_be_seen(draw):
    result = read(draw)
    assert result['units'][0]['visual_pending'] and result['next_tool'] == 'read_document_image'
    assert result['units'][0]['coverage']['pending_visual_assets'] == ['pdf-page:1']


def test_the_design_of_a_lecture_is_on_every_page_and_no_picture():
    logo = picture()

    def slide(page, number):
        page.draw_rect((0, 0, page.rect.width, 60), color=None, fill=BLUE)
        page.draw_bezier((0, 60), (200, 20), (400, 100), (595, 60), color=YELLOW)
        page.insert_image((500, 10, 560, 50), stream=logo)
        page.draw_line((60, 800), (535, 800))
        if number == 4:
            curve(page, number)
        if number == 7:
            page.insert_image((60, 100, 260, 240), stream=picture((200, 40, 40)))
    assert seen(slide, pages=10) == [5, 8]


def test_a_long_lecture_with_boxes_has_no_unseen_pictures():
    def page_of_it(page, number):
        rule_below_the_title(page, number)
        page.draw_rect((60, 100 + number, 535, 160 + 3 * number), color=BLUE, fill=GREY)
        page.insert_text((70, 130 + number), 'Remember: Km is a concentration.', fontsize=11)
    assert seen(page_of_it, pages=15) == []


def test_a_scan_with_a_short_header_is_still_a_picture():
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((60, 40), 'Page 1')
    page.insert_image((20, 60, 575, 820), stream=picture(), keep_proportion=False)
    with tempfile.TemporaryDirectory(prefix='page-look-') as folder:
        (Path(folder) / 'scan.pdf').write_bytes(document.tobytes())
        result = reader.handle_request({'root': folder, 'path': 'scan.pdf', 'ocr': 'off'})
    assert result['units'][0]['visual_pending'] and result['status'] == 'partial'
