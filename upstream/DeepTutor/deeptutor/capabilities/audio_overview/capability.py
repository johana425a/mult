"""KB Audio Overview capability."""

from __future__ import annotations

import logging
from typing import Any, cast
import uuid

from deeptutor.agents._shared.capability_result import emit_plain_reply
from deeptutor.agents._shared.turn_knowledge import FAILED, TurnKnowledge, turn_knowledge
from deeptutor.capabilities.audio_overview.pipeline import (
    AudioOverviewError,
    AudioOverviewPipeline,
)
from deeptutor.capabilities.audio_overview.request_config import AudioOverviewRequestConfig
from deeptutor.core.capability_protocol import CapabilityManifest, StreamBusProtocol, TurnCapability
from deeptutor.core.context import UnifiedContext
from deeptutor.i18n import StatusI18n
from deeptutor.runtime.capability_availability import speech_configured
from deeptutor.runtime.request_contracts import get_capability_request_schema
from deeptutor.runtime.stream_bus import StreamBus

logger = logging.getLogger(__name__)


class AudioOverviewCapability(TurnCapability):
    manifest = CapabilityManifest(
        name="audio_overview",
        description="Create a grounded two-voice audio overview and transcript from a knowledge base.",
        stages=["retrieving", "script_writing", "voice_generation", "publishing"],
        tools_used=["rag"],
        cli_aliases=["audio-overview", "overview"],
        request_schema=get_capability_request_schema("audio_overview"),
        config_defaults={
            "topic": "",
            "target_minutes": 5,
            "host_voice": None,
            "expert_voice": None,
            "max_context_chunks": 6,
        },
    )

    async def run(self, context: UnifiedContext, protocol_stream: StreamBusProtocol) -> None:
        stream = cast(StreamBus, protocol_stream)
        i18n = StatusI18n(self.name, context.language, module="capabilities")
        libraries = await turn_knowledge(context.knowledge_bases)
        missing = "" if libraries.searched else "missing_kb"
        if not missing and not speech_configured():
            missing = "missing_voice"
        if not missing:
            try:
                await self._create(context, stream, i18n, libraries)
            except AudioOverviewError as exc:
                logger.warning("Audio overview stopped (%s): %s", exc.reason, exc)
                missing = exc.reason
        if missing:
            # Something for the learner to do, not a fault: no failed turn, and
            # nothing for the page to repeat by itself.
            reply = [libraries.notice(context.language), i18n.t(missing, missing)]
            await emit_plain_reply(stream, "\n\n".join(filter(None, reply)), source=self.name)

    async def _create(
        self,
        context: UnifiedContext,
        stream: StreamBus,
        i18n: StatusI18n,
        libraries: TurnKnowledge,
    ) -> None:
        request_config = AudioOverviewRequestConfig.model_validate(context.config_overrides or {})
        if request_config.topic and request_config.topic != context.user_message:
            topic = request_config.topic
        else:
            topic = context.user_message or i18n.t("default_topic", "Main ideas")

        workspace = context.runtime.workspace
        if workspace is None or not workspace.output_dir:
            raise AudioOverviewError("No writable runtime workspace.", "missing_workspace")

        from deeptutor.services.prompt import get_prompt_manager

        prompts = get_prompt_manager().load_prompts(
            "capabilities",
            self.name,
            language=context.language,
        )
        pipeline = AudioOverviewPipeline(
            language=context.language,
            system_prompt=str(prompts.get("system") or ""),
            instruction_prompt=str(prompts.get("instructions") or ""),
            workspace_output_dir=workspace.output_dir,
            workspace_logical_dir=workspace.logical_output_dir,
            workspace_id=workspace.workspace_id,
        )

        turn_id = str(context.metadata.get("turn_id", "") or context.session_id or uuid.uuid4().hex)
        async with stream.stage("retrieving", source=self.name):
            retrieved = await pipeline.retrieve(
                topic=topic,
                knowledge_bases=libraries.searched,
                request_config=request_config,
            )
            for name in retrieved.failed:
                libraries = libraries.without(name, FAILED)
            if retrieved.citations:
                await stream.sources(
                    [{"type": "rag", **citation.reference_dict()} for citation in retrieved.citations],
                    source=self.name,
                    stage="retrieving",
                )

        async with stream.stage("script_writing", source=self.name):
            script = await pipeline.generate_script(
                topic=topic,
                context=retrieved,
                request_config=request_config,
            )

        artifacts: Any
        async with stream.stage("voice_generation", source=self.name):
            artifacts = await pipeline.publish(
                turn_id=turn_id,
                script=script,
                context=retrieved,
                request_config=request_config,
            )

        async with stream.stage("publishing", source=self.name):
            if artifacts.workspace_items:
                await stream.sources(
                    [{"type": "workspace_item", **item} for item in artifacts.workspace_items],
                    source=self.name,
                    stage="publishing",
                )

        response = artifacts.transcript
        if artifacts.audio_path is None:
            response = i18n.t("no_audio", "The voice service returned no sound.") + "\n\n" + response
        if left_out := libraries.notice(context.language):
            response = f"{left_out}\n\n{response}"
        await emit_plain_reply(
            stream,
            response,
            source=self.name,
            stage="publishing",
            details={
                "title": artifacts.title,
                "knowledge_bases": list(libraries.searched),
                "selected_kbs": list(context.knowledge_bases),
                "citations": artifacts.citations,
                "segments": [segment.model_dump() for segment in artifacts.script.segments],
                "audio_path": artifacts.audio_path.name if artifacts.audio_path else "",
                "transcript_path": artifacts.transcript_path.name,
                "workspace_items": artifacts.workspace_items,
            },
        )


__all__ = ["AudioOverviewCapability"]
