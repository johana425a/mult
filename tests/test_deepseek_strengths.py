"""A strength chosen for a DeepSeek model reaches DeepSeek (ADR 0057).

The app knew only on and off for these models. "Low" could be chosen and saved,
and every request went out without a strength, so DeepSeek thought at its own
default, "high". No model is called here.
"""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'upstream' / 'DeepTutor'), str(ROOT)]

from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.reasoning_params import build_openai_compatible_reasoning_kwargs
from deeptutor.services.model_selection.reasoning import accepted_effort, supported_reasoning_efforts
from deeptutor.services.model_selection.runtime import with_supported_reasoning_default
from deeptutor.services.provider_registry import find_by_name

DEEPSEEK = ('none', 'low', 'high', 'max')


def used(binding: str, model: str, stored: str | None) -> str | None:
    """The strength a turn runs with, for one that was saved with the model."""
    config = LLMConfig(model=model, api_key='', binding=binding, provider_name=binding, reasoning_effort=stored)
    return with_supported_reasoning_default(config, metadata={}).reasoning_effort


def sent(model: str, effort: str | None) -> dict:
    return build_openai_compatible_reasoning_kwargs(
        spec=find_by_name('deepseek'), binding='deepseek', model=model, reasoning_effort=effort)


class DeepSeekStrengthTests(unittest.TestCase):
    def test_every_strength_of_the_service_can_be_chosen(self):
        for model in ('deepseek-flash', 'deepseek-v4-pro', 'deepseek-v4.1-flash'):
            self.assertEqual(DEEPSEEK, tuple(supported_reasoning_efforts('deepseek', model)), model)
        # Names that only ever knew on and off stay as they were.
        self.assertEqual(['minimal', 'high'], supported_reasoning_efforts('deepseek', 'deepseek-reasoner'))
        # A signed-in account lists its own levels, and all of them are kept.
        self.assertEqual(['low', 'max'], supported_reasoning_efforts(
            'deepseek', 'deepseek-flash', metadata={'codex_supported_reasoning_levels': ['low', 'max']}))
        self.assertEqual([], supported_reasoning_efforts(
            'deepseek', 'deepseek-flash', metadata={'capabilities': {'reasoning': False}}))

    def test_the_chosen_strength_is_sent(self):
        for effort in ('low', 'high', 'max'):
            self.assertEqual(effort, used('deepseek', 'deepseek-flash', effort))
            self.assertEqual({'reasoning_effort': effort, 'extra_body': {'thinking': {'type': 'enabled'}}},
                             sent('deepseek-flash', effort))
        self.assertEqual('none', used('deepseek', 'deepseek-flash', 'none'))
        self.assertEqual({'extra_body': {'thinking': {'type': 'disabled'}}}, sent('deepseek-flash', 'none'))
        self.assertEqual('high', used('deepseek', 'deepseek-flash', None))

    def test_a_strength_the_model_lacks_becomes_the_nearest_one(self):
        # "Minimal" was how this app wrote "off" for DeepSeek.
        self.assertEqual('none', used('deepseek', 'deepseek-v4-pro', 'minimal'))
        self.assertEqual('high', used('deepseek', 'deepseek-flash', 'xhigh'))
        self.assertEqual('xhigh', used('openai', 'gpt-5.5', 'max'))
        self.assertEqual(['low', 'high', 'max'], supported_reasoning_efforts('zhipu', 'glm-5.3'))
        # A model that knows only on and off keeps thinking at "low".
        self.assertEqual('high', used('dashscope', 'qwen3-max', 'low'))
        self.assertEqual('minimal', used('dashscope', 'qwen3-max', 'none'))
        # Nothing is known, so nothing is claimed.
        self.assertIsNone(accepted_effort('low', []))
        self.assertIsNone(accepted_effort('adaptive', DEEPSEEK))


if __name__ == '__main__':
    unittest.main()
