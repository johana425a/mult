"""Reasoning choices accepted by the existing catalog-selection call path.

Managed catalog declarations take precedence over family defaults. Keep the
family defaults aligned with web/lib/reasoning-effort.ts; LightRAG consumes the
returned choices for both validation and its selectors.
"""

from __future__ import annotations

from collections.abc import Sequence
import re
from typing import Any

from deeptutor.services.llm.anthropic_models import claude_efforts
from deeptutor.services.llm.effort_levels import nearest_effort
from deeptutor.services.llm.openai_models import openai_reasoning_efforts
from deeptutor.services.llm.reasoning_params import (
    THINKING_OFF_EFFORTS,
    build_openai_compatible_reasoning_kwargs,
)
from deeptutor.services.provider_registry import find_by_name

#: The models of DeepSeek's own service that take a strength besides on and off
#: (https://api-docs.deepseek.com/guides/thinking_mode, read on 2026-12-22).
_DEEPSEEK_GRADED = re.compile(r"deepseek-(?:flash|pro|v\d)")
#: GLM-5.3 always thinks (https://docs.bigmodel.cn/cn/guide/models/text/glm-5.3).
_GLM_GRADED = re.compile(r"(?:^|/)glm-5\.3$")


def accepted_effort(effort: str, choices: Sequence[str]) -> str | None:
    """The choice nearest to a stored strength, or None when the model has none.

    A wish for some thinking never turns it off: a model that only knows on
    and off thinks at "low" too.
    """
    thinking = [level for level in choices if level not in THINKING_OFF_EFFORTS]
    level = nearest_effort(
        thinking if thinking and effort not in THINKING_OFF_EFFORTS else choices, effort
    )
    return level if level in choices else None


def supported_reasoning_efforts(
    binding: str, model: str, *, metadata: dict[str, Any] | None = None
) -> list[str]:
    """Return supported reasoning choices, preferring managed catalog metadata."""
    metadata = metadata or {}
    declared = metadata.get("codex_supported_reasoning_levels")
    capabilities = metadata.get("capabilities") or {}
    provider = binding.lower().replace("-", "_")
    provider = {
        "azure": "azure_openai",
        "azureopenai": "azure_openai",
        "google": "gemini",
        "google_genai": "gemini",
        "claude": "anthropic",
        "openai_compatible": "custom",
        "anthropic_compatible": "custom_anthropic",
    }.get(provider, provider)
    spec = find_by_name(provider)
    name = model.lower()
    graded: list[str] = []
    if provider == "deepseek" and _DEEPSEEK_GRADED.search(name):
        graded = ["none", "low", "high", "max"]
    elif (
        provider in {"zhipu", "custom", "openai", "azure_openai", "openai_codex", "github_copilot"}
        and _GLM_GRADED.search(name)
    ):
        graded = ["low", "high", "max"]
    binary_choices = None
    if not graded and (spec is None or spec.backend in {"openai_compat", "azure_openai"}):
        # Use the actual wire mapper, including custom model-family inference.
        # Its binary controls express off as minimal and on as high; it cannot
        # preserve none or distinct low/medium choices on these paths.
        mapped = build_openai_compatible_reasoning_kwargs(
            spec=spec, binding=provider, model=model, reasoning_effort="minimal"
        )
        if mapped.get("extra_body"):
            binary_choices = ["minimal", "high"]
    if isinstance(declared, list):
        ordered = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "adaptive")
        return [
            level
            for level in ordered
            if level in declared and (binary_choices is None or level in binary_choices)
        ]
    if capabilities.get("reasoning") is False:
        return []
    if graded:
        return graded
    if binary_choices is not None:
        return binary_choices
    levels: list[str] = []
    if provider == "gemini" or "gemini" in name:
        if "gemini-3" in name or "gemini-2.5-pro" in name:
            levels = ["minimal", "low", "medium", "high"]
        elif "gemini-2.5" in name:
            levels = ["none", "low", "medium", "high"]
        else:
            levels = ["low", "medium", "high"]
    elif provider in {"anthropic", "custom_anthropic"} or "claude" in name:
        levels = list(claude_efforts(name))
    elif provider == "custom":
        levels = ["none", "low", "medium", "high"]
    elif provider in {
        "deepseek",
        "volcengine",
        "volcengine_coding_plan",
        "byteplus",
        "byteplus_coding_plan",
        "dashscope",
        "minimax",
    }:
        if provider == "minimax" or any(
            part in name
            for part in (
                "deepseek-reasoner",
                "deepseek-v4-pro",
                "qwen3",
                "qwen-3",
                "qwq",
                "qwen-plus",
            )
        ):
            levels = ["minimal", "high"]
    elif provider in {"openai", "azure_openai", "openai_codex", "github_copilot"}:
        levels = list(openai_reasoning_efforts(name))
    if not levels and capabilities.get("reasoning") is True:
        levels = ["none", "low", "medium", "high"]
    return levels
