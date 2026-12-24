"""Grounded two-voice audio overview generation pipeline."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
import io
from pathlib import Path
import logging
import shutil
import subprocess
import tempfile
from typing import Any
import wave

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from deeptutor.agents._shared.turn_knowledge import library_name
from deeptutor.capabilities.audio_overview.request_config import AudioOverviewRequestConfig
from deeptutor.services.llm.reasoning_params import RETRY_REASONING_EFFORT
from deeptutor.utils.json_parser import parse_json_response
from deeptutor.utils.passages import shares

logger = logging.getLogger(__name__)


class AudioOverviewError(ValueError):
    """The overview cannot go on; ``reason`` names the learner's sentence for it
    (``status`` in capabilities/prompts/*/audio_overview.yaml)."""

    def __init__(self, message: str, reason: str = "script_unusable") -> None:
        super().__init__(message)
        self.reason = reason


class ScriptSegment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    speaker: str
    text: str = Field(min_length=1, max_length=4_000)
    source_ids: list[str] = Field(default_factory=list)


class AudioOverviewScript(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=1, max_length=200)
    segments: list[ScriptSegment] = Field(min_length=1, max_length=80)


@dataclass(frozen=True, slots=True)
class SourceCitation:
    source_id: str
    title: str
    locator: str
    snippet: str
    kb_name: str = ""

    def reference_dict(self) -> dict[str, str]:
        return {
            "source_id": self.source_id,
            "kb_name": self.kb_name,
            "title": self.title,
            "locator": self.locator,
        }


@dataclass(frozen=True, slots=True)
class RetrievedContext:
    answer: str
    citations: list[SourceCitation]
    #: Chosen libraries whose search failed, although others answered.
    failed: tuple[str, ...] = ()

    @property
    def citation_ids(self) -> set[str]:
        return {citation.source_id for citation in self.citations}


@dataclass(frozen=True, slots=True)
class AudioOverviewArtifacts:
    title: str
    script: AudioOverviewScript
    transcript: str
    audio_path: Path | None
    transcript_path: Path
    citations: list[dict[str, str]]
    workspace_items: list[dict[str, Any]]


RagSearchFunc = Callable[..., Awaitable[dict[str, Any]]]
CompleteFunc = Callable[..., Awaitable[str]]
SpeechFunc = Callable[..., Awaitable[tuple[bytes, str]]]

_MAX_QUERY_CHARS = 1_000
_MAX_SNIPPET_CHARS = 2_000
_MAX_CONTEXT_CHARS = 16_000
_SOURCE_FIELDS = ("sources", "citations", "search_results", "documents")
_TITLE_FIELDS = ("title", "source", "filename", "file_name", "document", "document_name", "path")
_LOCATOR_FIELDS = ("locator", "page", "page_number", "section", "url", "source_url")
_SNIPPET_FIELDS = ("snippet", "content", "text", "preview", "excerpt")


def _wave_parameters(audio: bytes) -> tuple[int, int, int] | None:
    try:
        with wave.open(io.BytesIO(audio), "rb") as source:
            return source.getnchannels(), source.getsampwidth(), source.getframerate()
    except (EOFError, wave.Error):
        return None


def _as_wave(audio: bytes, content_type: str) -> tuple[bytes, str]:
    """Raw samples in a container, so that nothing else is needed to join them."""
    from deeptutor.services.voice.audio import _parse_pcm_content_type, _pcm16_to_wav

    pcm = _parse_pcm_content_type(content_type)
    if pcm is None:
        return audio, content_type
    sample_rate, channels = pcm
    return _pcm16_to_wav(audio, sample_rate=sample_rate, channels=channels), "audio/wav"


def _joinable_format(formats: list[str]) -> str | None:
    """A format the model offers and this computer can put together.

    ``None`` keeps the one from Settings. Asking every model for mp3 was refused
    by those that only speak wav.
    """
    if shutil.which("ffmpeg") and (not formats or "mp3" in formats):
        return "mp3"
    return "wav" if "wav" in formats else None


def _render_audio(parts: list[tuple[bytes, str]], output_dir: Path, stem: str) -> Path:
    """Join decoded audio frames, never whole encoded files or mismatched MIME types."""
    if not parts or any(not audio for audio, _ in parts):
        raise AudioOverviewError("The speech provider returned empty audio.")
    parts = [_as_wave(audio, content_type) for audio, content_type in parts]
    wave_params = [_wave_parameters(audio) for audio, _ in parts]
    if all(params is not None and params == wave_params[0] for params in wave_params):
        output = output_dir / f"{stem}.wav"
        channels, sample_width, sample_rate = wave_params[0]
        with wave.open(str(output), "wb") as target:
            target.setnchannels(channels)
            target.setsampwidth(sample_width)
            target.setframerate(sample_rate)
            for audio, _ in parts:
                with wave.open(io.BytesIO(audio), "rb") as source:
                    target.writeframes(source.readframes(source.getnframes()))
        return output

    output = output_dir / f"{stem}.mp3"
    with tempfile.TemporaryDirectory(prefix="audio-overview-") as directory:
        raw_path = Path(directory) / "joined.pcm"
        encoded_path = Path(directory) / "joined.mp3"
        try:
            with raw_path.open("wb") as raw:
                for audio, _ in parts:
                    decoded = subprocess.run(  # nosec B607 - fixed ffmpeg argv, no shell; missing binary is caught below
                        [
                            "ffmpeg",
                            "-hide_banner",
                            "-loglevel",
                            "error",
                            "-nostdin",
                            "-i",
                            "pipe:0",
                            "-f",
                            "s16le",
                            "-ar",
                            "24000",
                            "-ac",
                            "1",
                            "pipe:1",
                        ],
                        input=audio,
                        capture_output=True,
                        check=False,
                    )
                    if decoded.returncode != 0 or not decoded.stdout:
                        raise AudioOverviewError(
                            "The speech provider returned audio that could not be decoded."
                        )
                    raw.write(decoded.stdout)
            encoded = subprocess.run(  # nosec B607 - same fixed ffmpeg argv as the decode step
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-f",
                    "s16le",
                    "-ar",
                    "24000",
                    "-ac",
                    "1",
                    "-i",
                    str(raw_path),
                    "-codec:a",
                    "libmp3lame",
                    "-q:a",
                    "4",
                    "-y",
                    str(encoded_path),
                ],
                capture_output=True,
                check=False,
            )
        except FileNotFoundError as exc:
            raise AudioOverviewError("ffmpeg is required to join this speech format.") from exc
        if (
            encoded.returncode != 0
            or not encoded_path.is_file()
            or encoded_path.stat().st_size == 0
        ):
            raise AudioOverviewError("Could not encode the audio overview.")
        # Unlike this process, ffmpeg cannot write to a path of 260 characters on an
        # ordinary Windows computer, and the output folder can be that long.
        shutil.move(encoded_path, output)
    return output


_HOST_NAMES = ("host", "主持", "speaker 1", "speaker a", "interviewer")
_EXPERT_NAMES = ("expert", "专家", "嘉宾", "guest", "speaker 2", "speaker b")


def _role(value: Any, previous: str) -> str:
    """Who speaks; a name that says neither takes the turn after *previous*."""
    name = str(value or "").strip().casefold()
    if name.startswith(_HOST_NAMES) or name in {"a", "1", "甲"}:
        return "host"
    if name.startswith(_EXPERT_NAMES) or name in {"b", "2", "乙"}:
        return "expert"
    return "expert" if previous == "host" else "host"


def parse_script(raw_response: str, citation_ids: set[str], title: str = "") -> AudioOverviewScript:
    """Read the script; the words stay as written, and no citation is invented.

    Two parts of one speaker in a row are one part. An ID that is not one of
    the retrieved sources is left out: the sentence then stands uncited, which
    is what the learner should see.
    """
    payload = parse_json_response(raw_response, fallback=None)
    if isinstance(payload, list):
        payload = {"segments": payload}
    rows = payload.get("segments") or payload.get("script") if isinstance(payload, dict) else None
    segments: list[dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or row.get("content") or "").strip()[:4_000]
        if not text:
            continue
        previous = segments[-1]["speaker"] if segments else ""
        speaker = _role(row.get("speaker") or row.get("role"), previous)
        named = row.get("source_ids") or []
        named = [str(item).strip(" []") for item in (named if isinstance(named, list) else [named])]
        cited = [item for item in dict.fromkeys(named) if item in citation_ids]
        if speaker == previous and len(segments[-1]["text"]) + len(text) < 4_000:
            segments[-1]["text"] += "\n" + text
            segments[-1]["source_ids"] = list(dict.fromkeys([*segments[-1]["source_ids"], *cited]))
        else:
            segments.append({"speaker": speaker, "text": text, "source_ids": cited})
    if not segments:
        raise AudioOverviewError("The audio overview model did not return a script.")
    said = payload.get("title") if isinstance(payload, dict) else ""
    try:
        return AudioOverviewScript(
            title=(str(said or "").strip() or title.strip() or "Audio overview")[:200],
            segments=[ScriptSegment(**segment) for segment in segments[:80]],
        )
    except ValidationError as exc:
        raise AudioOverviewError(f"Invalid audio overview script: {exc}") from exc


def _first_text(row: Mapping[str, Any], fields: tuple[str, ...]) -> str:
    for field in fields:
        value = row.get(field)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _citation_title(row: Mapping[str, Any], fallback: str) -> str:
    title = _first_text(row, _TITLE_FIELDS)
    if title and ("/" in title or "\\" in title) and not title.startswith("http"):
        title = Path(title).name
    return title[:200] or fallback


def _source_rows(result: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    for field in _SOURCE_FIELDS:
        value = result.get(field)
        if not isinstance(value, list):
            continue
        rows = [row for row in value if isinstance(row, Mapping)]
        if rows:
            return rows
    return []


def normalize_rag_result(result: Mapping[str, Any]) -> RetrievedContext:
    if result.get("error_type") or result.get("needs_reindex"):
        reason = str(
            result.get("answer") or result.get("content") or "the knowledge base is not searchable"
        )
        raise AudioOverviewError(f"RAG retrieval failed: {reason[:500]}", "kb_unreadable")

    citations: list[SourceCitation] = []
    for index, row in enumerate(_source_rows(result), start=1):
        source_id = f"S{index}"
        snippet = _first_text(row, _SNIPPET_FIELDS)[:_MAX_SNIPPET_CHARS]
        citations.append(
            SourceCitation(
                source_id=source_id,
                title=_citation_title(row, source_id),
                locator=_first_text(row, _LOCATOR_FIELDS)[:200],
                snippet=snippet,
            )
        )

    answer = str(result.get("answer") or result.get("content") or "").strip()
    if not answer and not citations:
        raise AudioOverviewError("The knowledge base returned no usable content.", "kb_empty")
    return RetrievedContext(answer=answer[:_MAX_CONTEXT_CHARS], citations=citations)


def join_contexts(found: Mapping[str, RetrievedContext], failed: Sequence[str] = ()) -> RetrievedContext:
    """What several libraries returned, as one context with one numbering."""
    room = shares([len(context.answer) for context in found.values()], _MAX_CONTEXT_CHARS)
    parts = [
        f"## {library_name(name)}\n{context.answer[:size]}" if len(found) > 1 else context.answer
        for (name, context), size in zip(found.items(), room)
        if context.answer
    ]
    citations = [
        replace(citation, kb_name=name)
        for name, context in found.items()
        for citation in context.citations
    ]
    return RetrievedContext(
        answer="\n\n".join(parts),
        citations=[
            replace(citation, source_id=f"S{index}")
            for index, citation in enumerate(citations, start=1)
        ],
        failed=tuple(failed),
    )


def _transcript(script: AudioOverviewScript, citations: list[SourceCitation], language: str) -> str:
    labels = (
        {"host": "Host", "expert": "Expert"}
        if not language.startswith("zh")
        else {
            "host": "主持人",
            "expert": "专家",
        }
    )
    chinese = language.startswith("zh")
    lines = [f"# {script.title}", ""]
    if citations:
        lines.extend(["## 资料来源" if chinese else "## Sources", ""])
        several = len({citation.kb_name for citation in citations}) > 1
        for citation in citations:
            line = f"- [{citation.source_id}] {citation.title}"
            if citation.locator:
                line += f" — {citation.locator}"
            if several:
                name = library_name(citation.kb_name)
                line += f"（{name}）" if chinese else f" ({name})"
            lines.append(line)
        lines.append("")
    lines.append("## 文字稿" if chinese else "## Transcript")
    lines.append("")
    for segment in script.segments:
        marker = " ".join(f"[{source_id}]" for source_id in segment.source_ids)
        suffix = f" {marker}" if marker else ""
        lines.append(f"### {labels[segment.speaker]}")
        lines.append("")
        lines.append(f"{segment.text}{suffix}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


class AudioOverviewPipeline:
    """Generate and publish one bounded, KB-grounded overview artifact set."""

    def __init__(
        self,
        *,
        language: str = "en",
        system_prompt: str,
        instruction_prompt: str,
        rag_search_func: RagSearchFunc | None = None,
        complete_func: CompleteFunc | None = None,
        speech_func: SpeechFunc | None = None,
        workspace_output_dir: str | Path | None = None,
        workspace_logical_dir: str = "",
        workspace_id: str = "",
    ) -> None:
        self.language = language
        self.system_prompt = system_prompt
        self.instruction_prompt = instruction_prompt
        self._rag_search_func = rag_search_func
        self._complete_func = complete_func
        self._speech_func = speech_func
        self.workspace_output_dir = (
            Path(workspace_output_dir).resolve() if workspace_output_dir else None
        )
        self.workspace_logical_dir = workspace_logical_dir.strip("/")
        self.workspace_id = workspace_id

    async def retrieve(
        self,
        *,
        topic: str,
        knowledge_bases: Sequence[str],
        request_config: AudioOverviewRequestConfig,
    ) -> RetrievedContext:
        """Ask every library. One without an answer does not stop the others."""
        query = topic.strip()[:_MAX_QUERY_CHARS]
        rag_search = self._rag_search_func
        if rag_search is None:
            from deeptutor.tools.rag_tool import rag_search as rag_search_impl

            rag_search = rag_search_impl
        # The number is for the whole overview, not for each library.
        chunks = request_config.max_context_chunks
        top_k = max(min(3, chunks), -(-chunks // max(1, len(knowledge_bases))))

        async def ask(name: str) -> RetrievedContext:
            return normalize_rag_result(await rag_search(query, name, top_k=top_k))

        answers = await asyncio.gather(*map(ask, knowledge_bases), return_exceptions=True)
        found: dict[str, RetrievedContext] = {}
        failed: dict[str, BaseException] = {}
        for name, answer in zip(knowledge_bases, answers):
            if isinstance(answer, RetrievedContext):
                found[name] = answer
            elif getattr(answer, "reason", "") != "kb_empty":
                logger.warning("Audio overview could not search %s: %s", name, answer)
                failed[name] = answer
        if not found:
            raise next(iter(failed.values()), answers[0])
        return join_contexts(found, tuple(failed))

    async def generate_script(
        self,
        *,
        topic: str,
        context: RetrievedContext,
        request_config: AudioOverviewRequestConfig,
    ) -> AudioOverviewScript:
        complete = self._complete_func
        if complete is None:
            from deeptutor.services.llm import factory as llm_factory
            from deeptutor.services.llm.config import get_llm_config

            llm_config = get_llm_config()

            async def complete(prompt: str, system_prompt: str, effort: str | None = None) -> str:
                config = llm_config
                if effort:
                    config = llm_config.model_copy(update={"reasoning_effort": effort})
                return await llm_factory.complete_with_config(
                    config,
                    prompt,
                    system_prompt=system_prompt,
                )

        citation_block = (
            "\n".join(
                f"- [{citation.source_id}] {citation.title}"
                + (f" ({citation.locator})" if citation.locator else "")
                + f"\n  {citation.snippet}"
                for citation in context.citations
            )
            or "- No source metadata was returned; rely only on the retrieved answer."
        )
        language_label = "Simplified Chinese" if self.language.startswith("zh") else "English"
        prompt = (
            f"{self.instruction_prompt}\n\n"
            f"Language: {language_label}\n"
            f"Topic: {topic}\n"
            f"Target duration: about {request_config.target_minutes} minutes\n"
            "Valid citation IDs:\n"
            f"{citation_block}\n\n"
            f"Retrieved context:\n{context.answer or '(no synthesized answer)'}"
        )
        try:
            raw = await complete(prompt, self.system_prompt)
            return parse_script(raw, context.citation_ids, topic)
        except AudioOverviewError:
            # Mostly a model that thought until nothing was left for the answer.
            raw = await complete(prompt, self.system_prompt, RETRY_REASONING_EFFORT)
            return parse_script(raw, context.citation_ids, topic)

    async def publish(
        self,
        *,
        script: AudioOverviewScript,
        context: RetrievedContext,
        request_config: AudioOverviewRequestConfig,
    ) -> AudioOverviewArtifacts:
        if self.workspace_output_dir is None:
            raise AudioOverviewError("No writable runtime workspace is available.", "missing_workspace")

        # The folder already names the conversation and the turn. With the turn once more
        # in its name the file had too long a path for the players of a Windows computer.
        stem = "audio-overview"
        transcript_path = self.workspace_output_dir / f"{stem}.md"
        transcript = _transcript(script, context.citations, self.language)
        try:
            self.workspace_output_dir.mkdir(parents=True, exist_ok=True)
            transcript_path.write_text(transcript, encoding="utf-8")
        except OSError as exc:
            raise AudioOverviewError(
                f"Could not write audio overview artifacts: {exc}", "missing_workspace"
            ) from exc
        audio_path: Path | None = None
        try:
            audio_parts = await self._speak(script, request_config)
            audio_path = await asyncio.to_thread(
                _render_audio, audio_parts, self.workspace_output_dir, stem
            )
        except Exception:  # noqa: BLE001 - the script is worth having without its sound
            logger.warning("Audio overview has no sound; its script is kept", exc_info=True)

        workspace_items = self._publish_workspace_items(
            audio_path,
            transcript_path,
            title=script.title,
        )
        return AudioOverviewArtifacts(
            title=script.title,
            script=script,
            transcript=transcript,
            audio_path=audio_path,
            transcript_path=transcript_path,
            citations=[citation.reference_dict() for citation in context.citations],
            workspace_items=workspace_items,
        )

    async def _speak(
        self, script: AudioOverviewScript, request_config: AudioOverviewRequestConfig
    ) -> list[tuple[bytes, str]]:
        """The voice of every part, in order.

        No voice service lists its voices for us, so without a second one in the
        request the same voice speaks both parts. It used to be an error, found
        after the whole script was written.
        """
        from deeptutor.services.voice import patiently

        speech = self._speech_func
        host_voice, expert_voice = request_config.host_voice, request_config.expert_voice
        response_format: str | None = "mp3"
        if speech is None:
            from deeptutor.services.config.provider_runtime import resolve_tts_runtime_config
            from deeptutor.services.voice import synthesize_speech as speech
            from deeptutor.services.voice.options import voice_model_options

            tts = resolve_tts_runtime_config()
            options = voice_model_options(tts.provider_name, "tts", tts.model)
            host_voice = host_voice or tts.voice or None
            others = [str(item["id"]) for item in options.get("voices", []) if item.get("id")]
            expert_voice = expert_voice or next(
                (voice for voice in others if voice != host_voice), host_voice
            )
            response_format = _joinable_format(list(options.get("formats") or []))
        else:
            host_voice, expert_voice = host_voice or "host", expert_voice or "expert"
        return [
            await patiently(
                partial(
                    speech,
                    segment.text,
                    voice=host_voice if segment.speaker == "host" else expert_voice,
                    response_format=response_format,
                )
            )
            for segment in script.segments
        ]

    def _publish_workspace_items(
        self,
        audio_path: Path | None,
        transcript_path: Path,
        *,
        title: str,
    ) -> list[dict[str, Any]]:
        if not self.workspace_id or not self.workspace_logical_dir:
            return []
        from deeptutor.services.workspace import get_content_workspace_service

        service = get_content_workspace_service()
        binding = service.binding_by_id(self.workspace_id)
        logical = self.workspace_logical_dir
        chinese = self.language.startswith("zh")
        captions = ("音频概览", "音频概览文字稿") if chinese else (
            "Audio overview", "Audio overview transcript",
        )
        rows = [
            {"path": f"{logical}/{path.name}", "title": title, "caption": caption}
            for path, caption in zip((audio_path, transcript_path), captions)
            if path is not None
        ]
        items = service.publish(binding, rows)
        return [item.to_dict() for item in items]


__all__ = [
    "AudioOverviewArtifacts",
    "AudioOverviewError",
    "AudioOverviewPipeline",
    "AudioOverviewScript",
    "RetrievedContext",
    "SourceCitation",
    "join_contexts",
    "normalize_rag_result",
    "parse_script",
]
