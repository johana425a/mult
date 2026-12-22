"""Portal error messages follow the public default language (English, ADR 0018).

Clients localize by the error code; the portal itself never answers in a fixed
other language.
"""
from pathlib import Path
import ast
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PortalMessageLanguageTests(unittest.TestCase):
    def test_portal_strings_are_english(self):
        tree = ast.parse((ROOT / 'portal/app.py').read_text('utf-8'))
        offending = [node.lineno for node in ast.walk(tree)
                     if isinstance(node, ast.Constant) and isinstance(node.value, str)
                     and re.search(r'[\u3040-\u30ff\u4e00-\u9fff]', node.value)]
        self.assertEqual(offending, [], 'portal/app.py has non-English learner text on these lines')


if __name__ == '__main__':
    unittest.main(verbosity=2)
