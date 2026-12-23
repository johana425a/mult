"""Files are listed in the order in which their chapters are numbered (ADR 0046)."""
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'upstream/DeepTutor'), str(ROOT)]

from deeptutor.utils.natural_order import by_number

# The page has the same lists in web/tests/natural-order.test.ts.
CASES = json.loads((ROOT / 'upstream/DeepTutor/web/tests/fixtures/names-in-order.json').read_text(encoding='utf-8'))


class NamesInOrder(unittest.TestCase):
    def test_every_list_keeps_its_order(self):
        for names in CASES:
            shuffled = names[:]
            random.Random(7).shuffle(shuffled)
            self.assertEqual(sorted(shuffled, key=by_number), names)

    def test_any_two_names_can_be_compared(self):
        names = [name for names in CASES for name in names] + ['', '第', '十', '（）', '第１２章', '二〇二六年', '一百零三', '第两百章']
        self.assertEqual(len(sorted(names, key=by_number)), len(names))
        self.assertEqual(by_number('第一百零三节'), by_number('第103节'))
        self.assertEqual(by_number('第１２章'), by_number('第十二章'))
        # Not a number here: only the letters count.
        self.assertEqual(by_number('三羧酸循环'), ('三羧酸循环',))
        self.assertEqual(by_number('一元二次方程.pdf'), ('一元二次方程.pdf',))

    def test_a_goal_reads_the_chapters_of_a_folder_in_their_order(self):
        from deeptutor.learning import corpus_index, knowledge_documents

        chapters = [f'第{word}章.md' for word in ('一', '二', '三', '十', '十一')]
        with tempfile.TemporaryDirectory() as folder:
            for name in chapters:
                (Path(folder) / name).write_text('酶', encoding='utf-8')
            listed = [row[0] for row in corpus_index._list_files(Path(folder)).texts]
        self.assertEqual(listed, chapters)
        self.assertEqual(knowledge_documents._first_of(chapters[::-1], 5, goal='酶', taught=()), chapters)


if __name__ == '__main__':
    unittest.main()
