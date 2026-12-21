"""DeepSteam offline regressions for turn preferences and saved retries."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch


ROOT = Path(__file__).resolve().parents[1]
MATERIAL = "rm_0123456789ab"
CURRENT = {"profile_id": "new", "model_id": "later"}


def setUpModule():
    stack = ExitStack()
    unittest.addModuleCleanup(stack.close)
    home = stack.enter_context(tempfile.TemporaryDirectory())
    stack.enter_context(patch.dict(os.environ, {key: home for key in (
        "DEEPTUTOR_HOME", "DEEPTUTOR_WORKSPACE_ROOT", "DEEPSTEAM_STATE_ROOT",
        "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA",
    )}))
    stack.enter_context(patch.object(sys, "path", [
        str(ROOT / "runtime/deeptutor-packages"), str(ROOT), *sys.path
    ]))
    stack.callback(os.chdir, Path.cwd())
    os.chdir(home)


def saved_request(viewport=None, *, admitted=None, **extra):
    from deeptutor.services.session._turn_runtime_shared import _request_snapshot_metadata

    payload = admitted or {
        "workspace_mode": "immersive_reading", "reading_workspace_id": "reader",
        "reading_material_id": MATERIAL, "reading_material_revision": 3,
        "reading_viewport": viewport, "llm_selection": None, **extra,
    }
    metadata = _request_snapshot_metadata(
        payload=payload, content=payload.get("content", "Explain this"),
        capability=payload.get("capability", "chat"), config=payload.get("config", {}),
        attachments=[], notebook_references=[], history_references=[],
        partner_group_references=[], question_notebook_references=[], book_references=[],
        persona="", memory_references=[], llm_selection=payload["llm_selection"],
    )
    return json.loads(json.dumps(metadata))["request_snapshot"]


class ReplayTests(unittest.IsolatedAsyncioTestCase):
    async def replay(self, snapshot, **overrides):
        from deeptutor.core.turn_request import TurnRequest
        from deeptutor.services.session.turns.request_preparer import TurnRequestPreparer

        runtime = TurnRequestPreparer()
        runtime.store = AsyncMock()
        runtime.store.get_session.return_value = {"id": "s", "preferences": {"llm_selection": CURRENT}}
        runtime.store.get_active_turn.return_value = None
        runtime.store.get_last_message.return_value = {
            "id": 17, "role": "user", "content": "Explain this",
            "metadata": {"request_snapshot": snapshot},
        }
        runtime.start_turn = AsyncMock()
        await runtime.regenerate_last_turn("s", {"replay_snapshot": True, **overrides})
        runtime.start_turn.assert_awaited_once()
        return TurnRequest.model_validate(runtime.start_turn.await_args.args[0]).to_payload()

    async def test_retry_keeps_quote_locator_and_video_position(self):
        for viewport in (
            {"time_seconds": 0},
            {"time_seconds": 125.75, "locator": 8, "selection": "subtitle"},
            {"locator": 6},
        ):
            with self.subTest(viewport=viewport):
                snapshot = saved_request(viewport)
                if "selection" in viewport:
                    self.assertEqual(snapshot["readingSelection"], {"quote": "subtitle", "locator": 8})
                result = await self.replay(snapshot)
                self.assertEqual(result.get("reading_viewport"), viewport)
                self.assertEqual(result["reading_material_revision"], 3)
                self.assertTrue(result["preserve_session_preferences"])

    async def test_legacy_quote_is_recoverable_without_inventing_a_timestamp(self):
        result = await self.replay({
            "readingMaterialId": MATERIAL,
            "readingSelection": {"quote": "old passage", "locator": 7},
        })
        self.assertEqual(result.get("reading_viewport"), {"selection": "old passage", "locator": 7})

    async def test_ordinary_regenerate_and_changed_sources_do_not_inherit_viewport(self):
        snapshot = saved_request({"time_seconds": 42, "selection": "old passage"})
        ordinary = await self.replay(snapshot, replay_snapshot=False)
        self.assertNotIn("reading_viewport", ordinary)
        self.assertEqual(ordinary["llm_selection"], CURRENT)
        for overrides in (
            {"reading_material_id": "rm_9876543210ab"},
            {"reading_material_revision": 4},
            {"reading_material_id": None},
        ):
            with self.subTest(overrides=overrides):
                result = await self.replay(snapshot, **overrides)
                self.assertNotIn("reading_viewport", result)
                if "reading_material_id" in overrides:
                    self.assertNotIn("reading_material_revision", result)

    async def test_subtitle_import_remaps_old_timestamp_but_rejects_changed_quote(self):
        from deeptutor.reading.source_revision import ReadingRevisionConflict, resolve_media_revision

        source = {"source_hash": "sample", "render_mode": "video", "unit": "segment"}
        current = SimpleNamespace(**source, revision=4)
        old = SimpleNamespace(**source, material_id="sample", revision=3, extractor="bilibili-no-subtitles")
        store = SimpleNamespace(
            manifest=lambda _: current, revisions=lambda _: [old],
            revision_content_matches=lambda *_: False,
            unit_references=lambda _: [
                SimpleNamespace(source_href="#t=120", locator=10),
                SimpleNamespace(source_href="#t=130", locator=11),
            ],
        )
        viewport = {"time_seconds": 125.75, "locator": 8}
        result = await self.replay(saved_request(viewport))
        revision, mapped, _ = resolve_media_revision(
            store, MATERIAL, result["reading_material_revision"], result["reading_viewport"], replay=True,
        )
        self.assertEqual(revision, 4)
        self.assertEqual(mapped, {"time_seconds": 125.75, "locator": 10})
        result = await self.replay(saved_request({**viewport, "selection": "old text"}))
        with self.assertRaises(ReadingRevisionConflict):
            resolve_media_revision(
                store, MATERIAL, result["reading_material_revision"], result["reading_viewport"], replay=True,
            )

    async def test_corrupt_saved_viewport_rejected_before_start(self):
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            await self.replay({**saved_request(), "readingViewport": {"time_seconds": -2}})

    async def test_explicit_override_and_clear_take_precedence(self):
        snapshot = saved_request({"time_seconds": 4})
        for override in (None, {}, {"time_seconds": 12.5}):
            result = await self.replay(snapshot, reading_viewport=override)
            self.assertIn("reading_viewport", result)
            self.assertEqual(result["reading_viewport"], override)

    async def test_default_does_not_inherit_a_later_session_choice(self):
        result = await self.replay(saved_request())
        self.assertIn("llm_selection", result)
        self.assertIsNone(result["llm_selection"])
        original = {"profile_id": "original", "model_id": "chosen", "reasoning_effort": "high"}
        snapshot = saved_request(_resolved_llm_selection=original)
        self.assertEqual((await self.replay(snapshot))["llm_selection"], original)
        self.assertIsNone((await self.replay(snapshot, llm_selection=None))["llm_selection"])
        self.assertEqual((await self.replay({}))["llm_selection"], CURRENT)


class RoutedToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from deeptutor.runtime.registry.capability_registry import CapabilityRegistry
        from deeptutor.services.session.turns.request_preparer import TurnRequestPreparer

        self.runtime = runtime = TurnRequestPreparer()
        runtime._lock = asyncio.Lock()
        runtime._executions = {}
        runtime.coordinator = None
        runtime._ensure_accepting_turns = AsyncMock()
        runtime._turns_blocked_for_update_locked = lambda: False
        runtime._publish_live_event = AsyncMock()
        runtime._run_turn = AsyncMock()
        runtime.store = AsyncMock()
        self.session = {"id": "s", "preferences": {}}
        runtime.store.get_session.return_value = self.session
        runtime.store.ensure_session.return_value = self.session
        runtime.store.get_active_turn.return_value = None
        runtime.store.create_turn.side_effect = [{"id": f"turn{i}"} for i in range(12)]
        registry = CapabilityRegistry()
        registry.load_builtins()

        def stub(path, value):
            return self.enterContext(patch("deeptutor." + path, return_value=value))

        stub("runtime.registry.capability_registry.get_capability_registry", registry)
        stub("services.workspace.activity.acquire_activity", SimpleNamespace(close=lambda: None))
        stub("services.workspace.context.get_workspace_scope", None)
        stub("multi_user.context.get_current_user", SimpleNamespace(id="fixture", is_admin=True))
        stub("multi_user.learning_access.current_learning_policy", None)
        binding = SimpleNamespace(workspace_id="general")
        stub("services.workspace.get_content_workspace_service", SimpleNamespace(
            session_binding=lambda _: binding, general_binding=lambda: binding,
        ))
        self.resolver = stub("services.model_selection.runtime.resolve_model_selection", (object(), CURRENT, {}))
        self.system_settings = stub("services.config.runtime_settings.load_system_settings", {})
        self.defaults = stub("services.settings.interface_settings.get_enabled_optional_tools",
                             ["paper_search", "web_search", "zotero_search"])
        self.grants = stub("multi_user.tool_access.allowed_optional_tools", {"paper_search", "web_search"})

    async def admit(self, tools, **overrides):
        _, turn = await self.runtime.start_turn({
            "session_id": "s", "language": "en", "capability": "chat", "auto_route": True,
            "content": "Create quiz questions", "tools": tools, **overrides,
        })
        execution = self.runtime._executions[turn["id"]]
        await execution.task
        self.session["preferences"] = self.runtime.store.update_session_preferences.await_args.args[1]
        return execution.payload

    async def retry(self, snapshot, **overrides):
        self.runtime.store.get_last_message.return_value = {
            "id": 17, "role": "user", "content": snapshot["content"],
            "capability": snapshot["capability"], "metadata": {"request_snapshot": snapshot},
        }
        _, turn = await self.runtime.regenerate_last_turn("s", {"replay_snapshot": True, **overrides})
        execution = self.runtime._executions[turn["id"]]
        await execution.task
        return execution.payload

    async def test_resend_preserves_language_and_fixed_mode_across_selector_changes(self):
        self.session["preferences"] = {"reply_language_override": "zh"}
        original = saved_request(admitted=await self.admit([], content="Explain this"))
        self.session["preferences"].update(language="fr", reply_language_override="ja")
        for override, language, fixed in (
            ({}, "zh", True),
            ({"language": "de"}, "de", False),
            ({"reply_language_override": "es"}, "es", True),
            ({"reply_language_override": None}, "zh", False),
        ):
            with self.subTest(override=override):
                retry = await self.retry(original, **override)
                self.assertEqual((retry["language"], retry["_reply_language_fixed"]), (language, fixed))
        self.runtime.store.update_session_preferences.assert_awaited_once()
        current = await self.retry(original, replay_snapshot=False)
        self.assertEqual((current["language"], current["_reply_language_fixed"]), ("ja", True))

    async def test_unpinned_and_legacy_resend_do_not_adopt_new_session_override(self):
        original = saved_request(admitted=await self.admit([], content="Explain", reply_language_override=None))
        self.session["preferences"]["reply_language_override"] = "ja"
        for snapshot in (original, {k: v for k, v in original.items() if k != "replyLanguageOverride"}):
            retry = await self.retry(snapshot)
            self.assertEqual((retry["language"], retry["_reply_language_fixed"]), ("en", False))
        self.runtime.store.update_session_preferences.assert_awaited_once()

    async def test_resend_keeps_original_route_when_default_changes(self):
        self.system_settings.return_value = {"capability_routing_enabled": False}
        original = saved_request(admitted=await self.admit(["paper_search"], auto_route=None))
        self.assertEqual(original["capability"], "chat")
        self.system_settings.return_value = {"capability_routing_enabled": True}
        replay = await self.retry(original)
        self.assertEqual(replay["capability"], "chat")
        self.assertEqual(replay["tools"], ["paper_search"])
        self.assertFalse(original["autoRoute"])
        legacy = {k: v for k, v in original.items() if k != "autoRoute"}
        self.assertEqual((await self.retry(legacy))["capability"], "chat")
        self.assertEqual((await self.retry(original, auto_route=True))["capability"], "deep_question")
        self.assertEqual((await self.retry(original, replay_snapshot=False))["capability"], "deep_question")

    async def test_duplicate_legacy_submission_rechecks_access_through_application(self):
        from deeptutor.app.service import TurnApplicationService
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = SQLiteSessionStore(folder / "legacy.db")
        await store.create_session(session_id="s")
        self.runtime.store.create_turn.side_effect = store.create_turn
        service = TurnApplicationService(SimpleNamespace(get=lambda: store),
            SimpleNamespace(get=lambda _: self.runtime), None)
        command = dict(session_id="s", language="en", capability="chat", auto_route=False,
                       content="question", client_submission_id="retry", tools=[])
        _, initial = await service.start_turn(command)
        await self.runtime._executions[initial["id"]].task
        await store.add_message("s", "user", "question", metadata={
            "client_submission_id": "retry", "turn_id": initial["id"], "request_snapshot": {},
        })
        await store.transition_turn(initial["id"], "failed", expected_status="running")
        # Changing the wire payload must still trip the application digest.
        with self.assertRaises(RuntimeError):
            await service.start_turn({**command, "workspace_access": "full"})
        _, retry = await service.start_turn(command)
        execution = self.runtime._executions[retry["id"]]
        await execution.task
        self.assertNotEqual(retry["id"], initial["id"])
        self.assertEqual(execution.payload.get("workspace_access"), "workspace")
        self.assertFalse(any(key.startswith("_submission_") for key in retry))

    async def test_retried_submission_cannot_widen_saved_workspace_access(self):
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for index, (original, requested, expected) in enumerate((
            ("workspace", "full", "workspace"), ("workspace", None, "workspace"),
            (None, None, "workspace"), (None, "full", "workspace"),
            ("full", "workspace", "workspace"), ("full", "full", "full"),
        )):
            with self.subTest(original=original, requested=requested):
                store = SQLiteSessionStore(folder / f"retry-{index}.db")
                await store.create_session(session_id="s")
                await store.reserve_submission("submission", "fixture", "s")
                await store.begin_turn("s", turn_id="first", submission_id="submission")
                user = await store.add_message("s", "user", "question", metadata={
                    "client_submission_id": "submission", "turn_id": "first",
                    "request_snapshot": {"workspaceAccess": original} if original else {},
                })
                await store.transition_turn("first", "failed", expected_status="running")
                self.runtime.store.create_turn.side_effect = store.create_turn
                execution = await self.admit([], content="question", auto_route=False,
                                             client_submission_id="submission", workspace_access=requested)
                self.assertEqual(execution["regenerated_from_message_id"], user)
                self.assertEqual(execution.get("workspace_access"), expected)

    async def test_model_replay_resolves_once_and_rechecks_current_grants(self):
        chosen = {"profile_id": "old", "model_id": "chosen"}
        self.resolver.return_value = (object(), chosen, {"reasoning_effort": "high"})
        original = saved_request(admitted=await self.admit([], content="Explain", llm_selection=None))
        self.session["preferences"]["llm_selection"] = CURRENT
        self.resolver.reset_mock()
        self.resolver.side_effect = PermissionError("model no longer available")
        with self.assertRaisesRegex(RuntimeError, "model no longer available"):
            await self.retry(original)
        self.resolver.assert_called_once_with({**chosen, "reasoning_effort": "high"})
        self.runtime.store.update_session_preferences.assert_awaited_once()
        self.runtime.store.create_turn.assert_awaited_once()
        self.resolver.side_effect = None
        self.resolver.return_value = (object(), CURRENT, {})
        self.resolver.reset_mock()
        await self.retry(original, replay_snapshot=False)
        self.resolver.assert_called_once_with(CURRENT)

    def reader(self):
        from deeptutor.reading import ReadingCatalogStore

        catalog = ReadingCatalogStore(self.enterContext(tempfile.TemporaryDirectory()))
        modes = {MATERIAL: "video", "rm_ffeeddccbbaa": "audio"}
        for key, mode in modes.items():
            catalog.upsert_material(content_id=key, filename=mode, title=mode, source_kind=mode,
                                    render_mode=mode, status="ready")
        catalog.create_workspace("Reader", list(modes), workspace_id="reader")
        self.enterContext(patch("deeptutor.reading.ReadingCatalogStore", return_value=catalog))
        manifest = lambda key: SimpleNamespace(revision=3, render_mode=modes[key])
        self.enterContext(patch("deeptutor.reading.ReadingStore", return_value=SimpleNamespace(manifest=manifest)))
        return catalog, list(modes)

    async def test_video_and_audio_retries_do_not_move_session_even_on_model_failure(self):
        catalog, sources = self.reader()
        for original, current in (sources, sources[::-1]):
            with self.subTest(original=original):
                payload = await self.admit(
                    [], workspace_mode="immersive_reading", reading_workspace_id="reader",
                    reading_material_id=original, reading_material_revision=3,
                    reading_viewport={"time_seconds": 20.75}, content="Explain here",
                )
                snapshot = saved_request(admitted=payload)
                record = catalog.attach_session("reader", "s", title="Current", active_material_id=current)
                self.session["preferences"]["reading_material_id"] = current
                self.resolver.side_effect = PermissionError("model unavailable")
                try:
                    with self.assertRaisesRegex(RuntimeError, "model unavailable"):
                        await self.retry(snapshot)
                finally:
                    self.resolver.side_effect = None
                self.assertEqual(catalog.list_sessions("reader"), [record])
                retry = await self.retry(snapshot)
                self.assertEqual(retry["reading_material_id"], original)
                self.assertEqual(retry["reading_viewport"], {"time_seconds": 20.75})
                self.assertEqual(catalog.list_sessions("reader"), [record])

    async def test_empty_reader_does_not_pick_up_a_later_audio_tab_on_resend(self):
        catalog, sources = self.reader()
        catalog.create_workspace("Empty", workspace_id="other")
        original = await self.admit([], content="Explain", workspace_mode="immersive_reading",
                                    reading_workspace_id="other")
        self.assertFalse(original["reading_material_id"])
        catalog.add_material("other", sources[1], make_active=True)
        retry = await self.retry(saved_request(admitted=original))
        self.assertFalse(retry["reading_material_id"])

    async def test_resend_cannot_reattach_detached_or_revoked_reading_sources(self):
        catalog, sources = self.reader()
        admitted = await self.admit(
            [], workspace_mode="immersive_reading", reading_workspace_id="reader",
            reading_material_id=sources[0], reading_material_revision=3, content="Explain here",
        )
        snapshot = saved_request(admitted=admitted)
        original = catalog.list_sessions("reader")
        with patch("deeptutor.multi_user.learning_access.assert_learning_material",
                   side_effect=PermissionError("material revoked")) as check:
            with self.assertRaisesRegex(RuntimeError, "material revoked"):
                await self.retry(snapshot)
            check.assert_called_once_with(sources[0])
        self.assertEqual(catalog.list_sessions("reader"), original)
        catalog.detach_session("reader", "s")
        with self.assertRaisesRegex(RuntimeError, "no longer in the saved reading workspace"):
            await self.retry(snapshot)
        self.assertEqual(catalog.list_sessions("reader"), [])
        self.runtime.store.create_turn.assert_awaited_once()

    async def test_rejected_normal_turn_does_not_switch_saved_reading_material(self):
        catalog, sources = self.reader()
        original = catalog.attach_session("reader", "s", title="Current", active_material_id=sources[0])
        self.resolver.side_effect = ValueError("unknown model")
        with self.assertRaisesRegex(RuntimeError, "unknown model"):
            await self.admit(
                [], workspace_mode="immersive_reading", reading_workspace_id="reader",
                reading_material_id=sources[1], reading_material_revision=3, content="Explain here",
            )
        self.assertEqual(catalog.list_sessions("reader"), [original])
        self.runtime.store.create_turn.assert_not_awaited()

    async def test_routed_question_keeps_granted_chat_tools_and_rechecks_them_on_resend(self):
        payload = await self.admit(["paper_search", "web_search", "zotero_search"])
        self.assertEqual(payload["capability"], "deep_question")
        self.assertEqual(payload["tools"], ["web_search"])
        self.assertTrue(payload["_harness_web_search"])
        preferences = self.session["preferences"]
        self.assertEqual(preferences["capability"], "chat")
        self.assertEqual(preferences["tools"], ["paper_search", "web_search"])
        snapshot = saved_request(admitted=payload)
        self.assertEqual(snapshot["enabledTools"], preferences["tools"])
        self.runtime.store.get_last_message.return_value = {
            "id": 17, "role": "user", "content": payload["content"],
            "capability": payload["capability"], "metadata": {"request_snapshot": snapshot},
        }
        self.grants.return_value = {"paper_search"}
        _, turn = await self.runtime.regenerate_last_turn("s", {"replay_snapshot": True})
        execution = self.runtime._executions[turn["id"]]
        await execution.task
        self.assertEqual(execution.capability, "deep_question")
        self.assertEqual(execution.payload["tools"], [])
        self.assertFalse(execution.payload["_harness_web_search"])
        self.runtime.store.update_session_preferences.assert_awaited_once()
        self.grants.return_value = None
        _, turn = await self.runtime.regenerate_last_turn("s")
        execution = self.runtime._executions[turn["id"]]
        await execution.task
        self.assertEqual(execution.payload["tools"], ["web_search"])
        updated = self.runtime.store.update_session_preferences.await_args.args[1]
        self.assertNotIn("capability", updated)
        self.assertEqual(updated["tools"], preferences["tools"])

    async def test_default_and_empty_tool_choices_remain_distinct(self):
        for tools, expected in ((None, ["paper_search", "web_search"]), ([], [])):
            with self.subTest(tools=tools):
                payload = await self.admit(tools)
                self.assertEqual(self.session["preferences"]["tools"], expected)
                self.assertEqual(saved_request(admitted=payload)["enabledTools"], expected)
                self.assertEqual(payload["_harness_web_search"], bool(expected))
        self.defaults.assert_called_once()

    async def test_missing_settings_response_intersects_scope_defaults_and_grants(self):
        # Disabled globally, disallowed by account, out of scope, and allowed.
        self.grants.return_value = {"brainstorm", "paper_search", "web_search"}
        for capability in ("chat", "deep_research", "visualize"):
            with self.subTest(capability=capability):
                config = {"mode": "report", "depth": "quick"} if capability == "deep_research" else {}
                payload = await self.admit(
                    None, content="Test", capability=capability,
                    config={**config, "_optional_tool_scope": ["brainstorm", "zotero_search", "paper_search"]},
                )
                self.assertEqual(payload["tools"], ["paper_search"])
                self.assertFalse(payload["_harness_web_search"])
                self.assertNotIn("_optional_tool_scope", payload["config"])
                self.assertEqual({k: payload["config"][k] for k in config}, config)
                self.assertEqual(self.session["preferences"]["tools"], ["paper_search"])

    async def test_invalid_scope_and_explicit_clear_cannot_enable_defaults(self):
        for scope in ([], None, "web_search", ["web_search", {}]):
            with self.subTest(scope=scope):
                payload = await self.admit(None, config={"_optional_tool_scope": scope})
                self.assertFalse(payload["_harness_web_search"])
                self.assertEqual(saved_request(admitted=payload)["enabledTools"], [])
        self.defaults.reset_mock()
        payload = await self.admit([], config={"_optional_tool_scope": ["web_search"]})
        self.defaults.assert_not_called()
        self.assertEqual(payload["tools"], [])


if __name__ == "__main__":
    unittest.main()
