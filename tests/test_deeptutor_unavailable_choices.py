"""A choice whose package is not in this build is never offered as usable (ADR 0034)."""
from __future__ import annotations

import asyncio
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DEEPTUTOR = ROOT / "upstream" / "DeepTutor"
if str(DEEPTUTOR) not in sys.path:
    sys.path.insert(0, str(DEEPTUTOR))

SDKS = {
    "dingtalk": "dingtalk_stream",
    "feishu": "lark_oapi",
    "qq": "botpy",
    "wecom": "wecom_aibot_sdk",
    "zulip": "zulip",
}
ENGINES = ("docling", "markitdown", "pymupdf4llm", "liteparse")
FIND_SPEC = importlib.util.find_spec


class UnavailableChoiceTests(unittest.TestCase):
    def test_a_channel_without_its_package_is_reported_as_unavailable(self):
        from deeptutor.api.routers._partners_channel_schema import all_channel_schemas

        def find_spec(name, package=None):
            return None if name in SDKS.values() else FIND_SPEC(name, package)

        with mock.patch.object(importlib.util, "find_spec", find_spec):
            channels = all_channel_schemas()
        for channel, module in SDKS.items():
            with self.subTest(channel=channel):
                self.assertIs(channels[channel]["available"], False)
                self.assertIn(module, channels[channel]["unavailable_reason"])
        self.assertIs(channels["discord"]["available"], True)

    def test_an_engine_without_its_package_says_so(self):
        from deeptutor.services.rag.factory import list_pipelines
        from deeptutor.services.rag.pipelines.graphrag import config as graphrag
        from deeptutor.services.rag.pipelines.lightrag import config as lightrag

        with (
            mock.patch.object(graphrag, "is_graphrag_available", return_value=False),
            mock.patch.object(lightrag, "is_lightrag_available", return_value=False),
        ):
            engines = {engine["id"]: engine for engine in list_pipelines()}
        self.assertIs(engines["graphrag"]["installed"], False)
        self.assertIs(engines["lightrag"]["installed"], False)
        # An engine that only needs a key stays on offer.
        self.assertNotIn("installed", engines["pageindex"])

    def reader(self, engine, *, own_mineru=False, server=False):
        """Which engine reads a document when *engine* was chosen and has no package here."""
        from deeptutor.services.parsing import service
        from deeptutor.services.parsing.engines.docling import engine as docling
        from integration import mineru_local

        remote = docling.DoclingConfig(mode="remote", api_base_url="http://localhost:5001")
        local = docling.DoclingConfig(mode="local")
        with (
            mock.patch.object(service, "load_document_parsing_settings", return_value={"engine": engine}),
            mock.patch.object(mineru_local, "installed", return_value=own_mineru),
            mock.patch.object(docling, "resolve_docling_config", return_value=remote if server else local),
            mock.patch.object(importlib.util, "find_spec",
                              lambda name, package=None: None if name in ENGINES else FIND_SPEC(name, package)),
        ):
            return service.ParseService().active_engine()

    def test_the_built_in_reader_stands_in_for_an_engine_that_is_not_here(self):
        # Every upload failed until the learner found the setting. For MinerU no
        # installation helps: DeepSteam runs its own only, and the installer has none.
        for engine in ("mineru", *ENGINES):
            with self.subTest(engine=engine):
                self.assertEqual(self.reader(engine), "text_only")
        self.assertEqual(self.reader("mineru", own_mineru=True), "mineru")
        self.assertEqual(self.reader("docling", server=True), "docling", "a server needs no package here")
        self.assertEqual(self.reader("text_only"), "text_only")

    def test_mineru_is_offered_only_where_it_runs(self):
        from deeptutor.services.parsing.engines.factory import list_engines
        from integration import mineru_local

        for here in (False, True):
            with mock.patch.object(mineru_local, "installed", return_value=here):
                engines = {row["id"]: row["available"] for row in list_engines()}
            self.assertIs(engines["mineru"], here)

    def without_manim(self, name="deeptutor.book.agents.page_planner.manim_available"):
        return mock.patch(name, return_value=False)

    def test_an_animation_becomes_a_block_this_build_can_make(self):
        from deeptutor.book.agents.page_planner import SectionArchitect
        from deeptutor.book.models import BlockType, Chapter, ContentType

        chapter = Chapter(title="Km", content_type=ContentType.DERIVATION)
        planner = SectionArchitect(llm_enabled=False)
        with mock.patch(
            "deeptutor.book.agents.page_planner.manim_available", return_value=True
        ):
            self.assertIn(BlockType.ANIMATION, [b.type for b in planner.plan_blocks(chapter)])
        with self.without_manim():
            planned = planner.plan_blocks(chapter)
            picked = planner.plan_blocks(chapter, allowed={BlockType.ANIMATION})
            left_out = planner.plan_blocks(chapter, allowed={BlockType.QUIZ})
        self.assertNotIn(BlockType.ANIMATION, [b.type for b in planned])
        stand_in = next(b for b in planned if b.type == BlockType.INTERACTIVE)
        self.assertEqual(stand_in.params["focus"], "core derivation")
        self.assertEqual(stand_in.params["interaction"], "walkthrough")
        self.assertIn(BlockType.INTERACTIVE, [b.type for b in picked])
        self.assertNotIn(BlockType.INTERACTIVE, [b.type for b in left_out])

    def test_a_model_that_asks_for_an_animation_gets_the_stand_in(self):
        from deeptutor.book.agents import page_planner
        from deeptutor.book.models import BlockType, Chapter

        plan = {"blocks": [{"type": "animation", "focus": "the curve", "params": {"quality": "high"}}]}
        with self.without_manim(), mock.patch.object(
            page_planner, "llm_json", mock.AsyncMock(return_value=plan)
        ):
            blocks = asyncio.run(page_planner.SectionArchitect().plan_blocks_async(Chapter(title="Km")))
        self.assertEqual([b.type for b in blocks], [BlockType.SECTION, BlockType.INTERACTIVE])
        self.assertEqual(blocks[1].params["focus"], "the curve")
        self.assertNotIn("quality", blocks[1].params)

    def test_a_block_planned_by_another_build_is_made_as_the_stand_in(self):
        from deeptutor.book.compiler import BookCompiler
        from deeptutor.book.models import Block, BlockStatus, BlockType, Chapter, Page

        compiler = BookCompiler.__new__(BookCompiler)
        asked = []
        compiler.registry = mock.Mock(get=lambda kind: asked.append(kind))
        compiler.storage = mock.Mock(load_page=lambda _book, _page: None)
        compiler.options = mock.Mock(persist_after_each_block=False)
        block = Block(type=BlockType.ANIMATION, status=BlockStatus.PENDING, params={"focus": "f"})
        page = Page(book_id="b", chapter_id="c", title="t", blocks=[block])
        with self.without_manim():
            asyncio.run(compiler._generate_block(
                "b", page, block, mock.Mock(), mock.Mock(book_event=mock.AsyncMock()),
                chapter=Chapter(title="Km"), language="zh", previous_block=None))
        self.assertEqual(asked, [BlockType.INTERACTIVE])

    def test_the_book_menus_are_told_what_to_leave_out(self):
        from deeptutor.api.routers.book import block_types

        with self.without_manim():
            offered = asyncio.run(block_types())
        values = {item["value"]: item["planner_default"] for item in offered["block_types"]}
        self.assertNotIn("animation", values)
        self.assertIs(values["interactive"], True)
        self.assertEqual(offered["unavailable"], ["animation"])

    def test_a_drawing_that_needs_manim_is_neither_offered_nor_attempted(self):
        from deeptutor.agents.chat import agentic_pipeline
        from deeptutor.agents.visualize import capability
        from deeptutor.core.context import UnifiedContext
        from deeptutor.runtime.stream_bus import StreamBus
        from deeptutor.visualizers.protocol import REQUESTED_VISUALIZER_KEY

        with self.without_manim("deeptutor.agents.math_animator.availability.manim_available"):
            catalog = {i["id"]: i for i in capability.get_visualizer_registry().public_catalog()}
        self.assertIs(catalog["manim_video"]["available"], False)
        self.assertIs(catalog["html"]["available"], True)

        used = []

        class Pipeline:
            usage = None

            def __init__(self, **_kwargs):
                pass

            async def run(self, context, _stream):
                used.append(context.metadata[REQUESTED_VISUALIZER_KEY])
                return {'completed': False}

        for asked in ("manim_video", "manim_image"):
            context = UnifiedContext(user_message="x", config_overrides={"render_mode": asked})
            with (
                self.without_manim("deeptutor.agents.visualize.capability.manim_available"),
                mock.patch.object(agentic_pipeline, "AgenticChatPipeline", Pipeline),
                mock.patch.object(
                    capability.VisualizeCapability, "_tool_calling_disabled_for", return_value=""
                ),
            ):
                asyncio.run(capability.VisualizeCapability().run(context, StreamBus()))
        self.assertEqual(used, ["html", "svg"])

    def install(self, output, returncode):
        """Run the one-click engine install with a scripted pip."""
        from deeptutor.services.parsing.engines import _install

        started = {}

        def popen(command, **_kwargs):
            constraints = Path(command[command.index("--constraint") + 1])
            started["constraints"] = constraints
            started["pinned"] = constraints.read_text("utf-8").splitlines()
            return mock.Mock(stdout=iter(output), wait=lambda: returncode)

        manager = _install.BackgroundJobManager()
        with (
            mock.patch.object(_install.subprocess, "Popen", popen),
            mock.patch.object(_install.threading, "Thread", side_effect=lambda target, args, daemon: mock.Mock(
                start=lambda: started.update(run=lambda: target(*args)))),
        ):
            answer = manager.start_install(
                engine="docling", specs=_install.ENGINE_PIP_SPECS["docling"]
            )
            started["run"]()
        return answer, manager.status(), started

    def test_installing_an_engine_never_replaces_what_the_app_runs_on(self):
        from importlib.metadata import version

        answer, status, started = self.install(["Successfully installed\n"], 0)
        self.assertIs(answer["ok"], True)
        self.assertEqual(status["state"], "done")
        self.assertIn(f"pydantic=={version('pydantic')}", started["pinned"])
        self.assertFalse([pin for pin in started["pinned"] if pin.startswith("docling")])
        self.assertFalse(started["constraints"].exists(), "the list is not left behind")

    def test_an_engine_that_does_not_fit_says_so(self):
        import json

        noise = [f"Collecting part{number}\n" for number in range(20)]
        _, status, _ = self.install(
            [*noise, "ERROR: Cannot install docling\n", "ERROR: ResolutionImpossible: see pip\n"], 1
        )
        self.assertEqual(status["state"], "failed")
        self.assertIn("ERROR: Cannot install docling", status["lines"])
        for language in ("en", "zh"):
            locale = DEEPTUTOR / "web" / "locales" / language / "app.json"
            self.assertIn(status["message"], json.loads(locale.read_text("utf-8")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
