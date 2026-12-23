"""What a scanned page says depends on where its lines stand, not only on their words."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("scan_layout_reader", ROOT / "scripts" / "workspace_document_reader.py")
reader = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = reader
SPEC.loader.exec_module(reader)

PORTRAIT = 0.707


def line(text, left, top, width=None, score=0.99):
    return reader.ScanLine(text, left, top, left + (width or 0.018 * len(text)), top + 0.016, score)


def paragraph(words, left, top, count, width):
    return [line(f"{words}{number}", left, top + 0.02 * number, width) for number in range(count)]


class ScanLayoutTests(unittest.TestCase):
    def text(self, lines, shape=PORTRAIT):
        return reader.scan_text(reader.scan_content(lines, shape), shape)

    def test_a_table_keeps_its_numbers_and_its_rows(self):
        table = [("部位", "pO₂ / torr", "Hb 的 Y"), ("肺泡", "100", "0.98"), ("肌肉", "40", "0.77"), ("酶原", "5", "+"), ("突变体", "0", "有")]
        lines = [line("用 n = 2.8 计算，得到表 1。", 0.1, 0.40, 0.7)]
        for number, cells in enumerate(table):
            lines += [line(cell, 0.3 + 0.15 * at, 0.45 + 0.021 * number, 0.05) for at, cell in enumerate(cells)]
        lines.append(line("23", 0.49, 0.95, 0.02))
        self.assertEqual(self.text(lines).splitlines(), ["用 n = 2.8 计算，得到表 1。", *(" | ".join(cells) for cells in table)])

    def test_furniture_goes_only_from_the_edge_of_a_page(self):
        body = [line("酶促反应的速率取决于底物浓度。", 0.1, 0.2, 0.7), line("2026/12/22", 0.1, 0.3), line("3/4", 0.1, 0.4),
                line("序列可以从 https://www.uniprot.org 下载并比较。", 0.1, 0.5, 0.7), line("wenku.example.com/view/8a1f", 0.1, 0.6, 0.5)]
        edge = [line("2026/12/22 10:30", 0.02, 0.01), line("3/128", 0.9, 0.96), line("收藏", 0.5, 0.01)]
        self.assertEqual(self.text(body + edge).splitlines(), [item.text for item in body[:4]])
        # Two numbers side by side at the foot of a page are the last row of a table.
        self.assertEqual(self.text([*body[:1], line("20", 0.3, 0.9, 0.03), line("0.32", 0.5, 0.9, 0.04)]).splitlines()[-1], "20 | 0.32")

    def test_an_uncertain_single_character_is_noise(self):
        body = line("正文", 0.1, 0.3)
        self.assertEqual(self.text([body, line("l", 0.5, 0.5, 0.01, 0.6), line("→", 0.7, 0.5, 0.02)]), "正文")
        self.assertEqual(self.text([body, line("A", 0.5, 0.5, 0.01, 0.97)]), "正文\nA")

    def test_columns_and_two_book_pages_are_read_one_after_the_other(self):
        title = line("Trace-based compilation", 0.2, 0.05, 0.6)
        left, right = paragraph("左", 0.08, 0.12, 30, 0.40), paragraph("右", 0.52, 0.121, 30, 0.40)
        order = [item.text for item in (title, *left, *right)]
        self.assertEqual(self.text([title, *left, *right]).splitlines(), order)
        # A wide caption between two parts of a page keeps its place.
        caption = line("Figure 1. A caption across both columns", 0.1, 0.75, 0.8)
        below = [paragraph("下左", 0.08, 0.78, 6, 0.40), paragraph("下右", 0.52, 0.78, 6, 0.40)]
        self.assertEqual(self.text([title, *left, *right, caption, *below[0], *below[1]]).splitlines(),
                         [*order, caption.text, *(item.text for side in below for item in side)])
        # Two pages on one scan, one of them mostly a figure.
        first = [*paragraph("前页", 0.04, 0.1, 4, 0.4), line("0.5", 0.1, 0.4, 0.02), line("P50", 0.2, 0.402, 0.03), line("24", 0.04, 0.95, 0.02)]
        second = [*paragraph("后页", 0.55, 0.1, 9, 0.4), line("25", 0.94, 0.95, 0.02)]
        self.assertEqual(self.text([*first, *second], 1.41).splitlines(),
                         ["前页0", "前页1", "前页2", "前页3", "0.5 | P50", *(f"后页{number}" for number in range(9))])

    def test_a_table_with_wide_cells_is_not_split_into_columns(self):
        rows = [(f"特征{number}", f"竞争性抑制的说明{number}", f"非竞争性抑制的说明{number}") for number in range(8)]
        lines = [line(cell, at, 0.2 + 0.03 * number, width) for number, row in enumerate(rows)
                 for cell, at, width in zip(row, (0.08, 0.24, 0.56), (0.08, 0.28, 0.3))]
        self.assertEqual(self.text(lines).splitlines(), [" | ".join(row) for row in rows])

    def test_a_fraction_says_which_half_divides(self):
        lines = [line("米氏方程写作", 0.1, 0.30, 0.3), line("v =", 0.40, 0.350, 0.04), line("Vmax[S]", 0.47, 0.338, 0.10),
                 line("Km + [S]", 0.46, 0.362, 0.12), line("(1)", 0.80, 0.350, 0.03), line("式中 Km 是米氏常数。", 0.1, 0.40, 0.4)]
        self.assertEqual(self.text(lines).splitlines(), ["米氏方程写作", "v = (Vmax[S]) / (Km + [S]) | (1)", "式中 Km 是米氏常数。"])
        # A value on the next line of a list is no denominator.
        listed = [line("Km =", 0.1, 0.30, 0.05), line("2 mmol/L", 0.16, 0.30, 0.1), line("Vmax =", 0.1, 0.32, 0.06), line("10", 0.17, 0.32, 0.03)]
        self.assertEqual(self.text([line("数据", 0.1, 0.2), *listed]).splitlines(), ["数据", "Km = 2 mmol/L", "Vmax = 10"])

    def test_a_running_title_repeats_at_one_height_and_an_axis_title_does_not(self):
        pages = [[line("生物化学 第五章", 0.1, 0.03), line("氧分压 pO₂ / torr", 0.4, 0.52), line("第一页的正文", 0.1, 0.6)],
                 [line("生物化学 第五章", 0.12, 0.045), line("氧分压 pO₂ / torr", 0.4, 0.43), line("第二页的正文", 0.1, 0.6)]]
        self.assertEqual(reader.Document.furniture(pages), [{0}, {0}])
        self.assertEqual(reader.Document.furniture(pages[:1]), [set()])


class ScanReadingTests(unittest.TestCase):
    """The whole way of a scanned PDF, with a recognizer that returns prepared lines."""

    def read(self, pages, **options):
        import pymupdf
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "models").mkdir()
            for name in ("PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx", "ch_ppocr_mobile_v2.0_cls_mobile.onnx"):
                (root / "models" / name).write_bytes(b"test")
            document = pymupdf.open()
            picture = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 60, 85), False)
            picture.clear_with(240)
            for _ in pages:
                page = document.new_page(width=600, height=850)
                page.insert_image(page.rect, stream=picture.tobytes("png"))
            document.save(root / "scan.pdf")
            document.close()
            waiting = iter(pages)

            class Engine:
                def __init__(self, **_):
                    pass

                def __call__(self, pixels):
                    import io
                    from PIL import Image
                    width, height = Image.open(io.BytesIO(pixels)).size
                    lines = next(waiting)
                    return types.SimpleNamespace(
                        txts=tuple(item.text for item in lines), scores=tuple(item.score for item in lines),
                        boxes=[[[x * width, y * height] for x, y in ((item.left, item.top), (item.right, item.top), (item.right, item.bottom), (item.left, item.bottom))]
                               for item in lines])

            fake = types.SimpleNamespace(__file__=str(root / "__init__.py"), RapidOCR=Engine)
            with mock.patch.dict(sys.modules, {"rapidocr": fake}):
                return reader.handle_request({"root": str(root), "path": "scan.pdf", "ocr": "auto", **options})

    def test_a_scan_is_read_with_its_table_and_without_its_furniture(self):
        def page(number, head, top):
            return [line("生物化学讲义", 0.1, 0.03), line(head, 0.1, 0.1, 0.5), line("[S]", 0.3, top, 0.04), line("v", 0.5, top, 0.01),
                    line("10", 0.3, top + 0.02, 0.02), line("3.3", 0.5, top + 0.02, 0.03), line("5", 0.3, top + 0.04, 0.01), line("2.0", 0.5, top + 0.04, 0.03),
                    line(str(number), 0.5, 0.95, 0.02)]
        result = self.read([page(12, "没有抑制剂时测得的数据", 0.3), page(13, "加入抑制剂后测得的数据", 0.5)])
        texts = [unit["text"].splitlines() for unit in result["units"]]
        self.assertEqual(texts, [["没有抑制剂时测得的数据", "[S] | v", "10 | 3.3", "5 | 2.0"], ["加入抑制剂后测得的数据", "[S] | v", "10 | 3.3", "5 | 2.0"]])
        self.assertEqual((result["coverage"]["ocr_filtered_lines"], result["coverage"]["ocr_watermark_lines"]), (2, 2))
        self.assertNotIn("_scan", json.dumps(result, ensure_ascii=False))
        for unit in result["units"]:
            self.assertEqual((unit["char_end"], unit["total_chars"]), (len(unit["text"]), len(unit["text"])))

    def test_a_page_cut_by_the_text_budget_keeps_no_private_data(self):
        long = [line(f"第{number}行正文内容足够长，用来超过这次读取的字数上限。", 0.1, 0.1 + 0.02 * number, 0.8) for number in range(40)]
        result = self.read([long], max_chars=300)
        self.assertTrue(result["units"][0]["truncated_unit"])
        self.assertNotIn("_scan", json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main(verbosity=2)
