"""Shared by the learning tests: no test depends on the model of the computer it runs on."""

import pytest

from deeptutor.services.llm import config as llm_config


@pytest.fixture(autouse=True)
def configured_model(monkeypatch):
    """Drafting a topic resolves the default model before the call that a test replaces."""
    model = llm_config.LLMConfig(model="test-model", api_key="", base_url="http://127.0.0.1:9")
    monkeypatch.setattr(llm_config, "get_scoped_llm_config", lambda: model)
