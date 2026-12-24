"""Generated behavior slice of the unified turn runtime."""

from __future__ import annotations
from deeptutor.product_brand import PRODUCT_NAME

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING, Any
import uuid

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.core.turn_request import TurnRequest
from deeptutor.runtime.capability_routing import route_explicit_quiz_request
from deeptutor.services.session.protocol import (
    ActiveTurnConflict,
    SUBMISSION_ACCESS_FIELD,
    SUBMISSION_ASSISTANT_FIELD,
    SUBMISSION_PREVIOUS_TURN_FIELD,
    SUBMISSION_REPLAY_FIELD,
    SUBMISSION_USER_FIELD,
)
from deeptutor.services.session.workspace_preferences import (
    WORKSPACE_MODE_MASTERY,
    WORKSPACE_MODE_READING,
)
from deeptutor.services.workspace.activity import workspace_writer

from .._turn_runtime_shared import (
    _apply_course_defaults,
    _coerce_bool,
    _course_conventions_block,
    _extract_selection_tutor_context,
    _llm_selection_dict,
    _mastery_loop_managed,
    _mastery_path_id,
    _partner_group_references,
    _reading_material_id,
    _reading_material_revision,
    _reading_references,
    _reading_viewport,
    _reading_workspace_id,
    _resolve_selection_tutor_context,
    _timed_media_id,
    _TurnExecution,
    _workspace_mode,
)

if TYPE_CHECKING:
    from deeptutor.runtime.coordination import RuntimeCoordinator
    from deeptutor.services.session.protocol import SessionStoreProtocol


# Request snapshots use the browser's display keys. Only these saved turn
# inputs are restored by Resend; runtime bookkeeping and message identity are
# always assembled from the persisted message and current session instead.
_REPLAY_SNAPSHOT_FIELDS: dict[str, str] = {
    "capability": "capability",
    "tools": "enabledTools",
    "knowledge_bases": "knowledgeBases",
    "language": "language",
    "config": "config",
    "notebook_references": "notebookReferences",
    "history_references": "historyReferences",
    "partner_group_references": "partnerGroupReferences",
    "question_notebook_references": "questionNotebookReferences",
    "book_references": "bookReferences",
    "reading_references": "readingReferences",
    "memory_references": "memoryReferences",
    "skills": "skills",
    "mcp": "mcp",
    "persona": "persona",
    "llm_selection": "llmSelection",
    "workspace_mode": "workspaceMode",
    "workspace_id": "workspaceId",
    "course_id": "courseId",
    "mastery_path_id": "masteryPathId",
    "mastery_session_mode": "masterySessionMode",
    "mastery_answer": "masteryAnswer",
    "mastery_skip": "masterySkip",
    "reading_material_id": "readingMaterialId",
    "reading_material_revision": "readingMaterialRevision",
    "reading_workspace_id": "readingWorkspaceId",
    "timed_media_id": "timedMediaId",
    "consult_partner_id": "consultPartnerId",
    "partner_discussion_group_id": "partnerDiscussionGroupId",
    "auto_route": "autoRoute",
}


def _require_open_card(
    path_id: str, session_id: str, question_id: str, answer: str, retry_turn_id: str
) -> None:
    """Check the durable card before a new conversation branch can exist (ADR 0126)."""
    from deeptutor.learning.models import InteractionStatus
    from deeptutor.learning.storage import LearningStore
    from deeptutor.services.session.turn_rejection import StaleMasteryAnswer

    if not path_id:
        raise StaleMasteryAnswer()
    store = LearningStore()
    card = store.get_interaction(path_id, question_id)
    if card is None:
        # Old courses may have only a pending snapshot and no interaction row.
        progress = store.load(path_id)
        pending = progress.pending_question if progress else None
        if pending and pending.question_id == question_id and not store.get_active_interaction(path_id):
            return
        raise StaleMasteryAnswer()
    if card.status in {InteractionStatus.REGISTERED, InteractionStatus.AWAITING_INPUT}:
        return
    if (
        retry_turn_id and retry_turn_id == card.turn_id
        and session_id == card.session_id and answer == card.user_answer
    ):
        # A failed receipt is allowed to resume the original answer (ADR 0015).
        if card.status in {InteractionStatus.ANSWERED, InteractionStatus.GRADED}:
            return
    if card.status == InteractionStatus.ANSWERED and card.question.question_type == "choice":
        from deeptutor.learning.pending import is_readable_choice_answer

        options = card.question.choice_map
        if not is_readable_choice_answer(card.user_answer, options) and is_readable_choice_answer(answer, options):
            return  # Keep the recovery for an unreadable choice (#1004).
    raise StaleMasteryAnswer()


async def _write_admission(store, coordinator, lease, creation):
    """Keep the SQLite receipt and release only our own turn on cancellation (#3162)."""
    row_write = asyncio.create_task(creation)
    try:
        return await asyncio.shield(row_write)
    except (Exception, asyncio.CancelledError) as exc:
        cancelled = isinstance(exc, asyncio.CancelledError)

        async def settle_admission() -> None:
            try:
                if cancelled:
                    abandoned = await row_write
                    if not abandoned.get(SUBMISSION_REPLAY_FIELD):
                        await store.transition_turn(
                            abandoned["id"],
                            "cancelled",
                            expected_status="running",
                            fencing_token=lease.fencing_token if lease is not None else None,
                            error="Turn cancelled during admission",
                        )
            finally:
                if lease is not None and coordinator is not None:
                    await coordinator.release_turn(lease)

        cleanup = asyncio.create_task(settle_admission())
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                continue
        cleanup.result()
        raise


def _retry_workspace_access(original: Any, requested: Any) -> str:
    """Bound both Regenerate and failed submission recovery to the saved grant."""
    if requested is not None and requested not in ("workspace", "full"):
        raise RuntimeError("workspace_access_invalid")
    return "full" if original == "full" and requested != "workspace" else "workspace"


