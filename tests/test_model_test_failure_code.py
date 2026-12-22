"""A failed connection test names its cause, so the page can say what to check."""

import asyncio
import time
import unittest
from unittest.mock import patch

import httpx
import openai

from deeptutor.services.config import test_runner
from deeptutor.services.config.test_runner import ConfigTestRunner, TestRun, _failure_code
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
                self.assertEqual(code, _failure_code(error))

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
        self.assertEqual("model_connection_failed", _failure_code(raised.exception))


if __name__ == "__main__":
    unittest.main()
