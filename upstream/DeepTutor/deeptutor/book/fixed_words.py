"""The words that the app itself writes into a book, in the language of the book (ADR 0109).

The guide page, the names of the highlighted boxes and the scaffolding of an export are
made without a model, so their wording cannot come from one. They were written in Chinese
and English only, and a Japanese book began with an English page.

Every language is one file of ``words/`` with the same keys. A new language is a new file.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from deeptutor.services.prompt.language import normalize_language

_FILES = {path.stem: path for path in (Path(__file__).parent / "words").glob("*.yaml")}


@lru_cache(maxsize=None)
def _read(name: str) -> dict[str, Any]:
    return yaml.safe_load(_FILES[name].read_text(encoding="utf-8"))


def fixed_words(language: str | None) -> dict[str, Any]:
    """The words for *language*; those of ``pt`` for ``pt-br``, and English for an unknown one."""
    code = normalize_language(language)
    return _read(next((name for name in (code, code.split("-")[0]) if name in _FILES), "en"))


__all__ = ["fixed_words"]
