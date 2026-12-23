"""A capability whose parts are missing is not offered, and never ends in a fault (ADR 0034)."""
from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

from deeptutor.agents.math_animator.capability import MathAnimatorCapability
from deeptutor.api.routers.capabilities import list_registered_capabilities
from deeptutor.capabilities.audio_overview.capability import AudioOverviewCapability
from deeptutor.capabilities.audio_overview.pipeline import AudioOverviewError, parse_script
from deeptutor.capabilities.audio_overview import pipeline as overview
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.runtime.stream_bus import StreamBus
from tests.library_shelf import shelf

ROOT = Path(__file__).resolve().parents[1]
MANIM = "deeptutor.agents.math_animator.availability.manim_available"


def sound(seconds=0.1):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(24000)
        output.writeframes(b"\0\0" * int(24000 * seconds))
    return buffer.getvalue()


async def run(capability, context):
    bus = StreamBus()
    events = []

    async def read():
        async for event in bus.subscribe():
            events.append(event)

    reader = asyncio.create_task(read())
    await asyncio.sleep(0)
    await capability.run(context, bus)
    await bus.close()
    await reader
    return events


def answer(events):
    results = [event for event in events if event.type == StreamEventType.RESULT]
    return results[-1].metadata["response"]


class WhatIsOffered(unittest.TestCase):
    def offered(self, *, voice, manim):
        from deeptutor.runtime import capability_availability

        with patch(MANIM, return_value=manim), patch.dict(
            capability_availability._NEEDS, {"audio_overview": lambda: voice}
        ):
            rows = asyncio.run(list_registered_capabilities())["capabilities"]
        return {row["id"]: row for row in rows}

    def test_only_what_this_installation_can_do_is_available(self):
        rows = self.offered(voice=False, manim=False)
        self.assertEqual(
            {name for name, row in rows.items() if not row["available"]},
            {"math_animator", "audio_overview"},
        )
        rows = self.offered(voice=True, manim=True)
        self.assertTrue(all(row["available"] for row in rows.values()))

    def test_every_capability_describes_itself_in_chinese(self):
        for name, row in self.offered(voice=True, manim=True).items():
            with self.subTest(name):
                self.assertRegex(row["manifest"]["description_i18n"]["zh"], r"[\u4e00-\u9fff]")


class MissingParts(unittest.TestCase):
    def context(self, **extra):
        return UnifiedContext(user_message="讲讲细胞呼吸", language="zh", **extra)

    def test_an_animation_without_its_renderer_points_to_what_works(self):
        with patch("deeptutor.agents.math_animator.capability.manim_available", return_value=False):
            events = asyncio.run(run(MathAnimatorCapability(), self.context()))
        self.assertIn("可视化", answer(events))
        self.assertFalse([event for event in events if event.type == StreamEventType.ERROR])
        shown = [event.content for event in events if event.type == StreamEventType.CONTENT]
        self.assertEqual(shown, [answer(events)])

    def test_an_overview_says_what_to_set_up_first(self):
        speech = "deeptutor.capabilities.audio_overview.capability.speech_configured"
        cases = (([], True, "知识库"), (["生化"], False, "语音"), (["旧资料"], True, "「旧资料」已经不在了"))
        for bases, voice, said in cases:
            with self.subTest(said), patch(speech, return_value=voice), shelf(生化="llamaindex"):
                events = asyncio.run(run(AudioOverviewCapability(), self.context(knowledge_bases=bases)))
                self.assertIn(said, answer(events))
                self.assertFalse([event for event in events if event.type == StreamEventType.ERROR])

    def test_every_reason_has_a_sentence_in_both_languages(self):
        import re
        import yaml

        folder = ROOT / "upstream/DeepTutor/deeptutor/capabilities"
        source = "".join(
            (folder / "audio_overview" / name).read_text(encoding="utf-8")
            for name in ("capability.py", "pipeline.py")
        )
        reasons = set(re.findall(r'"((?:missing|kb|script|no)_[a-z]+)"', source)) - {"kb_name", "script_writing"}
        self.assertGreaterEqual(len(reasons), 7)
        for language in ("en", "zh"):
            status = yaml.safe_load(
                (folder / "prompts" / language / "audio_overview.yaml").read_text(encoding="utf-8")
            )["status"]
            self.assertLessEqual(reasons, set(status))


