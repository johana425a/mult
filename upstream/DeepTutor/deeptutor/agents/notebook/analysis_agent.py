"""What the selected records contribute to one question."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import logging
from typing import Any

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.core.trace import build_trace_metadata, derive_trace_metadata, new_call_id
from deeptutor.services.llm import clean_thinking_tags, get_llm_config, get_token_limit_kwargs
from deeptutor.services.llm import stream as llm_stream
from deeptutor.services.llm.patience import while_it_writes
from deeptutor.services.notebook.record_text import records_text
from deeptutor.services.prompt.manager import get_prompt_manager

logger = logging.getLogger(__name__)

EventSink = Callable[[StreamEvent], Awaitable[None]]

#: Records up to this length are handed over as they are.
DIRECT_CHARS = 12_000
#: Of longer ones, what the model gets to condense.
CONDENSED_FROM_CHARS = 48_000
#: A model that thinks first needs room for that too.
_MAX_TOKENS = 4_000
#: Condensing is a help. The turn waits this long for a sign of life of the model.
_TIMEOUT_SECONDS = 90.0


class NotebookAnalysisAgent:
    """Turn selected notes or conversations into context for a capability.

    DeepSteam: this used to be three model calls for every turn, also for one
    short note. Any of them failing ended the turn, and an empty last reply left
    the notes out without a word. Now the notes themselves are the context. Only
    a selection too long for that is condensed, by one call, and when the call
    brings nothing the passages about the question are used instead.
    """

    def __init__(self, language: str = "en") -> None:
        self.language = "zh" if str(language or "en").lower().startswith("zh") else "en"

    async def analyze(
        self,
        *,
        user_question: str,
        records: list[dict[str, Any]],
        emit: EventSink | None = None,
    ) -> str:
        passages, complete = records_text(records, user_question, limit=DIRECT_CHARS)
        if complete or not passages:
            return passages
        source, _ = records_text(records, user_question, limit=CONDENSED_FROM_CHARS)
        try:
            async with while_it_writes(_TIMEOUT_SECONDS):
                condensed = await self._condense(user_question, source, emit)
        except Exception as exc:
            logger.warning("Condensing %d records failed, using passages: %s", len(records), exc)
            return passages
        return condensed or passages

    async def _condense(self, user_question: str, source: str, emit: EventSink | None) -> str:
        config = get_llm_config()
        binding = getattr(config, "binding", None) or "openai"
        prompts = get_prompt_manager().load_prompts("notebook", "analysis_agent", self.language)
        trace = build_trace_metadata(
            call_id=new_call_id("notebook-observing"),
            phase="observing",
            label="Notebook reasoning",
            call_kind="llm_observation",
            trace_id="notebook-observing",
            trace_role="observe",
            trace_group="stage",
        )

        async def tell(kind: StreamEventType, content: str = "", metadata: dict | None = None) -> None:
            if emit is not None:
                await emit(
                    StreamEvent(
                        type=kind,
                        source="notebook_analysis",
                        stage="notebook_observing",
                        content=content,
                        metadata=metadata or trace,
                    )
                )

        await tell(StreamEventType.STAGE_START)
        try:
            chunks: list[str] = []
            async for chunk in llm_stream(
                prompt=str(prompts.get("user_template", "")).format(
                    user_question=user_question.strip() or "(empty)", records=source
                ),
                system_prompt=str(prompts.get("system", "")).strip(),
                model=config.model,
                api_key=config.api_key,
                base_url=config.base_url,
                api_version=getattr(config, "api_version", None),
                binding=binding,
                temperature=0.2,
                reasoning_effort="none",
                **get_token_limit_kwargs(config.model, _MAX_TOKENS),
            ):
                if chunk:
                    chunks.append(chunk)
                    await tell(
                        StreamEventType.OBSERVATION,
                        chunk,
                        derive_trace_metadata(trace, trace_kind="observation"),
                    )
            return clean_thinking_tags("".join(chunks), binding, config.model).strip()
        finally:
            await tell(StreamEventType.STAGE_END)


__all__ = ["CONDENSED_FROM_CHARS", "DIRECT_CHARS", "NotebookAnalysisAgent"]
