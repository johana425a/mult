"""A failed connection test names its cause, so the page can say what to check."""

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
import unittest
from unittest.mock import patch

import httpx
import openai

from deeptutor.services.config import test_runner
from deeptutor.services.config.test_runner import ConfigTestRunner, TestRun, connection_failure_code
from deeptutor.services.llm.exceptions import LLMAPIError


def refused(status, message):
    request = httpx.Request("POST", "https://provider.example/v1/chat/completions")
    response = httpx.Response(status, request=request)
    return openai.APIStatusError(message, response=response, body=None)


class ModelTestFailureCodeTests(unittest.TestCase):
    def test_each_cause_has_its_code(self):
        request = httpx.Request("POST", "https://provider.example/v1")
        for error, code in (
            (refused(401, "Incorrect API key provided"), "account_sign_in_required"),
            (refused(402, "Insufficient Balance"), "model_rate_or_quota_limit"),
            (refused(404, "The model `x` does not exist"), "model_not_found"),
            (refused(400, "Unsupported parameter"), "provider_rejected"),
            (refused(503, "Service unavailable"), "provider_unavailable"),
            (openai.APIConnectionError(request=request), "model_connection_failed"),
            (openai.APITimeoutError(request=request), "model_connection_failed"),
            (ValueError("LLM returned an empty response."), "internal_error"),
            # What the model adapter really raises: the words, without a status.
            (LLMAPIError("[custom] Error calling LLM: Connection error."), "model_connection_failed"),
            (LLMAPIError("[custom] Error: {'detail': 'Not Found'}"), "model_not_found"),
            (LLMAPIError("[custom] Error: {'message': 'Model Not Exist'}"), "model_not_found"),
            (LLMAPIError("[custom] Error: {'message': 'Service is too busy'}"), "provider_unavailable"),
            (
                LLMAPIError("[custom] Error: {'message': 'Authentication Fails, Your api key is invalid'}"),
                "account_sign_in_required",
            ),
        ):
            with self.subTest(code=code, error=type(error).__name__):
                self.assertEqual(code, connection_failure_code(error))

    def test_the_failed_event_carries_the_code_and_the_original_text(self):
        run = TestRun(id="r", service="llm")

        async def fail(*_args, **_kwargs):
            raise refused(401, "Incorrect API key provided")

        runner = ConfigTestRunner()
        runner._test_llm = fail
        runner._run_sync(run, {"services": {"llm": {"profiles": []}}})
        last = run.events[-1]
        self.assertEqual("failed", last["type"])
        self.assertEqual("account_sign_in_required", last["code"])
        self.assertIn("Incorrect API key", last["message"])

    def test_the_refusal_of_an_embedding_service_has_its_code(self):
        from deeptutor.services.embedding.adapters.base import EmbeddingProviderError

        for status, body, code in (
            (401, '{"error":"invalid api key"}', "account_sign_in_required"),
            (402, '{"error":"Insufficient Balance"}', "model_rate_or_quota_limit"),
            (404, '{"error":"model not found"}', "model_not_found"),
            (503, "busy", "provider_unavailable"),
        ):
            with self.subTest(status=status):
                error = EmbeddingProviderError(
                    f"HTTP {status}", status=status, body=body, model="bge", url="https://p.example/v1/embeddings", provider="openai_compat"
                )
                self.assertEqual(code, connection_failure_code(error))

    def test_an_embedding_address_nobody_answers_ends_the_test_soon(self):
        # It repeated for minutes, as if a library were being indexed.
        catalog = {
            "connections": [{"id": "c", "name": "x", "provider": "custom", "binding": "custom", "api_key": "k",
                             "base_url": "http://127.0.0.1:9/v1", "source_service": "embedding"}],
            "services": {"embedding": {"active_profile_id": "p", "active_model_id": "m", "profiles": [
                {"id": "p", "name": "x", "binding": "custom", "provider_ref": {"connection_id": "c"},
                 "models": [{"id": "m", "name": "bge", "model": "bge"}]}]}},
        }
        run = TestRun(id="r", service="embedding")
        started = time.monotonic()
        ConfigTestRunner()._run_sync(run, catalog)
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual("failed", run.events[-1]["type"])
        self.assertEqual("model_connection_failed", run.events[-1]["code"])

    def _tested(self, *, provider="custom", tools=None, window=None):
        """The whole test against a service that answers ``tools`` when it is offered one."""
        asked = []

        class Service(BaseHTTPRequestHandler):
            def reply(self, status, value):
                data = json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/api/ps" and window:
                    self.reply(200, {"models": [{"name": "small:latest", "model": "small:latest", "context_length": window}]})
                else:
                    self.reply(404, {"error": "not found"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                asked.append(bool(body.get("tools")))
                message = {"role": "assistant", "content": "OK"}
                if body.get("tools") and tools:
                    status, message = tools
                    if status != 200:
                        return self.reply(status, {"error": {"message": message}})
                self.reply(200, {"id": "a", "object": "chat.completion", "created": 1, "model": "small", "choices": [
                    {"index": 0, "message": message, "finish_reason": "stop"}]})

            def log_message(self, *_args):
                pass

        service = ThreadingHTTPServer(("127.0.0.1", 0), Service)
        self.addCleanup(service.server_close)
        self.addCleanup(service.shutdown)
        threading.Thread(target=service.serve_forever, daemon=True).start()
        catalog = {
            "connections": [{"id": "c", "name": "x", "provider": provider, "binding": provider, "api_key": "k",
                             "base_url": f"http://127.0.0.1:{service.server_port}/v1", "source_service": "llm"}],
            "services": {"llm": {"active_profile_id": "p", "active_model_id": "m", "profiles": [
                {"id": "p", "name": "x", "binding": provider, "provider_ref": {"connection_id": "c"},
                 "models": [{"id": "m", "name": "small", "model": "small"}]}]}},
        }
        run = TestRun(id="r", service="llm")
        with (
            patch.dict("os.environ", {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}),
            patch("deeptutor.services.config.loader.get_agent_params", return_value={}),
        ):
            ConfigTestRunner()._run_sync(run, catalog)
        return run.events[-1], asked

    def test_a_model_that_cannot_take_a_question_does_not_pass(self):
        """It answered "OK", the test passed, and then every question failed."""
        end, asked = self._tested(tools=(400, "registry.ollama.ai/library/small does not support tools"))
        self.assertEqual(("failed", "model_tools_unsupported"), (end["type"], end.get("code")), end)
        self.assertEqual([False, True], asked)
        end, asked = self._tested(provider="ollama", window=4096)
        self.assertEqual(("failed", "model_window_too_small"), (end["type"], end.get("code")), end)
        self.assertEqual([False], asked)

    def test_a_model_that_can_take_a_question_passes(self):
        call = {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c", "type": "function", "function": {"name": "read_page", "arguments": "{}"}}]}
        for case in ({}, {"tools": (200, call)}, {"provider": "ollama", "window": 32768},
                     # The service has just answered; only its limit per minute is used up.
                     {"tools": (429, "Rate limit reached")}):
            with self.subTest(**case):
                end, _ = self._tested(**case)
                self.assertEqual("completed", end["type"], end)

    def test_a_provider_that_never_answers_ends_the_test(self):
        """With the retries of background work this took many minutes."""
        limits = {}

        async def silent(_config, **kwargs):
            limits.update(kwargs)
            await asyncio.Event().wait()

        started = time.monotonic()
        with patch.object(test_runner, "_TEST_DEADLINE_SECONDS", 0.05):
            with self.assertRaises(TimeoutError) as raised:
                asyncio.run(test_runner._answer_soon(silent, object(), prompt="Reply with OK."))
        self.assertLess(time.monotonic() - started, 5)
        self.assertLessEqual(limits["max_retries"], 1)
        self.assertEqual("model_connection_failed", connection_failure_code(raised.exception))


if __name__ == "__main__":
    unittest.main()