class AnOverview(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="overview-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def create(self, *scripts, formats=("wav",), speech=None, retrieved=None, bases=("生化",)):
        self.asked, self.spoken = [], []

        async def complete(_config, prompt, **_):
            self.asked.append(_config)
            reply = scripts[min(len(self.asked), len(scripts)) - 1]
            return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)

        async def speak(text, *, voice, response_format):
            self.spoken.append((text, voice, response_format))
            return speech() if speech else (sound(), "audio/wav")

        async def search(query, kb_name, **_):
            self.query = query
            if isinstance(retrieved, dict) and kb_name in retrieved:
                return retrieved[kb_name]
            return retrieved or {"answer": "三羧酸循环在线粒体", "sources": [{"title": "生化.pdf", "page": 3}]}

        config = SimpleNamespace(
            model_copy=lambda update: SimpleNamespace(**update), reasoning_effort=None
        )
        tts = SimpleNamespace(provider_name="any", model="voice", voice="小云")
        workspace = SimpleNamespace(
            output_dir=str(self.folder), logical_output_dir="", workspace_id=""
        )
        context = UnifiedContext(
            user_message="细胞呼吸", language="zh", knowledge_bases=list(bases),
            runtime=SimpleNamespace(workspace=workspace),
        )
        with (
            shelf(生化="llamaindex", 细胞="llamaindex"),
            patch("deeptutor.capabilities.audio_overview.capability.speech_configured", return_value=True),
            patch("deeptutor.tools.rag_tool.rag_search", search),
            patch("deeptutor.services.llm.config.get_llm_config", return_value=config),
            patch("deeptutor.services.llm.factory.complete_with_config", complete),
            patch("deeptutor.services.voice.synthesize_speech", speak),
            patch("deeptutor.services.config.provider_runtime.resolve_tts_runtime_config", return_value=tts),
            patch("deeptutor.services.voice.options.voice_model_options",
                  return_value={"voices": [], "formats": list(formats)}),
            patch.object(overview.shutil, "which", return_value=None),
        ):
            return asyncio.run(run(AudioOverviewCapability(), context))

    SCRIPT = {
        "title": "细胞呼吸",
        "segments": [
            {"speaker": "主持人", "text": "今天讲什么？"},
            {"speaker": "专家", "text": "三羧酸循环。", "source_ids": ["S1", "S9"]},
        ],
    }

    def test_one_voice_is_enough_and_the_model_speaks_a_format_it_has(self):
        events = self.create(self.SCRIPT)
        self.assertEqual({row[1:] for row in self.spoken}, {("小云", "wav")})
        self.assertEqual(self.query, "细胞呼吸")
        self.assertTrue(list(self.folder.glob("*.wav")))
        said = answer(events)
        shown = "".join(event.content for event in events if event.type == StreamEventType.CONTENT)
        self.assertEqual(shown, said, "only streamed text is saved with the conversation")
        for part in ("## 资料来源", "## 文字稿", "### 主持人", "三羧酸循环。 [S1]\n"):
            self.assertIn(part, said)
        self.assertNotIn("S9", said)

    def test_raw_samples_are_joined_without_another_program(self):
        self.create(self.SCRIPT, formats=("pcm",), speech=lambda: (b"\0\0" * 240, "audio/pcm; rate=24000"))
        with wave.open(str(next(self.folder.glob("*.wav"))), "rb") as audio:
            self.assertEqual(audio.getnframes(), 480)
        self.assertEqual(self.spoken[0][2], None, "the format from Settings stays")

    def test_a_silent_voice_service_still_leaves_the_script(self):
        def refuse():
            raise RuntimeError("401 from the voice service")

        events = self.create(self.SCRIPT, speech=refuse)
        self.assertIn("只有文字稿", answer(events))
        self.assertIn("三羧酸循环。", answer(events))
        self.assertNotIn("401", answer(events))
        self.assertTrue(list(self.folder.glob("*.md")))

    def test_an_empty_script_is_asked_for_once_more(self):
        self.assertIn("三羧酸循环。", answer(self.create("", self.SCRIPT)))
        self.assertEqual(len(self.asked), 2)
        self.assertIn("换一个模型", answer(self.create("我不会写讲稿")))

    def test_a_knowledge_base_that_cannot_be_searched_is_named_as_the_reason(self):
        events = self.create(self.SCRIPT, retrieved={"needs_reindex": True, "answer": "Index v1 is stale"})
        self.assertIn("不能检索", answer(events))
        self.assertNotIn("stale", answer(events))
        self.assertEqual(self.asked, [])

    def test_what_is_missing_stands_above_the_script(self):
        found = {"生化": {"answer": "三羧酸循环", "sources": [{"title": "生化.pdf"}]}, "细胞": {"needs_reindex": True, "answer": "stale"}}
        events = self.create(self.SCRIPT, retrieved=found, bases=["旧资料", "生化", "细胞"])
        said = answer(events)
        for part in ("「旧资料」已经不在了", "「细胞」这次没能打开", "三羧酸循环。 [S1]"):
            self.assertIn(part, said)
        self.assertLess(said.index("旧资料"), said.index("# 细胞呼吸"))
        sources = [event.metadata["sources"] for event in events if event.type == StreamEventType.SOURCES]
        self.assertEqual([row["kb_name"] for row in sources[0]], ["生化"])

    def test_two_parts_of_one_speaker_are_one_part(self):
        script = parse_script(
            json.dumps({"segments": [
                {"speaker": "Host", "text": "一"}, {"speaker": "host", "text": "二", "source_ids": "S1"},
                {"speaker": "小王", "text": "三"}, {"speaker": "expert", "text": " "},
            ]}), {"S1"}, "题目",
        )
        self.assertEqual(
            [(row.speaker, row.text, row.source_ids) for row in script.segments],
            [("host", "一\n二", ["S1"]), ("expert", "三", [])],
        )
        self.assertEqual(script.title, "题目")
        with self.assertRaises(AudioOverviewError):
            parse_script("{}", set())


class TheBundledFfmpeg(unittest.TestCase):
    def test_the_backend_finds_the_one_the_app_ships(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / "scripts"))
        import deeptutor_runtime as runtime

        self.assertEqual(runtime.FFMPEG, runtime.ROOT / "runtime" / "ffmpeg" / "bin")
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ), patch.object(
            sys, "path", list(sys.path)
        ), patch.object(runtime, "STORAGE") as storage, patch.object(runtime, "FFMPEG", Path(folder)):
            storage.child_environment.return_value = {}
            runtime.configure_environment()
            runtime.configure_environment()
            path = os.environ["PATH"].split(os.pathsep)
        self.assertEqual(path.count(folder), 1)
        self.assertNotEqual(path[0], folder, "an ffmpeg the person installed is found first")


if __name__ == "__main__":
    unittest.main()
