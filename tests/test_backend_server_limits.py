"""The packaged learning service starts with DeepTutor's own server limits."""

import ast
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class BackendServerLimits(unittest.TestCase):
    def test_large_attachments_and_idle_connections_use_deeptutors_limits(self):
        # uvicorn's default of 16 MB per message cut the chat connection for any
        # attachment over about 12 MB, although the composer accepts 20 MB.
        tree = ast.parse((ROOT / "scripts/deeptutor_backend.py").read_text(encoding="utf-8"))
        run = next(node for node in ast.walk(tree) if isinstance(node, ast.Call)
                   and ast.unparse(node.func) == "uvicorn.run")
        given = {item.arg: ast.unparse(item.value) for item in run.keywords}
        self.assertEqual(given["ws_max_size"], "get_ws_max_size()")
        self.assertEqual(given["timeout_keep_alive"], "HTTP_KEEP_ALIVE_TIMEOUT")

    def test_the_message_limit_covers_the_largest_attachment_the_composer_takes(self):
        from deeptutor.services.config.runtime_settings import get_ws_max_size

        composer_limit = 20 * 1024 * 1024
        self.assertGreater(get_ws_max_size(), composer_limit * 4 / 3)

    def test_a_limit_that_the_learner_raises_needs_no_restart(self):
        # The server keeps the size it was started with.
        from deeptutor.services.config import runtime_settings

        highest = runtime_settings.CHAT_ATTACHMENT_MAX_TOTAL_MB_RANGE[1] * 1024 * 1024
        self.assertGreater(runtime_settings.get_ws_max_size(), highest * 4 / 3)


if __name__ == "__main__":
    unittest.main()
