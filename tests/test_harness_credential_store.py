"""The Host's encrypted store keeps its file in the folder the Host names, whatever its name.

The Host writes UTF-8 to this helper. Read as text, the request came out in the code page of
the computer: "张三" became "寮犱笁", another folder, and the last byte of some names even
swallowed the backslash behind it.
"""
from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HELPER = Path(__file__).resolve().parents[1] / "integration" / "harness" / "credential_store.py"
spec = importlib.util.spec_from_file_location("harness_credential_store", HELPER)
store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(store)

GRANT = {"mcp:图书馆": {"kind": "oauth", "name": "学校图书馆 ☕"}}


class TheStoreInAnyFolder(unittest.TestCase):
    def _ask(self, code_page: str, request: dict):
        """One request as the Host sends it, one answer as the Host reads it."""
        sent = io.TextIOWrapper(io.BytesIO(json.dumps(request, ensure_ascii=False).encode("utf-8")), encoding=code_page)
        answer = io.BytesIO()
        printed = io.TextIOWrapper(answer, encoding=code_page, write_through=True)
        # Encryption belongs to Windows; here the folder and the words count.
        with patch.object(store, "crypt", lambda data, decrypt=False: data), patch.object(sys, "stdin", sent), \
             contextlib.redirect_stdout(printed):
            store.main()
        return json.loads(answer.getvalue().decode("utf-8"))

    def test_a_grant_comes_back_from_the_folder_it_was_kept_in(self):
        for code_page in ("cp936", "cp932", "cp1252"):
            for name in ("张三", "张三丰", "José 学习 软件"):
                with self.subTest(code_page=code_page, name=name), tempfile.TemporaryDirectory() as folder:
                    file = Path(folder).resolve() / name / "harness" / "credentials.dpapi"
                    self.assertEqual(self._ask(code_page, {"path": str(file), "action": "read"}), {})
                    self._ask(code_page, {"path": str(file), "action": "write", "value": GRANT})
                    self.assertEqual([item.name for item in Path(folder).iterdir()], [name])
                    self.assertEqual(json.loads(base64.b64decode(file.read_bytes())), GRANT)
                    self.assertEqual(self._ask(code_page, {"path": str(file), "action": "read"}), GRANT)


if __name__ == "__main__":
    unittest.main()
