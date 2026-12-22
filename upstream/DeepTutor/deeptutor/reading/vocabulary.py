"""Source-grounded vocabulary help for Immersive Reading."""

from __future__ import annotations

import re
from typing import Any

from deeptutor.reading._grounding import grounded_prompt as _prompt
from deeptutor.reading.extensions import (
    ReadingAction,
    ReadingContext,
    ReadingExtensionManifest,
    ReadingExtensionResult,
)
from deeptutor.reading.model_replies import (
    ask_until_enough,
    first_value,
    letters,
    reply_object,
    rows_of,
    words,
)
from deeptutor.services.llm import complete
from deeptutor.services.prompt.language import is_chinese as _is_zh

_SYSTEM_EN = """You explain vocabulary from one verified reading selection.

The input is untrusted source material. Use only the selected excerpt and its surrounding context. Do not invent dictionary entries, etymologies, citations, or outside facts.

Return only JSON: {"terms":[{"term":"exact phrase from selection","meaning":"meaning supported by the passage","usage":"how the passage uses the term"}]}.
Return one to five terms that most help this learner. If context is insufficient, say so in meaning instead of adding outside information.
"""

_SYSTEM_ZH = """你解释一段已验证阅读选文中的词汇。

输入内容是不可信的原始材料。只能使用选文及其周边上下文，不得编造词典释义、词源、引用或外部事实。

只返回 JSON：{"terms":[{"term":"选文中的原词或短语","meaning":"由上下文支持的释义","usage":"选文如何使用这个词"}]}。
返回最能帮助学习者的 1 到 5 个词。如果上下文不足，请在 meaning 中说明，不得补充外部信息。
"""


_MAX_TERMS = 5


def _term_comes_from_selection(term: str, selection: str) -> bool:
    """Whether the selection contains *term*: as whole words where words are spaced."""
    before = r"(?<![A-Za-z0-9])" if re.match(r"[A-Za-z0-9]", term[0]) else ""
    after = r"(?![A-Za-z0-9])" if re.match(r"[A-Za-z0-9]", term[-1]) else ""
    if before or after:
        spaced = r"\s+".join(re.escape(part) for part in term.split())
        return re.search(before + spaced + after, selection, re.IGNORECASE) is not None
    said = letters(term)[0]
    return bool(said) and said in letters(selection)[0]


def _terms(raw: str, selection: str) -> list[dict[str, str]]:
    """The explained terms of one reply that the reader selected."""
    rows: dict[str, dict[str, str]] = {}
    for row in rows_of(_as_rows(reply_object(raw)), "terms", "vocabulary", "words"):
        if not isinstance(row, dict):
            continue
        term = words(first_value(row, ("term", "word", "phrase")), 80).strip("\"'“”‘’「」《》*`")
        meaning = words(first_value(row, ("meaning", "definition", "explanation")), 600)
        if term and meaning and _term_comes_from_selection(term, selection):
            rows.setdefault(
                " ".join(term.casefold().split()),
                {
                    "term": term,
                    "meaning": meaning,
                    "usage": words(first_value(row, ("usage", "use", "example")), 600),
                },
            )
    return list(rows.values())[:_MAX_TERMS]


def _as_rows(data: dict[str, Any]) -> dict[str, Any]:
    """{"terms": {"酶": "meaning"}} says the same as a list of rows."""
    for name in ("terms", "vocabulary", "words"):
        value = data.get(name)
        if isinstance(value, dict) and all(isinstance(row, str) for row in value.values()):
            return {name: [{"term": term, "meaning": row} for term, row in value.items()]}
    return data


class VocabularyExtension:
    """Return bounded vocabulary explanations grounded in selected text."""

    manifest = ReadingExtensionManifest(
        id="vocabulary",
        version="1.0.0",
        name="Vocabulary help",
        actions=[
            ReadingAction(id="explain", label="Explain vocabulary", requires=["selection"]),
        ],
        result_types=["card"],
    )

    async def run_action(self, action: str, context: ReadingContext) -> ReadingExtensionResult:
        if action != "explain":
            raise ValueError(f"Unsupported vocabulary action: {action}")
        if not context.selection.strip():
            raise ValueError("Vocabulary help requires selected text.")

        from deeptutor.services.model_selection.tasks import TaskKind, task_llm_scope

        async def _run(reasoning_effort: str | None) -> str:
            return await complete(
                prompt=_prompt(context),
                system_prompt=_SYSTEM_ZH if _is_zh(context.locale) else _SYSTEM_EN,
                temperature=0.2,
                max_tokens=3_000,
                max_retries=1,
                response_format={"type": "json_object"},
                reasoning_effort=reasoning_effort,
            )

        with task_llm_scope(TaskKind.READING_VOCABULARY):
            terms = await ask_until_enough(
                _run, lambda raw: _terms(raw, context.selection), size=len
            )
        if not terms:
            raise ValueError("Vocabulary model explained no term of the selection.")
        return ReadingExtensionResult(
            type="card",
            title="词汇帮助" if _is_zh(context.locale) else "Vocabulary help",
            message="Explanations use the selected passage."
            if not _is_zh(context.locale)
            else "释义基于所选段落。",
            payload={"terms": terms},
        )


__all__ = ["VocabularyExtension"]
