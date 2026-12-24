"""Rules for the model that several prompts share, worded in one place (ADR 0102).

``rules/{en,zh}.yaml`` holds the wording. A prompt pack names a rule where it
wants it, ``<<rule:calculation>>``, and gets it when the pack is loaded. So a
rule that is corrected for the chat is corrected for books and quizzes too.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re
from typing import Any

import yaml

_RULES = Path(__file__).with_name("rules")
_NAMED = re.compile(r"<<rule:([a-z_]+)>>")


@lru_cache(maxsize=2)
def _wording(language: str) -> dict[str, str]:
    return yaml.safe_load((_RULES / f"{language}.yaml").read_text(encoding="utf-8"))


def with_shared_rules(value: Any, language: str) -> Any:
    """*value*, a loaded prompt pack or a part of one, with its named rules written out."""
    if isinstance(value, str):
        wording = "zh" if language.lower().startswith(("zh", "cn")) else "en"
        return _NAMED.sub(lambda name: _wording(wording)[name[1]], value)
    if isinstance(value, dict):
        return {key: with_shared_rules(item, language) for key, item in value.items()}
    if isinstance(value, list):
        return [with_shared_rules(item, language) for item in value]
    return value


__all__ = ["with_shared_rules"]
