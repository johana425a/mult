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
from deeptutor.services.config.model_catalog import get_model_catalog_service
from deeptutor.services.config.pasted_values import clean_address, clean_key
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
            (refused(404, "Invalid URL (POST /chat/completions)"), "model_address_wrong"),
            (refused(405, "<html>405 Not Allowed</html>"), "model_address_wrong"),
            (refused(403, "Country, region, or territory not supported"), "model_access_blocked"),
            (refused(405, "<html>您的访问被阻断</html>"), "model_access_blocked"),
            (LLMAPIError("[custom] Error: HTTP 403: Your request was blocked."), "model_access_blocked"),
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

    def _tested(self, *, provider="custom", tools=None, window=None, address="/v1", key="k", instead=None):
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
                if self.path != "/v1/chat/completions":  # the start page of the website
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    return self.wfile.write(b"<!doctype html><html><div id='root'></div></html>")
                if self.headers["Authorization"] != "Bearer k":
                    return self.reply(401, {"error": {"message": "Invalid token"}})
                asked.append(bool(body.get("tools")))
                if instead:
                    return self.reply(200, instead)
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
            "connections": [{"id": "c", "name": "x", "provider": provider, "binding": provider, "api_key": key,
                             "base_url": f"http://127.0.0.1:{service.server_port}{address}", "source_service": "llm"}],
            "services": {"llm": {"active_profile_id": "p", "active_model_id": "m", "profiles": [
                {"id": "p", "name": "x", "binding": provider, "provider_ref": {"connection_id": "c"},
                 "models": [{"id": "m", "name": "small", "model": "small"}]}]}},
        }
        run = TestRun(id="r", service="llm")
        with (
            patch.dict("os.environ", {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}),
            patch("deeptutor.services.config.loader.get_agent_params", return_value={}),
        ):
            # As the settings page does it: what was pasted is cleaned there.
            catalog = get_model_catalog_service().resolve_connections(catalog)
            ConfigTestRunner()._run_sync(run, catalog)
        return run.events[-1], asked

    def test_a_model_that_cannot_take_a_question_does_not_pass(self):
        """It answered "OK", the test passed, and then every question failed."""
        end, asked = self._tested(tools=(400, "registry.ollama.ai/library/small does not support tools"))
        self.assertEqual(("failed", "model_tools_unsupported"), (end["type"], end.get("code")), end)
        self.assertEqual([False, True], asked)
        # Ollama is often set up as "OpenAI compatible", and may have another port.
        for provider in ("ollama", "custom"):
            with self.subTest(provider=provider):
                end, asked = self._tested(provider=provider, window=4096)
                self.assertEqual(("failed", "model_window_too_small"), (end["type"], end.get("code")), end)
                self.assertEqual([False], asked)

    def test_the_website_of_the_service_does_not_pass(self):
        """Without /v1 a relay answers with its start page. The test passed, and every question failed."""
        end, _ = self._tested(address="")
        self.assertEqual(("failed", "model_address_wrong"), (end["type"], end.get("code")), end)

    def test_a_refusal_with_the_status_200_is_named(self):
        """MiniMax and GLM do that. The test said only that the answer was empty."""
        for instead, code in (
            ({"base_resp": {"status_code": 1008, "status_msg": "insufficient balance"}}, "model_rate_or_quota_limit"),
            ({"base_resp": {"status_code": 2049, "status_msg": "invalid api key"}}, "account_sign_in_required"),
            ({"code": 500, "msg": "404 NOT_FOUND", "success": False}, "model_address_wrong"),
        ):
            with self.subTest(code=code):
                end, _ = self._tested(instead=instead)
                self.assertEqual(("failed", code), (end["type"], end.get("code")), end)

    def test_the_list_of_models_says_why_it_was_refused(self):
        """The key was blamed although nobody had looked at it."""
        from deeptutor.services.settings.provider_probe import probe_provider

        refusals = [(403, "Your request was blocked.", "blocked"), (401, "Invalid token", "auth_error"),
                    (403, "The API key has no access", "auth_error"), (404, "not found", "unavailable")]

        class Service(BaseHTTPRequestHandler):
            def do_GET(self):
                status, text, _ = refusals[0]
                self.send_response(status)
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, *_args):
                pass

        service = ThreadingHTTPServer(("127.0.0.1", 0), Service)
        self.addCleanup(service.server_close)
        self.addCleanup(service.shutdown)
        threading.Thread(target=service.serve_forever, daemon=True).start()
        with patch.dict("os.environ", {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            while refusals:
                status, _, expected = refusals[0]
                got = asyncio.run(probe_provider("custom", f"http://127.0.0.1:{service.server_port}/v1", "k"))
                self.assertEqual((expected, status), (got["status"], got["http_status"]))
                refusals.pop(0)

    def test_an_address_and_a_key_work_as_they_were_pasted(self):
        for case in ({"address": "/v1/chat/completions"}, {"address": "/v1/\u200b "}, {"key": "Bearer k"}, {"key": "“k”"}):
            with self.subTest(**case):
                end, _ = self._tested(**case)
                self.assertEqual("completed", end["type"], end)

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


class PastedAddressTests(unittest.TestCase):
    def test_an_address_leads_to_the_service(self):
        for pasted, address in (
            ("api.example.com/v1", "https://api.example.com/v1"),
            ("localhost:11434/v1", "http://localhost:11434/v1"),
            ("192.168.1.5:1234/v1", "http://192.168.1.5:1234/v1"),
            ("“https://api.example.com/v1/chat/completions/”", "https://api.example.com/v1"),
            ("https://api.example.com/v1/messages", "https://api.example.com/v1"),
            ("https://api.example.com/v1/responses", "https://api.example.com/v1"),
            # The whole address belongs to Azure's way of asking.
            ("https://r.example.com/openai/deployments/d/chat/completions?api-version=1",) * 2,
            ("", ""), (None, ""),
        ):
            with self.subTest(pasted=pasted):
                self.assertEqual(address, clean_address(pasted) or "")
        # An embedding service is asked at exactly the address in the settings.
        self.assertEqual("https://api.example.com/v1/embeddings", clean_address("api.example.com/v1/embeddings"))

    def test_a_key_loses_what_was_copied_with_it(self):
        for pasted in ("sk-1", " sk-1\n", "\u200bsk-1", '"sk-1"', "“sk-1”", "Bearer sk-1", "bearer  sk-1"):
            with self.subTest(pasted=pasted):
                self.assertEqual("sk-1", clean_key(pasted))

if __name__ == "__main__":
    unittest.main()
