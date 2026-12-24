"""Deep Research capability — agentic-engine-based deep research.

Thin shim that delegates to :class:`ResearchPipeline`. All orchestration
— rephrase (mini agentic loop with ``ask_user``), decompose, per-block
research loops with ``THINK`` / ``TOOL`` / ``APPEND`` / ``FINISH``,
queue scheduler, and iterative reporting — lives in the pipeline
module. The capability only handles:

* request-config validation,
* the outline-preview two-stage flow (first call returns sub-topics
  the user edits / confirms; second call drives Phase 3+4 with the
  confirmed outline).

Tool composition is delegated to the shared
:mod:`deeptutor.agents._shared.tool_composition` policy — same as chat,
so the user's composer toggles + the attached KB drive what the per-block
research loop actually has access to. There is no separate "sources"
knob.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from deeptutor.agents._shared.turn_sources import asked, told_by, turn_sources
from deeptutor.agents.research.pipeline import ResearchPipeline, SubTopicItem
from deeptutor.agents.research.request_config import (
    OutlineOrigin,
    build_research_runtime_config,
    validate_research_request_config,
)
from deeptutor.core.capability_protocol import CapabilityManifest, TurnCapability
from deeptutor.core.context import UnifiedContext
from deeptutor.i18n import StatusI18n
from deeptutor.learning.models import TopicSource
from deeptutor.runtime.request_contracts import get_capability_request_schema
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.config import load_config_with_main
from deeptutor.services.llm.config import get_llm_config

logger = logging.getLogger(__name__)

#: How much of the conversation the planning steps read: its end.
_CONVERSATION_CHARS = 6_000
#: A longer request does not travel with its outline.
_REQUEST_CHARS = 4_000


class DeepResearchCapability(TurnCapability):
    manifest = CapabilityManifest(
        name="deep_research",
        description="Agentic-loop deep research with iterative report generation.",
        stages=["rephrasing", "decomposing", "researching", "reporting"],
        tools_used=[
            "rag",
            "web_search",
            "paper_search",
            "preprint",
            "research_audit",
            "research_lit",
            "exec",
        ],
        cli_aliases=["research"],
        request_schema=get_capability_request_schema("deep_research"),
    )

    async def run(self, context: UnifiedContext, stream: StreamBus) -> None:
        request_config = validate_research_request_config(context.config_overrides)

        i18n = StatusI18n(self.name, context.language, module="research")

        enabled_tools = list(context.enabled_tools or [])
        runtime_config = build_research_runtime_config(
            base_config=load_config_with_main("main.yaml"),
            request_config=request_config,
        )

        # Outline-preview two-stage flow: first call lacks a confirmed
        # outline → pipeline returns ``outline_preview`` and exits; the
        # frontend surfaces the outline editor and (after the user
        # confirms) sends a second call with ``confirmed_outline`` set.
        confirmed_outline_items: list[SubTopicItem] | None = None
        if request_config.confirmed_outline is not None:
            confirmed_outline_items = [
                SubTopicItem(title=item.title, overview=item.overview or "")
                for item in request_config.confirmed_outline
            ]

        planned = confirmed_outline_items is not None
        origin = request_config.outline_origin or OutlineOrigin()
        if confirmed_outline_items is not None:
            # DeepSteam: a report has no message of the learner above it. This
            # row says which outline it was written from, and how the learner
            # had changed that outline. It stays when the trace is shortened.
            await stream.progress(
                "",
                source=self.name,
                stage="researching",
                metadata={
                    "confirmed_outline": {
                        "turn_id": origin.turn_id,
                        "sub_topics": [
                            {"title": item.title, "overview": item.overview}
                            for item in confirmed_outline_items
                        ],
                    }
                },
            )
        sources = await turn_sources(
            context,
            request=(origin.request or _request_of_the_outline(context)) if planned else "",
            llm_config=get_llm_config(),
            tell=told_by(
                stream, source=self.name, stage="researching" if planned else "rephrasing"
            ),
            goes_on=planned,
            opened=await asyncio.to_thread(_open_document, context),
        )
        pictures = any(attachment.type == "image" for attachment in context.attachments)
        if sources.nothing_to_go_by and not (planned or context.knowledge_bases or pictures):
            # DeepSteam: "a report on this handout", and nobody can read the
            # handout. The report would be about something else.
            declined = i18n.t(
                "sources_unread", "{notice} So no report was written.", notice=sources.notice()
            )
            await stream.error(declined, source=self.name)
            await stream.content(declined, source=self.name)
            return

        background, wishes = _said_before(context)
        pipeline = ResearchPipeline(
            language=context.language,
            runtime_config=runtime_config,
            knowledge_bases=context.knowledge_bases,
            enabled_tools=enabled_tools,
        )
        result = await pipeline.run(
            context=context,
            topic=asked(context) or i18n.t("from_sources", "Write a report on what I provided."),
            confirmed_outline=confirmed_outline_items,
            attachments=context.attachments,
            sources=sources,
            background=background,
            wishes=wishes,
            stream=stream,
        )

        # Outline-preview payloads carry the sub-topics + the original
        # request config so the second call has everything it needs to
        # confirm and resume. Fields live at top level so
        # ``event.metadata.outline_preview`` resolves on the FE.
        if result.get("outline_preview"):
            research_config: dict[str, Any] = {
                "mode": request_config.mode,
                "depth": request_config.depth,
                "outline_origin": _origin(context).model_dump(),
            }
            if request_config.manual_subtopics is not None:
                research_config["manual_subtopics"] = request_config.manual_subtopics
            if request_config.manual_max_iterations is not None:
                research_config["manual_max_iterations"] = request_config.manual_max_iterations
            await stream.result(
                {**result, "research_config": research_config},
                source=self.name,
            )


def _open_document(context: UnifiedContext) -> TopicSource | None:
    """The document that is open beside the conversation, in Immersive Reading."""
    from deeptutor.capabilities.reading.capability import resolve_material_id
    from deeptutor.learning.workspace_sources import reading_source

    material_id = resolve_material_id(context)
    if not material_id:
        return None
    try:
        return reading_source(material_id)
    except ValueError as error:
        logger.info("The open document %s is no source of the report: %s", material_id, error)
        return None


def _origin(context: UnifiedContext) -> OutlineOrigin:
    """What the confirmation of this turn's outline brings back."""
    request = asked(context)
    return OutlineOrigin(
        turn_id=str((context.metadata or {}).get("turn_id") or ""),
        request=request if len(request) <= _REQUEST_CHARS else "",
    )


def _request_of_the_outline(context: UnifiedContext) -> str:
    """The learner's own words for the report whose outline they have confirmed.

    The confirmation carries the topic as the model has put it. "Pages 12 to 14"
    were gone from it, and the report was written from page 1.
    """
    said = (context.metadata or {}).get("_learner_messages") or [""]
    return str(said[-1]).rpartition("[User Question]\n")[2].strip()


def _said_before(context: UnifiedContext) -> tuple[str, str]:
    """What a request may refer to, and what the learner asked of all answers.

    DeepSteam: a report used to know neither. "Write up what we just discussed"
    became a report about that sentence, and "no tables, please" held for every
    answer but this one.
    """
    from integration.learner_requirements import with_requirements

    metadata = context.metadata or {}
    wishes = with_requirements("", metadata.get("_learner_messages"))
    history = str(metadata.get("conversation_context_text") or "").removesuffix(wishes).strip()
    if len(history) > _CONVERSATION_CHARS:
        end = history[-_CONVERSATION_CHARS:]
        history = "…" + (end.partition("\n")[2] or end)
    page = str(metadata.get("workspace_context") or "").strip()
    return "\n\n".join(filter(None, [page, history])), wishes
