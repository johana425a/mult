"""Figures of a page as pictures of their own. The pages are drawn here and the model is scripted."""
import asyncio
import io
import base64
import json
import unittest

from PIL import Image, ImageDraw

from integration import lesson_figures as figures


def page(drawing=True, paper=255, size=(1100, 1500)):
    """A page of text lines with one plot, its axis labels and a caption below it."""
    picture = Image.new('RGB', size, (paper,) * 3)
    draw = ImageDraw.Draw(picture)
    for line in list(range(80, 380, 30)) + list(range(960, 1400, 30)):
        draw.rectangle((90, line, 1000, line + 10), fill='black')
    if drawing:
        draw.line((300, 450, 300, 800, 800, 800), fill='black', width=4)      # the axes
        draw.line((300, 800, 780, 470), fill='blue', width=4)
        draw.rectangle((240, 600, 262, 660), fill='black')                    # the label of the vertical axis
        draw.rectangle((500, 822, 640, 842), fill='black')                    # the label of the horizontal axis
        draw.rectangle((200, 880, 900, 890), fill='black')                    # the caption
    return picture


def data(picture):
    output = io.BytesIO()
    picture.save(output, 'PNG')
    return 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode()


def snapshot(*pictures, **flags):
    return {'text': 'fixture', 'images': [data(picture) for picture in pictures],
            'image_sources': [{'image_index': index + 1, 'asset_id': f'pdf-page:{index + 1}', 'role': 'page', 'locator': {'page': index + 1},
                               'document_sha256': 'a' * 64, 'source_document_name': 'lecture.pdf', **flags} for index, picture in enumerate(pictures)]}


def answer(*rows):
    return json.dumps({'figures': [{'page': name, 'box': box, 'shows': 'A straight line'} for name, box in rows]})


class LessonFigureTests(unittest.TestCase):
    def cut(self, material, reply):
        asked = []
        async def model(messages, seconds):
            asked.append(messages)
            if isinstance(reply, Exception): raise reply
            return reply
        return asyncio.run(figures.cut_out_figures(material, {}, call_model=model)), asked

    def test_a_figure_comes_out_with_its_labels_and_without_the_caption(self):
        # The box of the model touches both axis labels: the cut must hold them whole.
        for paper in (255, 232):
            with self.subTest(paper=paper):
                result, asked = self.cut(snapshot(page(paper=paper), page(False, paper)), answer(('p1', [230, 295, 735, 555])))
                self.assertEqual(len(asked), 1)
                self.assertEqual([part['text'] for part in asked[0][0]['content'][1:] if part['type'] == 'text'], ['Page picture p1:', 'Page picture p2:'])
                self.assertEqual([source.get('has_figure') for source in result['image_sources'][:2]], [True, False])
                self.assertEqual(len(result['images']), 3)
                cut = result['image_sources'][2]
                self.assertEqual((cut['image_index'], cut['role'], cut['shows'], cut['locator'], cut['source_document_name']),
                                 (3, 'figure', 'A straight line', {'page': 1}, 'lecture.pdf'))
                left, top, right, bottom = (round(value * size) for value, size in zip(cut['bbox'], (1100, 1500, 1100, 1500)))
                self.assertTrue(220 <= left <= 240 and 430 <= top <= 450, (left, top))
                self.assertTrue(800 <= right <= 820 and 842 <= bottom <= 860, (right, bottom))
                self.assertEqual(figures.open_picture(result['images'][2]).size, (right - left, bottom - top))

    def test_a_page_that_nobody_could_look_at_stays_whole(self):
        for reply in (RuntimeError('offline'), 'no list', answer(('p9', [1, 1, 500, 500])), answer(('p1', [500, 1, 1, 500]))):
            with self.subTest(reply=str(reply)[:20]):
                result, _ = self.cut(snapshot(page()), reply)
                self.assertEqual(len(result['images']), 1)
                self.assertNotIn('has_figure', result['image_sources'][0])

    def test_pages_of_text_and_pictures_of_their_own_are_not_sent(self):
        for material in (snapshot(page(False), has_figure=False), snapshot(page(), role='figure'), {'text': 'fixture', 'images': [], 'image_sources': []}):
            result, asked = self.cut(material, answer())
            self.assertEqual((asked, result), ([], material))

    def test_a_repeated_run_changes_nothing(self):
        first, _ = self.cut(snapshot(page()), answer(('p1', [230, 295, 735, 555]), ('p1', [240, 300, 730, 560])))
        self.assertEqual(len(first['images']), 2)  # The same figure named twice is one picture.
        second, asked = self.cut(first, answer())
        self.assertEqual((asked, second), ([], first))

    def test_a_page_that_is_one_figure_is_shown_as_it_is(self):
        poster = Image.new('RGB', (900, 1200), 'white')
        ImageDraw.Draw(poster).rectangle((30, 30, 870, 1170), outline='black', width=8)
        result, _ = self.cut(snapshot(poster), answer(('p1', [20, 15, 980, 985])))
        self.assertEqual([(source['role'], source['shows']) for source in result['image_sources']], [('figure', 'A straight line')])

    def test_a_large_scan_becomes_a_small_picture(self):
        noise = Image.effect_noise((1100, 1500), 40).convert('RGB')
        shrunk = figures.data_url(noise)
        self.assertTrue(shrunk.startswith('data:image/jpeg;base64,'))
        self.assertLess(len(shrunk), len(data(noise)) * .6)
        self.assertTrue(figures.data_url(page()).startswith('data:image/png;base64,'))


if __name__ == '__main__':
    unittest.main()