class TurnRequestPreparer:
    if TYPE_CHECKING:
        store: SessionStoreProtocol
        coordinator: RuntimeCoordinator | None
        owner_id: str
        _coordination_scope: str
        _lock: asyncio.Lock
        _executions: dict[str, _TurnExecution]

        async def _ensure_accepting_turns(self) -> None: ...

        def _turns_blocked_for_update_locked(self) -> bool: ...

        async def _validate_mastery_session_topic(
            self,
            *,
            session_id: str,
            requested_path_id: str,
            remembered_path_id: str,
        ) -> None: ...

        async def _commit_mastery_card_answer(
            self,
            *,
            path_id: str,
            session_id: str,
            turn_id: str,
            question_id: str,
            answer: str,
            retry_turn_id: str = "",
        ) -> None: ...

        async def _acquire_mastery_path_lease(
            self,
            *,
            path_id: str,
            session_id: str,
            turn_id: str,
            owns_path: bool,
            reserve_answer: bool = False,
        ) -> None: ...

        async def _publish_live_event(
            self,
            execution: _TurnExecution,
            event: StreamEvent,
        ) -> dict[str, Any]: ...

        async def _run_turn(self, execution: _TurnExecution) -> None: ...

        async def _coordinate_execution(self, execution: _TurnExecution) -> None: ...

    async def _acquire_after_finishing_turn(
        self, turn_id: str, scope: str, session_id: str
    ) -> Any:
        """DeepSteam 2026-10-15 responsiveness: wait briefly for a turn that is only finishing.

        Stop sends ``cancel_turn`` and closes the socket, and the next message
        arrives on a new socket before the stopped turn has unwound. A finished
        answer also keeps its session for what follows it (``after_answer``).
        Both used to reject the new message ("not sent"). A turn that is still
        generating its answer is not waited for.
        """
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            active = await self.store.get_active_turn(session_id)
            if active is None:
                async with self._lock:
                    tails = [
                        execution
                        for execution in self._executions.values()
                        if execution.session_id == session_id
                    ]
                for execution in tails:
                    for task in (execution.title_task, execution.reading_task):
                        if task is not None:
                            task.cancel()
            else:
                active_id = str(active.get("id") or active.get("turn_id") or "")
                commands = await self.coordinator.read_commands(active_id) if active_id else []
                if not any(str(command.kind) == "cancel" for _stream_id, command in commands):
                    return None
            await asyncio.sleep(0.05)
            lease = await self.coordinator.acquire_turn(turn_id, scope, self.owner_id)
            if lease is not None:
                return lease
        return None

    @workspace_writer
    async def start_turn(
        self,
        payload: dict[str, Any],
        *,
        replace_assistant_message_id: int | str | None = None,
        reapply_tool_manifest: bool = False,
        regeneration_request_id: str | None = None,
        continues_answer: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        await self._ensure_accepting_turns()
        from deeptutor.services.workspace.context import get_workspace_scope

        active_scope = get_workspace_scope()
        if active_scope is not None and active_scope.archived:
            raise RuntimeError("Restore this workspace before starting a conversation.")
        # ``TurnRuntimeManager`` remains a one-version compatibility facade;
        # transport adapters normally strip their envelope before reaching it.
        payload = TurnRequest.model_validate(
            {key: value for key, value in payload.items() if key != "type"}
        ).to_payload()
        persona_explicit = "persona" in payload
        if not payload.get("language"):
            from deeptutor.services.settings.interface_settings import (
                get_response_language,
            )

            payload = {**payload, "language": get_response_language(default="en")}
        raw_config = dict(payload.get("config", {}) or {})
        # DeepSteam: while the optional-tools request is pending or unavailable,
        # the client can narrow the server defaults to its current tool scope.
        optional_tool_scope = None
        if "_optional_tool_scope" in raw_config:
            scope_names = raw_config.pop("_optional_tool_scope")
            optional_tool_scope = (
                set(scope_names)
                if isinstance(scope_names, list) and all(isinstance(t, str) for t in scope_names)
                else set()
            )
        linked_task_ids = raw_config.pop("linked_task_ids", None)
        resource_reuse = raw_config.pop("_resource_reuse", None)
        persistent_kbs = raw_config.pop("_persistent_knowledge_bases", None)
        per_turn_auto_route = payload.get("auto_route")
        if per_turn_auto_route is None:
            from deeptutor.services.config.runtime_settings import load_system_settings

            routing_enabled = _coerce_bool(
                load_system_settings().get("capability_routing_enabled"), False
            )
        else:
            routing_enabled = _coerce_bool(per_turn_auto_route, False)
        # Capture the effective default for Resend, including a disabled rule.
        payload["auto_route"] = routing_enabled
        if (
            payload.get("session_id")
            and await self.store.get_session(payload["session_id"]) is None
        ):
            raise RuntimeError("Conversation not found in this workspace.")
        session = await self.store.ensure_session(payload.get("session_id"))
        preferences = session.get("preferences") or {}
        # A conversation-level choice wins over the account default that the
        # browser sends on every turn. Only the selector's explicit field may
        # change or clear this durable override (#1511).
        if "reply_language_override" in payload:
            reply_language_override = payload["reply_language_override"]
        else:
            reply_language_override = preferences.get("reply_language_override")
        if reply_language_override:
            payload["language"] = reply_language_override
        payload["_reply_language_fixed"] = bool(reply_language_override)

        # Freeze the content binding at admission, before scheduling the turn.
        # Existing conversations are moved through the organization endpoint;
        # a stale tab must never move one by sending its cached preference.
        from deeptutor.multi_user.context import get_current_user
        from deeptutor.services.partners.scope import is_partner_user_id
        from deeptutor.services.workspace import get_content_workspace_service
        from deeptutor.services.workspace.context import get_workspace_scope

        scope = get_workspace_scope()
        if scope is not None:
            requested = str(payload.get("workspace_id") or "")
            if "workspace_id" in payload and requested != scope.workspace_id:
                raise RuntimeError("The request workspace does not match its connection.")
            stored = str(preferences.get("workspace_id") or "")
            if "workspace_id" in preferences and stored != scope.workspace_id:
                raise RuntimeError("The conversation belongs to another workspace.")
            payload["workspace_id"] = scope.workspace_id

        content_workspace_id = str(preferences.get("workspace_id") or "").strip()
        if "workspace_id" in payload:
            requested_workspace_id = str(payload.get("workspace_id") or "").strip()
            if "workspace_id" in preferences and requested_workspace_id != content_workspace_id:
                raise RuntimeError("The conversation workspace changed. Reload the conversation.")
            content_workspace_id = requested_workspace_id
        content_workspace_enabled = (
            "workspace_id" in preferences
            or "workspace_id" in payload
            or (not is_partner_user_id(get_current_user().id))
        )
        if content_workspace_enabled:
            workspace_service = get_content_workspace_service()
            if content_workspace_id == workspace_service.general_binding().workspace_id:
                content_workspace_id = ""
            binding = (
                workspace_service.validate_chat_binding(
                    content_workspace_id,
                    existing=content_workspace_id == preferences.get("workspace_id"),
                )
                if content_workspace_id
                else workspace_service.session_binding(session["id"])
            )
            payload["_content_workspace_id"] = binding.workspace_id

        legacy_watching = (
            payload.get("workspace_mode") == "immersive_watching"
            or payload.get("capability") == "immersive_watching"
            or payload.get("session_kind") == "immersive_watching"
            or preferences.get("workspace_mode") == "immersive_watching"
            or preferences.get("capability") == "immersive_watching"
            or preferences.get("session_kind") == "immersive_watching"
        )
        if legacy_watching:
            timed_media_id = _timed_media_id(
                payload.get("timed_media_id") or preferences.get("timed_media_id")
            )
            if not timed_media_id:
                raise RuntimeError("The legacy Watching video is unavailable.")
            try:
                from deeptutor.video_learning.reading_migration import WatchingToReadingMigration

                migrated = await WatchingToReadingMigration().migrate(
                    timed_media_id,
                    session_id=str(session.get("id") or ""),
                    session_title=str(session.get("title") or "Imported video conversation"),
                )
            except Exception as exc:
                raise RuntimeError(
                    "The legacy Watching video could not be opened in Reading."
                ) from exc
            preferences = {
                **preferences,
                "capability": "chat",
                "workspace_mode": WORKSPACE_MODE_READING,
                "session_kind": "immersive_reading",
                "reading_workspace_id": migrated.reading_workspace_id,
                "reading_material_id": migrated.reading_material_id,
                "timed_media_id": timed_media_id,
            }
            legacy_viewport = (
                payload.get("timed_media_viewport") or preferences.get("timed_media_viewport") or {}
            )
            preferences.pop("timed_media_viewport", None)
            session["preferences"] = preferences
            await self.store.update_session_preferences(str(session.get("id")), preferences)
            payload = {
                **payload,
                "capability": "chat",
                "workspace_mode": WORKSPACE_MODE_READING,
                "reading_workspace_id": migrated.reading_workspace_id,
                "reading_material_id": migrated.reading_material_id,
                "timed_media_id": timed_media_id,
            }
            # TimedMedia remains a legacy cache pointer on the session, but
            # execution is wholly Reading-owned from here onward.
            if (
                isinstance(legacy_viewport, dict)
                and legacy_viewport.get("time_seconds") is not None
            ):
                payload["reading_viewport"] = {"time_seconds": legacy_viewport["time_seconds"]}
            payload.pop("timed_media_id", None)
            payload.pop("timed_media_viewport", None)

        course_id_explicit = "course_id" in payload
        requested_course_id = str(
            (payload.get("course_id") if course_id_explicit else preferences.get("course_id")) or ""
        ).strip()
        bound_course = None
        if requested_course_id:
            from deeptutor.services.courses import (
                CourseNotFoundError,
                get_course_service,
            )

            try:
                bound_course = await asyncio.to_thread(
                    get_course_service().get,
                    requested_course_id,
                )
            except CourseNotFoundError:
                requested_course_id = ""
        if bound_course is not None:
            payload = _apply_course_defaults(
                payload,
                bound_course,
                preferences=preferences,
            )

        requested_capability = str(payload.get("capability") or "chat")
        # Resolved before routing, and from the *requested* action: the
        # workspace is what decides whether this turn may be re-routed at all,
        # so it cannot be derived from the routing outcome.
        workspace_mode_explicit = "workspace_mode" in payload
        workspace_mode = _workspace_mode(
            payload.get("workspace_mode")
            if workspace_mode_explicit
            else preferences.get("workspace_mode"),
            capability=requested_capability,
        )
        capability_route = route_explicit_quiz_request(
            payload.get("content"),
            requested_capability,
            enabled=routing_enabled,
            workspace_mode=workspace_mode,
        )
        capability = (
            capability_route.capability if capability_route is not None else requested_capability
        )
        try:
            from deeptutor.multi_user.learning_access import apply_learning_policy

            payload = apply_learning_policy({**payload, "capability": capability})
        except PermissionError as exc:
            raise RuntimeError(str(exc)) from exc

        payload.pop("timed_media_id", None)
        payload.pop("timed_media_viewport", None)
        try:
            from deeptutor.runtime.request_contracts import validate_capability_config

            # A routed capability owns a different schema. Chat-only options
            # must not be smuggled into the generator; the user request itself
            # carries the desired topic/count.
            validated_public_config = validate_capability_config(
                capability,
                {} if capability_route is not None else raw_config,
            )
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        payload = {
            **payload,
            "capability": capability,
            "workspace_mode": workspace_mode,
            "course_id": requested_course_id,
            # Rendered here, where the course is already loaded and validated,
            # and carried on the payload so the run phase needs no second read.
            # Session preferences are assembled key by key below, so this rides
            # along without being persisted.
            "course_conventions": (
                _course_conventions_block(bound_course, str(payload.get("language") or "en"))
                if bound_course is not None
                else ""
            ),
            "requested_capability": requested_capability,
            "capability_route": (
                capability_route.as_metadata() if capability_route is not None else None
            ),
            "config": validated_public_config,
        }
        from deeptutor.services.session.turn_rejection import (
            TurnInputRequired,
            TurnModelRequired,
            has_turn_input,
        )

        if not has_turn_input(payload):
            # Nothing to answer: refuse before a turn or an empty question row
            # exists, so the conversation stays exactly as it was.
            raise TurnInputRequired()
        reading_workspace_id = _reading_workspace_id(payload.get("reading_workspace_id"))
        reading_material_id = _reading_material_id(payload.get("reading_material_id"))
        reading_material_revision = _reading_material_revision(
            payload.get("reading_material_revision")
        )
        reading_catalog = None
        if workspace_mode == WORKSPACE_MODE_READING and reading_workspace_id:
            from deeptutor.reading import ReadingCatalogStore

            reading_catalog = ReadingCatalogStore()
            reading_workspace = reading_catalog.get_workspace(reading_workspace_id)
            if reading_workspace is None:
                raise RuntimeError("The reading workspace is unavailable.")
            if payload.get("preserve_session_preferences"):
                # A saved turn can predate the active tab, or even the first
                # material. Verify its existing link without updating it.
                if not any(
                    row.session_id == session["id"]
                    for row in reading_catalog.list_sessions(reading_workspace_id)
                ):
                    raise RuntimeError("This conversation is no longer in the saved reading workspace.")
            else:
                reading_material_id = reading_material_id or str(
                    reading_workspace.active_material_id or ""
                )
            if reading_material_id and reading_material_id not in {
                tab.material.material_id for tab in reading_workspace.tabs
            }:
                raise RuntimeError("The active material is not part of this reading workspace.")
        # The workspace and saved session can still contain a material whose
        # learner assignment has since been revoked. Authorize the resolved
        # material, including a default chosen from the workspace, before
        # attaching the session or admitting a replayed turn.
        if reading_material_id:
            from deeptutor.multi_user.learning_access import assert_learning_material

            try:
                assert_learning_material(reading_material_id)
            except PermissionError as exc:
                raise RuntimeError(str(exc)) from exc
            # DeepSteam: freeze the currently available timed transcript at
            # admission, before the user snapshot and model prompt are built.
            # Pinned quotations/replays of changed content still fail closed.
            from deeptutor.reading import ReadingStore
            from deeptutor.reading.source_revision import resolve_media_revision

            reading_material_revision, reading_viewport, source_refresh = resolve_media_revision(
                ReadingStore(), reading_material_id, reading_material_revision,
                payload.get("reading_viewport"), replay=bool(payload.get("regenerate")),
                language=payload.get("language") or "en",
            )
            payload = {**payload, "reading_material_revision": reading_material_revision,
                       "reading_viewport": reading_viewport}
            if source_refresh:
                payload["_reading_source_refresh"] = source_refresh
        if reading_catalog is not None:
            payload = {
                **payload,
                "reading_workspace_id": reading_workspace_id,
                "reading_material_id": reading_material_id,
                "reading_material_revision": reading_material_revision,
            }
        # A mastery path has a longer lifetime than any one conversation.
        # Persist the explicit association on the session, and restore it on
        # later turns whose frontend payload omits the field.
        mastery_path_explicit = "mastery_path_id" in payload
        configured_mastery_path_id = _mastery_path_id(
            payload.get("mastery_path_id")
            if mastery_path_explicit
            else preferences.get("mastery_path_id")
        )
        mastery_binding = None
        if workspace_mode == WORKSPACE_MODE_MASTERY:
            from deeptutor.learning.identity import resolve_mastery_path_binding

            mastery_binding = resolve_mastery_path_binding(
                configured_path_id=configured_mastery_path_id,
                book_references=payload.get("book_references", []),
                session_id=session["id"],
            )
            mastery_path_id = mastery_binding.path_id
            await self._validate_mastery_session_topic(
                session_id=session["id"],
                requested_path_id=mastery_path_id,
                remembered_path_id=_mastery_path_id(preferences.get("mastery_path_id")),
            )
        else:
            mastery_path_id = configured_mastery_path_id
        mastery_lease_managed = bool(
            mastery_binding is not None and _mastery_loop_managed(workspace_mode, capability)
        )
        # What this conversation is for — designing the outline, learning, or
        # reviewing. Durable session state like the path id, but *mutable*:
        # the tutor may change it mid-turn with ``mastery_mode`` and the
        # learner may change it from the header, so the value a turn starts
        # with is only where it starts.
        from deeptutor.capabilities.mastery.mode import enforced_mode

        # ``or``, not "is the key present": the client writes this key on every
        # turn and leaves it null whenever it does not happen to hold the mode
        # in memory (a reload, a session loaded from the server before its
        # preference came back). Reading a null as "the client said none" threw
        # away the mode the conversation was actually in — so the tutor was
        # told it was studying while the learner watched the outline mode
        # highlighted above the transcript, and never switched because it
        # believed it already had.
        raw_mastery_mode = preferences.get("mastery_session_mode") or payload.get(
            "mastery_session_mode"
        )
        # ``enforced_mode`` rather than ``normalize_mode``: a conversation that
        # never recorded a mode must stay unrecorded all the way down to the
        # tools, which read the absence as "enforce nothing".
        mastery_session_mode = enforced_mode(raw_mastery_mode)
        payload = {
            **payload,
            "mastery_path_id": mastery_path_id,
            "mastery_path_lease_managed": mastery_lease_managed,
            "mastery_session_mode": mastery_session_mode,
            "mastery_review_handoff": bool(
                preferences.get("mastery_review_handoff")
            ),
            "mastery_pending_assess_kind": str(
                preferences.get("mastery_pending_assess_kind") or ""
            ),
            "mastery_next_kp_id": str(preferences.get("mastery_next_kp_id") or ""),
            "mastery_control_state": str(
                preferences.get("mastery_control_state") or ""
            ),
        }
        # Persona is a session-level preference (mirrors llm_selection): an
        # explicit ``persona`` key in the payload — including an empty string,
        # which means "Default" / no persona — wins and is persisted below.
        # A course default is filled above only when that key was absent; with
        # neither, the session's stored preference survives reloads.
        persona_pref = str(
            (payload.get("persona") if "persona" in payload else preferences.get("persona")) or ""
        ).strip()
        payload = {**payload, "persona": persona_pref}
        # Which skills and MCP servers this conversation narrowed itself to,
        # resolved the same way as persona and the KB scope: an explicit key in
        # the payload wins and is persisted below (an explicit empty list means
        # "back to everything the workspace allows"), an absent key keeps what
        # the conversation already chose so a reload does not widen its reach.
        skills_explicit = "skills" in payload
        mcp_explicit = "mcp" in payload
        selected_skills = list(
            (payload.get("skills") if skills_explicit else preferences.get("skills")) or []
        )
        selected_mcp = list((payload.get("mcp") if mcp_explicit else preferences.get("mcp")) or [])
        payload = {**payload, "skills": selected_skills, "mcp": selected_mcp}
        llm_selection_explicit = "llm_selection" in payload
        raw_llm_selection = (payload.get("llm_selection") if llm_selection_explicit
                             else preferences.get("llm_selection"))
        try:
            from deeptutor.services.model_selection.runtime import resolve_model_selection

            frozen_llm_config, resolved_selection, resolved_model = resolve_model_selection(raw_llm_selection)
            llm_selection = _llm_selection_dict(raw_llm_selection)
        except (ValueError, PermissionError) as exc:
            raise TurnModelRequired(str(exc)) from exc
        # If the caller didn't pin a per-turn tool list (e.g. non-web
        # channels or the new web UI which sources tools from
        # /settings/tools), back-fill from the user's saved toggleable-tool
        # preference so the chat pipeline sees the same set the user picked
        # in Settings. Callers that explicitly pass ``tools`` (including
        # an empty list) keep their value untouched.
        if payload.get("tools") is None:
            try:
                from deeptutor.services.settings.interface_settings import (
                    get_enabled_optional_tools,
                )

                defaults = list(get_enabled_optional_tools())
                if optional_tool_scope is not None:
                    defaults = [name for name in defaults if name in optional_tool_scope]
                payload = {**payload, "tools": defaults}
            except Exception:
                payload = {**payload, "tools": []}
        # Admin-imposed per-user tool whitelist (grant v2). Sits after the
        # back-fill so explicit caller lists and settings defaults pass the
        # same gate; this is the single enforcement point for every
        # capability's turn.
        from deeptutor.multi_user.tool_access import allowed_optional_tools

        allowed_tools = allowed_optional_tools()
        if allowed_tools is not None:
            payload = {
                **payload,
                "tools": [t for t in (payload.get("tools") or []) if t in allowed_tools],
            }
        # A teaching capability's manifest only describes its own tools.
        # Freeze the actual user choice before the per-capability pruning.
        selected_tools = list(payload.get("tools") or [])
        payload["_harness_web_search"] = "web_search" in selected_tools
        if reapply_tool_manifest or (capability_route is not None and capability_route.auto_routed):
            from deeptutor.runtime.registry.capability_registry import (
                get_capability_registry,
            )

            routed_capability = get_capability_registry().get(capability)
            allowed_by_manifest = set(routed_capability.manifest.tools_used) if routed_capability else set()
            payload["_selected_tools"] = selected_tools
            payload["tools"] = [name for name in selected_tools if name in allowed_by_manifest]
        payload = {**payload, "llm_selection": llm_selection,
                   "_resolved_llm_selection": resolved_selection, "_resolved_model": resolved_model}
        if linked_task_ids is not None:
            from deeptutor.services.task_board import LinkTasks, get_task_board_store
            from deeptutor.services.workspace.context import current_workspace_id

            task_links = LinkTasks(workspace_id=current_workspace_id(), task_ids=linked_task_ids)
            await asyncio.to_thread(get_task_board_store().link_tasks, session["id"], task_links)
        preference_update: dict[str, Any] = {
            # Auto-routing is a one-turn execution choice; keep the durable
            # preference on what the caller explicitly selected.
            "capability": requested_capability,
            "tools": list(selected_tools),
            "knowledge_bases": list(payload.get("knowledge_bases") or []),
            "language": str(payload.get("language") or "en"),
        }
        if payload.get("capability_once"):
            # One turn in another mode; the conversation keeps its own.
            preference_update.pop("capability")
        if "reply_language_override" in payload:
            preference_update["reply_language_override"] = reply_language_override
        if content_workspace_enabled and "workspace_id" not in preferences:
            preference_update["workspace_id"] = content_workspace_id or None
        # Missing legacy chat fields should not manufacture an empty stored
        # preference. Explicit empties still clear a workspace, while a
        # non-empty legacy capability is persisted as part of migration.
        if workspace_mode_explicit or workspace_mode:
            preference_update["workspace_mode"] = workspace_mode
        if course_id_explicit:
            preference_update["course_id"] = requested_course_id

        raw_selection_context = payload.get("selection_tutor_context")
        if isinstance(raw_selection_context, dict):
            selection_tutor_context = _extract_selection_tutor_context(
                {"selection_tutor_context": dict(raw_selection_context)}
            )
            if selection_tutor_context is None:
                raise RuntimeError("Selection tutor context requires selected text")
            try:
                selection_tutor_context = await _resolve_selection_tutor_context(
                    self.store,
                    selection_tutor_context,
                )
            except ValueError as exc:
                raise RuntimeError(str(exc)) from exc
            payload["selection_tutor_context"] = selection_tutor_context
            parent_session_id = str(selection_tutor_context.get("parent_session_id") or "").strip()
            if parent_session_id == session["id"]:
                raise RuntimeError("A selection tutor session cannot parent itself")
            if parent_session_id:
                from deeptutor.services.session.organization import (
                    validate_parent_assignment,
                )

                try:
                    parent_session = await validate_parent_assignment(
                        self.store,
                        session_id=session["id"],
                        parent_session_id=parent_session_id,
                    )
                except (LookupError, ValueError) as exc:
                    raise RuntimeError(str(exc)) from exc
                parent_preferences = parent_session.get("preferences") or {}
                if "workspace_id" in parent_preferences:
                    inherited_id = str(parent_preferences.get("workspace_id") or "")
                    preference_update["workspace_id"] = inherited_id or None
                    workspace_service = get_content_workspace_service()
                    inherited_binding = (
                        workspace_service.validate_chat_binding(inherited_id, existing=True)
                        if inherited_id
                        else workspace_service.session_binding(parent_session_id)
                    )
                    payload["_content_workspace_id"] = inherited_binding.workspace_id
                preference_update.update(
                    {
                        "parent_session_id": parent_session_id,
                        "session_kind": "selection_tutor",
                        "course_id": str(parent_preferences.get("course_id") or ""),
                    }
                )
        if llm_selection or llm_selection_explicit:
            preference_update["llm_selection"] = llm_selection or None
        if persona_explicit:
            # Persist explicit set AND explicit clear ("" = back to Default).
            preference_update["persona"] = persona_pref
        if skills_explicit:
            preference_update["skills"] = selected_skills
        if mcp_explicit:
            preference_update["mcp"] = selected_mcp
        from .resource_reuse import apply_resource_reuse

        apply_resource_reuse(preference_update, resource_reuse, persistent_kbs)
        if mastery_path_explicit or mastery_binding is not None:
            # Mastery turns persist their fully resolved path so a later turn
            # cannot silently fall back to a different aggregate.
            preference_update["mastery_path_id"] = mastery_path_id
            # …and what the conversation is for, which is decided when it is
            # opened and must survive every later turn that does not restate it.
            if mastery_session_mode:
                preference_update["mastery_session_mode"] = mastery_session_mode
        if workspace_mode == WORKSPACE_MODE_READING and reading_workspace_id:
            preference_update.update(
                {
                    "session_kind": "immersive_reading",
                    "reading_workspace_id": reading_workspace_id,
                    "reading_material_id": reading_material_id,
                }
            )
        elif (
            workspace_mode_explicit
            and not workspace_mode
            and preferences.get("session_kind") == "immersive_reading"
        ):
            preference_update.update(
                {
                    "session_kind": "chat",
                    "reading_workspace_id": "",
                    "reading_material_id": "",
                }
            )
        # DeepSteam: reject invalid references before reserving the session.
        lease = None
        if self.coordinator is not None:
            turn_id = f"turn_{int(time.time() * 1000)}_{uuid.uuid4().hex[:10]}"
            lease = await self.coordinator.acquire_turn(
                turn_id,
                f"{self._coordination_scope}:{session['id']}",
                self.owner_id,
            )
            if lease is None:
                lease = await self._acquire_after_finishing_turn(
                    turn_id,
                    f"{self._coordination_scope}:{session['id']}",
                    session["id"],
                )
            if lease is None:
                # The turn may be this very message, sent again after a lost
                # connection: the caller then answers with that turn.
                raise ActiveTurnConflict("Session already has an active or recovering turn")
        answer_reservation = ""
        retry_turn = ""
        try:
            submission_kwargs = {}
            card_answer = payload.get("mastery_answer") or {}
            if isinstance(card_answer, dict) and card_answer.get("question_id"):
                # Same-submission replay is handled in TurnApplicationService.
                # Check again after waiting for a finishing turn's coordinator
                # lease. A stale tab must not reach begin_turn or the model.
                prior = None
                lookup = getattr(self.store, "submission_turn", None)
                # Resend carries a fresh submission id. Only the superseded
                # turn identifies the failed attempt whose answer we own.
                if payload.get("regenerate") and payload.get("superseded_turn_id"):
                    prior = await self.store.get_turn(payload["superseded_turn_id"])
                elif payload.get("client_submission_id") and callable(lookup):
                    prior = await lookup(payload["client_submission_id"])
                if (
                    prior
                    and prior.get("session_id") == session["id"]
                    and prior.get("status") in {"failed", "cancelled"}
                ):
                    retry_turn = prior["id"]
                replay = (
                    prior and prior.get("session_id") == session["id"]
                    and prior.get("status") not in {"failed", "cancelled"}
                    and payload.get("client_submission_id")
                    and payload.get("persist_user_message", True)
                    and not payload.get("regenerate")
                )
                if replay:
                    if lease is not None and self.coordinator is not None:
                        await self.coordinator.release_turn(lease)
                    return session, prior
                card_identity = (
                    mastery_binding.path_id if mastery_binding and mastery_lease_managed else "",
                    session["id"],
                    str(card_answer["question_id"]),
                    str(card_answer.get("text") or ""),
                    retry_turn,
                )
                await asyncio.to_thread(_require_open_card, *card_identity)
                answer_reservation = (
                    lease.turn_id if lease is not None
                    else f"turn_{int(time.time() * 1000)}_{uuid.uuid4().hex[:10]}"
                )
            if (
                payload.get("client_submission_id")
                and payload.get("persist_user_message", True)
                and not payload.get("regenerate")
                and callable(getattr(self.store, "reserve_submission", None))
            ):
                submission_kwargs["submission_id"] = payload["client_submission_id"]
            if answer_reservation:
                async def admit_answer():
                    # Reserve without binding, then check under the path lock.
                    # _write_admission shields this entire sequence, including
                    # the period where no conversation turn exists yet.
                    await self._acquire_mastery_path_lease(
                        path_id=card_identity[0], session_id=session["id"],
                        turn_id=answer_reservation, owns_path=False, reserve_answer=True,
                    )
                    await asyncio.to_thread(_require_open_card, *card_identity)
                    await self._validate_mastery_session_topic(
                        session_id=session["id"], requested_path_id=card_identity[0],
                        remembered_path_id=_mastery_path_id(preferences.get("mastery_path_id")),
                    )
                    return await self.store.begin_turn(
                        session["id"], capability=capability, turn_id=answer_reservation,
                        owner_id=lease.owner_id if lease is not None else "",
                        fencing_token=lease.fencing_token if lease is not None else 0,
                        **submission_kwargs,
                    )

                creation = admit_answer()
            elif lease is None:
                creation = self.store.create_turn(
                    session["id"], capability=capability, **submission_kwargs
                )
            else:
                creation = self.store.begin_turn(
                    session["id"],
                    capability=capability,
                    turn_id=lease.turn_id,
                    owner_id=lease.owner_id,
                    fencing_token=lease.fencing_token,
                    **submission_kwargs,
                )
        except BaseException:
            if lease is not None and self.coordinator is not None:
                with contextlib.suppress(Exception):
                    await self.coordinator.release_turn(lease)
            raise
        turn = None
        try:
            turn = await _write_admission(self.store, self.coordinator, lease, creation)
        finally:
            if answer_reservation and (turn is None or turn.get(SUBMISSION_REPLAY_FIELD)):
                from deeptutor.learning.storage import LearningStore

                await asyncio.shield(asyncio.to_thread(
                    LearningStore().release_path_lease, card_identity[0],
                    turn_id=answer_reservation,
                ))
        if turn.pop(SUBMISSION_REPLAY_FIELD, False):
            if lease is not None and self.coordinator is not None:
                await self.coordinator.release_turn(lease)
            return session, turn
        user_message_id = turn.pop(SUBMISSION_USER_FIELD, None)
        prior_assistant_id = turn.pop(SUBMISSION_ASSISTANT_FIELD, None)
        prior_turn_id = turn.pop(SUBMISSION_PREVIOUS_TURN_FIELD, None)
        saved_access = turn.pop(SUBMISSION_ACCESS_FIELD, None)
        if saved_access is not None or user_message_id is not None:
            payload["workspace_access"] = _retry_workspace_access(saved_access, payload.get("workspace_access"))
        if user_message_id is not None:
            payload = {
                **payload,
                "persist_user_message": False,
                "regenerate": True,
                "regenerated_from_message_id": user_message_id,
                "superseded_turn_id": prior_turn_id,
            }
            if replace_assistant_message_id is None:
                replace_assistant_message_id = prior_assistant_id
        execution = _TurnExecution(
            turn_id=turn["id"],
            session_id=session["id"],
            capability=capability,
            payload=dict(payload),
            lease=lease,
        )
        execution.frozen_llm_config = frozen_llm_config
        # The same cleanup must run for rejected admissions, cancellation,
        # and failures to publish the initial event. A replayed submission
        # returned above must never overwrite the current session settings.
        mastery_lease_acquired = bool(answer_reservation)
        try:
            async with self._lock:
                if self._turns_blocked_for_update_locked():
                    raise RuntimeError(f"{PRODUCT_NAME} is preparing an update; try again after it reconnects")
                self._executions[turn["id"]] = execution
            if mastery_binding is not None and mastery_lease_managed:
                if answer_reservation:
                    # Commit before the loop starts so the tutor's first
                    # mastery_status already reports this answer.
                    await self._commit_mastery_card_answer(
                        path_id=mastery_binding.path_id,
                        session_id=session["id"],
                        turn_id=turn["id"],
                        question_id=str(card_answer.get("question_id") or ""),
                        answer=str(card_answer.get("text") or ""),
                        retry_turn_id=retry_turn,
                    )
                await self._acquire_mastery_path_lease(
                    path_id=mastery_binding.path_id,
                    session_id=session["id"],
                    turn_id=turn["id"],
                    owns_path=mastery_binding.owned_by_session,
                )
                mastery_lease_acquired = True
                persisted_turn = await self.store.get_turn(turn["id"])
                if persisted_turn is None or persisted_turn.get("status") != "running":
                    raise RuntimeError("Mastery turn was cancelled while starting")
            if not payload.get("preserve_session_preferences"):
                # Attach only after model, source, and turn admission checks.
                # This writes both the reader title and its active material.
                if reading_catalog is not None:
                    reading_catalog.attach_session(
                        reading_workspace_id,
                        session["id"],
                        title=str(session.get("title") or "New reading conversation"),
                        active_material_id=reading_material_id or None,
                    )
                await self.store.update_session_preferences(session["id"], preference_update)
            session_metadata: dict[str, Any] = {
                "session_id": session["id"],
                "turn_id": turn["id"],
            }
            if payload.get("_reading_source_refresh"):
                session_metadata["reading_source_refresh"] = payload["_reading_source_refresh"]
            regenerated_from = payload.get("regenerated_from_message_id")
            if regenerated_from is not None:
                session_metadata["regenerated_from_message_id"] = regenerated_from
            superseded_turn_id = payload.get("superseded_turn_id")
            if superseded_turn_id:
                session_metadata["superseded_turn_id"] = str(superseded_turn_id)
            if payload.get("regenerate"):
                session_metadata["regenerate"] = True
                # Regeneration reuses the original user row. Record this attempt's
                # effective grant even if it fails before an answer is saved.
                session_metadata["workspace_access"] = (
                    "full" if payload.get("workspace_access") == "full" else "workspace"
                )
                # Correlate a lost SESSION receipt with one browser command.
                # This value never enters the model input or request snapshot.
                if regeneration_request_id is not None:
                    session_metadata["regeneration_request_id"] = regeneration_request_id
            if continues_answer or (
                payload.get("persist_user_message") is False and not payload.get("regenerate")
            ):
                # DeepSteam: no message of the learner holds this request (a
                # confirmed research outline). Without it here, a failed
                # report could not be asked for again.
                session_metadata["continuation"] = {
                    "content": str(payload.get("content") or ""),
                    "capability": capability,
                    "config": dict(payload.get("config") or {}),
                }
            if capability_route is not None:
                session_metadata["capability_route"] = capability_route.as_metadata()
            await self._publish_live_event(
                execution,
                StreamEvent(
                    type=StreamEventType.SESSION,
                    source="turn_runtime",
                    metadata=session_metadata,
                ),
            )
            # Regenerate must take the old answer out of the conversation before
            # the new task reads its history. Do it only after the new turn has
            # passed admission (including workspace, capability, and model
            # access), while no execution task has been scheduled yet. A rejected
            # replay must leave the original assistant row and its id intact, and
            # a turn that ends without an answer gives it back.
            if replace_assistant_message_id is not None:
                if callable(getattr(type(self.store), "set_aside_answer", None)):
                    removed = await self.store.set_aside_answer(
                        session["id"], payload["regenerated_from_message_id"],
                        replace_assistant_message_id, turn["id"],
                    )
                    execution.replaced_answer_id = replace_assistant_message_id
                else:
                    removed = await self.store.delete_message(replace_assistant_message_id)
                if not removed:
                    raise RuntimeError("Unable to replace the previous assistant message")
            async with self._lock:
                from deeptutor.services.workspace.activity import acquire_activity

                activity = acquire_activity()
                try:
                    execution.task = asyncio.create_task(self._run_turn(execution))
                except BaseException:
                    activity.close()
                    raise
                execution.task.add_done_callback(lambda _done: activity.close())
                if execution.lease is not None and self.coordinator is not None:
                    execution.coordination_task = asyncio.create_task(
                        self._coordinate_execution(execution)
                    )
        except BaseException as exc:
            async with self._lock:
                self._executions.pop(turn["id"], None)
            if mastery_binding is not None and mastery_lease_acquired:
                from deeptutor.learning.storage import LearningStore

                with contextlib.suppress(Exception):
                    await asyncio.to_thread(
                        LearningStore().release_path_lease,
                        mastery_binding.path_id,
                        turn_id=turn["id"],
                    )
            with contextlib.suppress(Exception):
                # A concurrent stop may have already committed cancellation.
                # The row is replayed to the learner: store calm, retryable
                # copy and keep the diagnostic in the server log.
                cancelled = isinstance(exc, asyncio.CancelledError)
                stored_error = "Turn cancelled" if cancelled else "Turn was not started"
                failure_code = "rejected"
                if not cancelled:
                    import logging

                    logging.getLogger(__name__).warning(
                        "Turn %s was not admitted: %s", turn["id"], exc
                    )
                    try:
                        from deeptutor.services.llm import turn_recovery as recovery

                        language = payload.get("language", "en")
                        cause = recovery.cause_of(exc)
                        if cause:
                            # Replays of this row carry the same named cause
                            # the client was told about at admission.
                            stored_error = recovery.cause_message(cause, language)
                            failure_code = cause
                        else:
                            stored_error = recovery.learner_message(recovery.REJECTED, language)
                    except Exception:
                        pass
                from deeptutor.services.llm.turn_recovery import terminal_retryable

                await self.store.transition_turn(
                    turn["id"], "cancelled" if cancelled else "failed",
                    expected_status="running",
                    fencing_token=lease.fencing_token if lease is not None else None,
                    error=stored_error, failure_code=failure_code,
                    retryable=(not cancelled) and terminal_retryable(failure_code),
                )
            if lease is not None and self.coordinator is not None:
                with contextlib.suppress(Exception):
                    await self.coordinator.release_turn(lease)
            raise
        return session, turn

    async def _wait_for_regenerate_slot(self, session_id: str) -> None:
        """Read replacement rows only after a pending Stop has saved its answer."""
        active = await self.store.get_active_turn(session_id)
        if active is None:
            return
        turn_id = str(active.get("id") or active.get("turn_id") or "")
        # Let the application service recover an unowned turn. A live turn,
        # including one paused on a question, must still reject Regenerate.
        if turn_id and self.coordinator is not None:
            commands = await self.coordinator.read_commands(turn_id)
            if any(command.kind == "cancel" for _, command in commands):
                deadline = time.monotonic() + 15.0
                while time.monotonic() < deadline:
                    lease = await self.coordinator.get_lease(turn_id)
                    current = await self.store.get_active_turn(session_id)
                    if current is None:
                        return
                    if str(current.get("id") or current.get("turn_id") or "") != turn_id:
                        # Another tab already started a different turn.
                        raise RuntimeError("regenerate_busy")
                    if lease is None:
                        break
                    await asyncio.sleep(0.05)
        raise ActiveTurnConflict("regenerate_busy", turn_id=turn_id)

    async def regenerate_last_turn(
        self,
        session_id: str,
        overrides: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Re-run the prior user message in ``session_id``.

        Sets the trailing assistant message (if any) aside until the new turn
        has ended (see ``replaced_answer``), then dispatches that turn with ``persist_user_message=False`` and ``regenerate=True`` so
        the runtime knows not to duplicate the user row or refresh long-term
        memory a second time. The original user message stays in place.

        ``overrides.replay_snapshot`` opts into restoring the saved per-turn
        request for a persisted failed-turn Resend. Without it, Regenerate
        retains its session-preference behavior. Explicit overrides win over
        saved fields, including empty lists and strings.
        """
        session_id = str(session_id or "").strip()
        if not session_id:
            raise RuntimeError("nothing_to_regenerate")

        session = await self.store.get_session(session_id)
        if session is None:
            raise RuntimeError("nothing_to_regenerate")

        await self._wait_for_regenerate_slot(session_id)

        overrides = dict(overrides or {})
        receipt_id = overrides.pop("regeneration_request_id", None)
        if receipt_id is not None:
            try:
                if not isinstance(receipt_id, str) or len(receipt_id) != 36:
                    raise ValueError
                parsed_receipt = uuid.UUID(receipt_id)
                if parsed_receipt.version != 4 or str(parsed_receipt) != receipt_id:
                    raise ValueError
            except ValueError:
                raise RuntimeError("Invalid regeneration request ID.") from None
        answer_id = overrides.pop("target_assistant_id", None)
        last_message = None
        previous_turn_id: str | None = None
        if answer_id is not None:
            if type(answer_id) is not int or not 0 < answer_id <= 2**63 - 1:
                raise RuntimeError("Invalid answer selection.")
            if not callable(getattr(type(self.store), "regeneration_pair", None)):
                raise RuntimeError("This conversation does not support branch selection.")
            last_message = {"id": answer_id, "role": "assistant"}
        else:
            last_message = await self.store.get_last_message(session_id)
        # A regenerated answer can be the newest row even when its user
        # question is older than questions on a different branch.
        continued = None
        if (last_message and last_message.get("role") == "assistant"
                and callable(getattr(type(self.store), "regeneration_pair", None))):
            continued = await self.store.continued_answer(session_id, last_message["id"])
            if continued is not None:
                last_user, previous_turn_id = continued["question"], continued["turn_id"]
            else:
                last_user, previous_turn_id = await self.store.regeneration_pair(session_id, last_message["id"])
        else:
            last_user = await self.store.get_last_message(session_id, role="user")
        if last_user is None:
            raise RuntimeError("nothing_to_regenerate")
        if not previous_turn_id and last_message is not None and last_message.get("role") == "assistant":
            for event in last_message.get("events") or []:
                turn_id = str((event or {}).get("turn_id") or "")
                if turn_id:
                    previous_turn_id = turn_id
                    break

        preferences = session.get("preferences") or {}
        replay_snapshot = overrides.pop("replay_snapshot", False) is True
        snapshot = {}
        metadata = last_user.get("metadata") or {}
        if isinstance(metadata, dict):
            candidate = metadata.get("request_snapshot") or metadata.get("requestSnapshot")
            if isinstance(candidate, dict):
                snapshot = candidate
        # The message that the new answer follows.
        replied_to = last_user["id"]
        if continued is not None:
            request = continued["request"]
            replied_to = continued["parent_id"]
            last_user = {**last_user, "content": request["content"], "capability": request["capability"]}
            snapshot = {**snapshot, **request, "capabilityRoute": None}

        capability = str(
            overrides.get("capability")
            or last_user.get("capability")
            or preferences.get("capability")
            or "chat"
        )
        tools = list(
            overrides.get("tools")
            if overrides.get("tools") is not None
            else preferences.get("tools") or []
        )
        knowledge_bases = list(
            overrides.get("knowledge_bases")
            if overrides.get("knowledge_bases") is not None
            else preferences.get("knowledge_bases") or []
        )
        skills = list(
            overrides.get("skills")
            if overrides.get("skills") is not None
            else preferences.get("skills") or []
        )
        mcp = list(
            overrides.get("mcp")
            if overrides.get("mcp") is not None
            else preferences.get("mcp") or []
        )
        from deeptutor.services.settings.interface_settings import get_response_language

        # ``preferences.language`` is the last turn's effective language, not
        # a durable choice. Resolve Auto from today's account setting; the
        # explicit conversation selector is applied by start_turn as usual.
        language = str(overrides.get("language") or get_response_language(default="en"))

        config: dict[str, Any] = dict(
            overrides.get("config") or (continued["request"]["config"] if continued else {})
        )
        consultation_fields = {}
        snapshot_config = snapshot.get("config") or {}
        for field, snapshot_key in (
            ("consult_partner_id", "consultPartnerId"),
            ("partner_discussion_group_id", "partnerDiscussionGroupId"),
        ):
            consultation_fields[field] = (
                overrides[field]
                if field in overrides
                else config.get(field, snapshot.get(snapshot_key, snapshot_config.get(field)))
            )

        # Regenerate uses the current selector, including an explicit return
        # to the default. Resend replays a failed request's snapshot, except
        # for what its client overrides: it names the current model as well.
        llm_selection = overrides.get("llm_selection", preferences.get("llm_selection"))
        mastery_path_id = _mastery_path_id(
            overrides.get("mastery_path_id")
            if "mastery_path_id" in overrides
            else snapshot.get("masteryPathId") or preferences.get("mastery_path_id")
        )
        workspace_mode = _workspace_mode(
            overrides.get("workspace_mode")
            if "workspace_mode" in overrides
            else snapshot.get("workspaceMode") or preferences.get("workspace_mode"),
            capability=capability,
        )

        payload: dict[str, Any] = {
            "session_id": session_id,
            "capability": capability,
            # A turn asked in another mode once (a reading "Quiz me") is
            # regenerated in it once, too — not adopted as the chat's mode.
            "capability_once": "capability" not in overrides
            and snapshot.get("capabilityOnce") is True,
            "workspace_mode": workspace_mode,
            "content": str(last_user.get("content", "") or ""),
            "tools": tools,
            "knowledge_bases": knowledge_bases,
            "skills": skills,
            "mcp": mcp,
            "language": language,
            "attachments": [
                {
                    key: att.get(key)
                    for key in ("type", "url", "base64", "filename", "mime_type", "id")
                    if isinstance(att, dict) and key in att
                }
                for att in (last_user.get("attachments") or [])
                if isinstance(att, dict)
            ],
            # The persisted message-row attachments carry upload-time extras
            # (``id``, ``extracted_text``, ``extracted_chars``) that the wire
            # contract ``OutgoingAttachment`` forbids; project to the allowed
            # fields so start_turn's TurnRequest validation passes on retry
            # (#1484 — otherwise the WS closed with no terminal event and the
            # UI hung on "Thinking..." forever).
            "notebook_references": list(
                overrides.get("notebook_references")
                if overrides.get("notebook_references") is not None
                else preferences.get("notebook_references") or []
            ),
            "history_references": list(
                overrides.get("history_references")
                if overrides.get("history_references") is not None
                else preferences.get("history_references") or []
            ),
            "partner_group_references": _partner_group_references(
                overrides.get("partner_group_references")
                if overrides.get("partner_group_references") is not None
                else snapshot.get("partnerGroupReferences")
                or preferences.get("partner_group_references")
                or []
            ),
            "book_references": list(
                overrides.get("book_references")
                if overrides.get("book_references") is not None
                else snapshot.get("bookReferences") or []
            ),
            "reading_references": _reading_references(
                overrides.get("reading_references")
                if "reading_references" in overrides
                else snapshot.get("readingReferences")
            ),
            "mastery_path_id": mastery_path_id,
            # A regenerate must run as the same kind of conversation the turn
            # originally ran as, or it would be handed a different tool surface
            # than the answer it is replacing.
            "mastery_session_mode": (
                overrides.get("mastery_session_mode")
                if "mastery_session_mode" in overrides
                else preferences.get("mastery_session_mode")
            ),
            # Recovered from the original turn's snapshot so the regenerate runs
            # against the same document. An explicit override wins (the reader
            # may have moved on). Only failed-turn Resend restores the
            # original viewport below.
            "reading_material_id": _reading_material_id(
                overrides.get("reading_material_id")
                if "reading_material_id" in overrides
                else snapshot.get("readingMaterialId")
            ),
            "reading_material_revision": _reading_material_revision(
                overrides.get("reading_material_revision")
                if "reading_material_revision" in overrides
                else snapshot.get("readingMaterialRevision")
            ),
            "reading_workspace_id": _reading_workspace_id(
                overrides.get("reading_workspace_id")
                if "reading_workspace_id" in overrides
                else snapshot.get("readingWorkspaceId") or preferences.get("reading_workspace_id")
            ),
            "timed_media_id": _timed_media_id(
                overrides.get("timed_media_id")
                if "timed_media_id" in overrides
                else snapshot.get("timedMediaId")
            ),
            "config": config,
            **consultation_fields,
            "persist_user_message": False,
            "regenerate": True,
            "regenerated_from_message_id": replied_to,
        }
        if previous_turn_id:
            payload["superseded_turn_id"] = previous_turn_id
        if "llm_selection" in overrides or "llm_selection" in preferences:
            payload["llm_selection"] = llm_selection
        if "reply_language_override" in overrides:
            payload["reply_language_override"] = overrides["reply_language_override"]

        if replay_snapshot:
            payload["preserve_session_preferences"] = True
            # The ordinary Regenerate path intentionally uses current session
            # preferences for many fields. Resend instead repeats the failed
            # message's saved request. Keys absent from an older snapshot keep
            # the legacy fallback, while explicit overrides always take
            # precedence, even when they clear a field.
            for field, snapshot_key in _REPLAY_SNAPSHOT_FIELDS.items():
                if field in overrides:
                    payload[field] = overrides[field]
                elif field == "llm_selection" and snapshot.get("resolvedLlmSelection"):
                    payload[field] = snapshot["resolvedLlmSelection"]
                elif snapshot_key in snapshot:
                    payload[field] = snapshot[snapshot_key]

            # A missing selector inherits the live session override at
            # admission. Older snapshots recorded only the effective language.
            if "reply_language_override" in overrides:
                payload["reply_language_override"] = overrides["reply_language_override"]
            elif "language" in overrides or "language" in snapshot:
                payload["reply_language_override"] = (
                    None if "language" in overrides else snapshot.get("replyLanguageOverride")
                )
            # Legacy chat snapshots did not record inherited routing settings.
            # Their stored capability tells us that they stayed in chat.
            if (
                "auto_route" not in overrides and snapshot.get("autoRoute") is None
                and snapshot.get("capability") == "chat"
            ):
                payload["auto_route"] = False

            # DeepSteam: the saved viewport belongs to one source revision.
            # Keep the normal admission checks for changes to that revision.
            original = _reading_material_id(snapshot.get("readingMaterialId"))
            target = _reading_material_id(payload.get("reading_material_id"))
            if original != target and "reading_material_revision" not in overrides:
                payload.pop("reading_material_revision", None)
            if "reading_viewport" in overrides:
                payload["reading_viewport"] = overrides["reading_viewport"]
            elif (
                original and original == target
                and payload.get("reading_material_revision") == snapshot.get("readingMaterialRevision")
            ):
                if "readingViewport" in snapshot:
                    payload["reading_viewport"] = snapshot["readingViewport"]
                elif isinstance(snapshot.get("readingSelection"), dict):
                    # Earlier builds only saved the visible quote and locator.
                    selection = snapshot["readingSelection"]
                    payload["reading_viewport"] = _reading_viewport({
                        "selection": selection.get("quote"), "locator": selection.get("locator"),
                    })

        # Regenerate and Resend are bounded by the original user request,
        # independently of newer session preferences. A historical request
        # without an explicit access grant can only be replayed in its workspace.
        payload["workspace_access"] = _retry_workspace_access(
            snapshot.get("workspaceAccess"), overrides.get("workspace_access")
        )
        replace_assistant_message_id = (
            last_message["id"]
            if last_message is not None and last_message.get("role") == "assistant"
            else None
        )
        if replay_snapshot and payload["workspace_access"] == "full":
            # Resend also inherits the chosen attempt's narrower scope. A new
            # Regenerate still uses the original question and current choice.
            if callable(getattr(type(self.store), "replay_workspace_access", None)):
                grant = await self.store.replay_workspace_access(
                    session_id, replied_to, metadata.get("turn_id"),
                    replace_assistant_message_id, previous_turn_id,
                )
                if grant != "full":
                    payload["workspace_access"] = "workspace"
            elif (replace_assistant_message_id is not None
                  or callable(getattr(type(self.store), "get_turn", None))):
                # A turn-aware backend may also have failed without writing an answer.
                payload["workspace_access"] = "workspace"

        # A routed answer records its executed capability. Regeneration targets
        # it directly, so the original manifest restriction must be reapplied
        # after today's account grants without changing the conversation mode.
        saved_route = snapshot.get("capabilityRoute")
        start_options: dict[str, Any] = {}
        if receipt_id is not None:
            start_options["regeneration_request_id"] = receipt_id
        if continued is not None:
            start_options["continues_answer"] = True
        if (
            isinstance(saved_route, dict) and saved_route.get("auto_routed") is True
            and saved_route.get("capability") == payload.get("capability")
        ):
            start_options["reapply_tool_manifest"] = True
            if "capability" not in overrides:
                payload["capability_once"] = True

        # Validate the complete replay request before removing the answer it
        # supersedes. A malformed stored snapshot or override must leave the
        # visible conversation intact so the learner can retry safely.
        TurnRequest.model_validate(payload)
        if replace_assistant_message_id is not None:
            start_options["replace_assistant_message_id"] = replace_assistant_message_id
        return await self.start_turn(payload, **start_options)
