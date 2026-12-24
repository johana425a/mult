"""Guided Learning API Router."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
import html
import json
import re
import time
import uuid

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, field_validator
from pydantic import ValidationError as PydanticValidationError

from deeptutor.learning import policy as learning_policy
from deeptutor.learning.control_plane import (
    build_state,
    next_step,
)
from deeptutor.learning.module_summary import build_module_summary
from deeptutor.learning import prompts as learning_prompts
from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
    MasteryInteraction,
    MasteryTopic,
    PendingQuestion,
    ReadingLearningRecords,
    TopicMetadata,
    TopicSource,
    TopicSourceKind,
)
from deeptutor.learning.objective_relations import (
    ObjectiveRelationError,
    RelationRefs,
    normalize_refs,
)
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningConflictError, LearningStore
from deeptutor.learning.topic_generation import MAX_MODULE_LIMIT
from deeptutor.learning.topic_materials import Chosen, chosen_for, end_unneeded_reading
from deeptutor.learning.workspace_sources import (
    begin_reading,
    failure_code,
    materials_progress,
    present_original,
)
from deeptutor.services.settings.interface_settings import get_response_language
from deeptutor.utils.json_parser import parse_json_response
from deeptutor.utils.passages import shares

router = APIRouter()
ws_router = APIRouter()

#: Materials of one goal, the row that states the goal included.
MAX_TOPIC_SOURCES = 32
_MAX_SOURCE_LABEL = 200

#: Signals that change what a topic screen shows without advancing the path's
#: revision, so they are forwarded even when the durable event tail is empty.
#: A conversation joining or leaving the topic changes its session list; a
#: deleted topic changes everything.
_SCREEN_ONLY_SIGNALS = frozenset({"session.bound", "session.released", "topic.deleted"})


def get_learning_service() -> LearningService:
    # Create a fresh store + service per request to avoid object-level race conditions.
    store = LearningStore()
    return LearningService(store)


def _turn_application_service():
    from deeptutor.app.container import get_application_container

    return get_application_container().turns


def _validate_book_id(book_id: str) -> None:
    """Reject empty or path-traversal-bearing book ids (shared by all endpoints)."""
    if not book_id or ".." in book_id or "/" in book_id or "\\" in book_id or ":" in book_id:
        raise HTTPException(status_code=400, detail="Invalid book_id")


def _parse_modules(body_modules: list[dict]) -> list[LearningModule]:
    """Parse raw module dicts into LearningModule objects (shared by init/replace)."""
    modules: list[LearningModule] = []
    for i, m in enumerate(body_modules):
        kps_data = m.get("knowledge_points", [])
        try:
            kps = [KnowledgePoint(**kp) for kp in kps_data]
        except PydanticValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid knowledge_point data in modules[{i}]: {exc.errors()}",
            ) from exc
        # Remove knowledge_points from m to avoid duplicate argument to LearningModule.
        m_clean = {k: v for k, v in m.items() if k != "knowledge_points"}
        try:
            modules.append(LearningModule(knowledge_points=kps, **m_clean))
        except PydanticValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid module data in modules[{i}]: {exc.errors()}",
            ) from exc
    return modules


def _validate_runnable_modules(modules: list[LearningModule], *, status_code: int = 400) -> None:
    if not modules:
        raise HTTPException(
            status_code=status_code, detail="At least one learning module is required"
        )
    for mod in modules:
        if not mod.knowledge_points:
            raise HTTPException(
                status_code=status_code,
                detail=f"Module {mod.id!r} must contain at least one knowledge point",
            )


#: Before that, another run of the app was at work.
_STARTED = time.time()


async def _cancel_active_learning_turn(book_id: str) -> None:
    learning_store = LearningStore()
    turns = _turn_application_service()
    lease = await asyncio.to_thread(learning_store.get_path_lease, book_id)
    if lease is not None:
        if lease.session_id == "__path_api__":
            if lease.acquired_at < _STARTED:
                # The app was closed in the middle of it, and nobody ends it any more.
                await asyncio.to_thread(
                    learning_store.release_path_lease, book_id, turn_id=lease.turn_id
                )
            # Else another administrative mutation owns the path. The caller's
            # acquisition attempt will return a deterministic HTTP 409.
            return
        if await turns.cancel_turn_and_wait(lease.turn_id):
            # ``cancel_turn`` can finalize a restart orphan without an
            # in-memory task, so its normal runtime ``finally`` cannot release
            # the mastery path lease.
            await asyncio.to_thread(
                learning_store.release_path_lease,
                book_id,
                turn_id=lease.turn_id,
            )
        else:
            raise HTTPException(
                status_code=409,
                detail="Active learning turn could not be stopped before changing this path",
            )
        return

    # Compatibility for turns started before explicit path leases existed.
    session_ids = await asyncio.to_thread(learning_store.list_session_ids, book_id)
    if book_id not in session_ids:
        session_ids.append(book_id)
    from deeptutor.services.session import get_session_store

    session_store = get_session_store()
    for session_id in session_ids:
        for turn in await session_store.list_active_turns(session_id):
            if str(turn.get("capability") or "") == "mastery_path":
                if not await turns.cancel_turn_and_wait(turn["id"]):
                    raise HTTPException(
                        status_code=409,
                        detail="Active learning turn could not be stopped before changing this path",
                    )


@asynccontextmanager
async def _exclusive_path_mutation(book_id: str, *, create_unbound_path: bool = True):
    """Cancel the tutor, then exclude a newly racing tutor/API write."""
    from deeptutor.learning.storage import PathLeaseConflictError

    await _cancel_active_learning_turn(book_id)
    store = LearningStore()
    operation_id = f"api-{uuid.uuid4().hex}"
    try:
        await asyncio.to_thread(
            store.acquire_path_lease,
            book_id,
            "__path_api__",
            operation_id,
            bind_session=False,
            create_unbound_path=create_unbound_path,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Mastery topic not found") from exc
    except PathLeaseConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=(
                "Mastery path changed activity while the operation was starting; "
                f"active session: {exc.lease.session_id}"
            ),
        ) from exc
    try:
        yield
    finally:
        await asyncio.to_thread(
            store.release_path_lease,
            book_id,
            turn_id=operation_id,
        )


# ── Request models ───────────────────────────────────────────────────────────


class KnowledgePointInput(BaseModel):
    id: str | None = None
    client_ref: str = ""
    name: str = Field(..., min_length=1, max_length=200)
    type: KnowledgeType = KnowledgeType.CONCEPT
    module_id: str = ""
    prerequisite_ids: list[str] = Field(default_factory=list)
    prerequisite_refs: list[str] = Field(default_factory=list)
    topic_source_ids: list[str] = Field(default_factory=list)
    topic_source_refs: list[str] = Field(default_factory=list)


class ModuleInput(BaseModel):
    id: str | None = None
    name: str = Field(..., min_length=1, max_length=200)
    order: int | None = None
    objective: str = Field(default="", max_length=300)
    pass_threshold: float = 0.7
    knowledge_points: list[KnowledgePointInput] = Field(default_factory=list)


class InitModulesRequest(BaseModel):
    modules: list[ModuleInput]


class RenamePathRequest(BaseModel):
    """An empty name is a valid request: it restores the derived display name."""

    name: str = ""


class ReviewSettingsRequest(BaseModel):
    """A per-path recall target; higher values schedule shorter intervals."""

    desired_retention: float = Field(..., ge=0.7, le=0.99, allow_inf_nan=False)


class ScoreTargetRequest(BaseModel):
    """Exam goal used for the stop rule; it never lowers the mastery gate."""

    target_score: float = Field(..., ge=0.0, le=150.0, allow_inf_nan=False)
    score_buffer: float = Field(default=10.0, ge=0.0, le=50.0, allow_inf_nan=False)
    exam_weights: dict[str, float] = Field(default_factory=dict)
    required_depth: dict[str, str] = Field(default_factory=dict)


class ChapterImport(BaseModel):
    title: str
    knowledge_points: list[str] = []


class ImportFromBookRequest(BaseModel):
    chapters: list[ChapterImport]


class TopicSourceRequest(BaseModel):
    id: str = ""
    client_ref: str = ""
    kind: TopicSourceKind
    source_id: str = ""
    label: str = Field(..., min_length=1)
    excerpt: str = Field(default="", max_length=8_000)
    available: bool = True
    metadata: dict = Field(default_factory=dict)

    @field_validator("label")
    @classmethod
    def _short_enough_for_a_name(cls, label: str) -> str:
        """A question of the question bank goes by its text, which can be a page long."""
        label = " ".join(label.split())
        return label if len(label) <= _MAX_SOURCE_LABEL else label[: _MAX_SOURCE_LABEL - 1] + "…"


class GenerateTopicDraftRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    goal: str = Field(..., min_length=1, max_length=2_000)
    sources: list[TopicSourceRequest] = Field(default_factory=list, max_length=MAX_TOPIC_SOURCES)
    #: Documents a previous draft left out. Sent when the learner asks for
    #: them to be covered, so the regeneration is told what was missed rather
    #: than being asked the same question and expected to answer differently.
    must_cover: list[str] = Field(default_factory=list, max_length=40)


class ConfirmTopicRequest(GenerateTopicDraftRequest):
    # The learner states a goal and picks materials; naming is not one more
    # box to fill before they can start. An empty name is derived from the
    # goal below, and stays renameable afterwards.
    name: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=500)
    emoji: str = Field(default="🧭", max_length=16)
    # Optional: a mastery goal is created *before* it has an outline, and the
    # outline is then designed with the tutor in the goal's first session.
    # The region ceiling is the generator's, not a second opinion: a route
    # over a fourteen-document library legitimately has more than eight, and
    # this used to reject the very draft the server had just produced.
    modules: list[ModuleInput] = Field(default_factory=list, max_length=MAX_MODULE_LIMIT)


class EditTopicMapRequest(BaseModel):
    expected_revision: int | None = Field(default=None, ge=0)
    modules: list[ModuleInput] = Field(..., min_length=1, max_length=MAX_MODULE_LIMIT)


class ChangeTopicSourcesRequest(BaseModel):
    add: list[TopicSourceRequest] = Field(default_factory=list, max_length=MAX_TOPIC_SOURCES)
    remove: list[str] = Field(default_factory=list, max_length=MAX_TOPIC_SOURCES)


class MaterialProgressRequest(BaseModel):
    sources: list[TopicSourceRequest] = Field(..., min_length=1, max_length=MAX_TOPIC_SOURCES)
    #: Read them to their end. Without it, a scanned textbook is only looked at,
    #: to tell the learner who is still choosing how long it will take.
    whole: bool = False
    #: The goal that has them, or what a book from them is to teach. It decides
    #: which documents of a large base are read.
    path_id: str = ""
    goal: str = ""


class OpenSourceRequest(BaseModel):
    #: Which document of a knowledge base, as a knowledge point names it.
    name: str = Field(default="", max_length=2048)


class LearnerOverrideRequest(BaseModel):
    mastered: bool
    note: str = Field(default="", max_length=500)


def _topic_sources(items: list[TopicSourceRequest]) -> list[TopicSource]:
    return [
        TopicSource(
            id=item.id.strip() or f"source_{uuid.uuid4().hex}",
            kind=item.kind,
            source_id=item.source_id.strip()[:300],
            label=item.label.strip(),
            excerpt=item.excerpt.strip(),
            position=index,
            available=item.available,
            metadata=dict(item.metadata),
        )
        for index, item in enumerate(items)
    ]


def _topic_source_aliases(
    items: list[TopicSourceRequest], sources: list[TopicSource]
) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for item, source in zip(items, sources, strict=True):
        alias = item.client_ref.strip()
        if alias:
            if alias in aliases and aliases[alias] != source.id:
                raise ObjectiveRelationError(f"Source reference {alias!r} is ambiguous")
            aliases[alias] = source.id
    return aliases


def _module_payloads(modules: list[ModuleInput]) -> list[dict]:
    return [module.model_dump(mode="json") for module in modules]


def _relation_refs(
    inputs: list[ModuleInput], modules: list[LearningModule]
) -> dict[str, RelationRefs]:
    refs: dict[str, RelationRefs] = {}
    for input_module, module in zip(inputs, modules, strict=True):
        for input_point, point in zip(
            input_module.knowledge_points, module.knowledge_points, strict=True
        ):
            refs[point.id] = RelationRefs(
                client_ref=input_point.client_ref.strip(),
                prerequisite_refs=normalize_refs(
                    [*input_point.prerequisite_refs, *input_point.prerequisite_ids],
                    label="prerequisite",
                ),
                topic_source_refs=normalize_refs(
                    [*input_point.topic_source_refs, *input_point.topic_source_ids],
                    label="topic source",
                ),
            )
    return refs


def _review_queue(progress, *, now: float | None = None) -> list[dict]:
    from deeptutor.learning.scheduler import SpacedRepetitionScheduler, review_sort_key

    moment = time.time() if now is None else now
    scheduler = SpacedRepetitionScheduler()
    names = {kp.id: kp.name for module in progress.modules for kp in module.knowledge_points}
    projection = progress.score_projection()
    def keep(task) -> bool:
        failure = bool(
            task.state.consecutive_wrong
            or any(
                error.knowledge_point_id == task.knowledge_point_id
                and error.status in ("active", "retrying")
                for error in progress.error_records
            )
        )
        if projection["required_depth"].get(task.knowledge_point_id) == "awareness":
            return failure
        if not projection["target_reached"]:
            return True
        return failure
    return [
        {
            "id": task.id,
            "knowledge_point_id": task.knowledge_point_id,
            "knowledge_point_name": names.get(task.knowledge_point_id, ""),
            "knowledge_type": task.knowledge_type.value,
            "due_at": task.due_at,
            "priority": task.priority,
            "due": scheduler.is_due(task, now=moment),
            "forgetting_risk": round(task.forgetting_risk, 3),
            "reason": task.reason,
            "evidence_source": task.evidence_source,
            "evidence_id": task.evidence_id,
            "stability": round(task.state.stability, 3),
            "retrievability": round(scheduler.retrievability(task.state, now=moment), 3),
            "desired_retention": task.state.desired_retention,
            "lapse_count": task.state.lapse_count,
            "recent_failure": bool(
                task.state.consecutive_wrong
                or any(
                    error.knowledge_point_id == task.knowledge_point_id
                    and error.status in ("active", "retrying")
                    for error in progress.error_records
                )
            ),
        }
        for task in sorted(
            progress.review_queue, key=lambda item: review_sort_key(item, now=moment)
        )
        if keep(task)
    ]


def _read_projection(progress, *, now: float | None = None):
    """Build a fresh queue for reads without persisting hydration or time drift."""
    from deeptutor.learning.scheduler import SpacedRepetitionScheduler

    projected = progress.model_copy(deep=True)
    moment = time.time() if now is None else now
    projected.review_queue = SpacedRepetitionScheduler().build_review_queue(projected, now=moment)
    return projected


def _next_step_payload(store: LearningStore, path_id: str, progress) -> dict:
    interaction = (
        store.get_active_interaction(path_id) if progress.pending_question is not None else None
    )
    return _next_step_from_interaction(progress, interaction)


def _next_step_from_interaction(
    progress: LearningProgress,
    interaction: MasteryInteraction | None,
) -> dict:
    return next_step(
        progress,
        pending_session_id=interaction.session_id if interaction is not None else "",
    ).to_dict()


def _topic_payload_from_snapshot(
    progress: LearningProgress,
    topic: MasteryTopic,
    session_count: int,
    active_interaction: MasteryInteraction | None,
    mode: str = "study",
) -> dict:
    path_id = progress.book_id
    moment = time.time()
    projected = _read_projection(progress, now=moment)
    return {
        "path_id": path_id,
        "name": learning_policy.path_display_name(progress),
        "metadata": topic.metadata.model_dump(mode="json"),
        "sources": [source.model_dump(mode="json") for source in topic.sources],
        "path_revision": progress.version,
        "next": next_step(
            projected,
            mode=mode,
            now=moment,
            pending_session_id=active_interaction.session_id if active_interaction else "",
        ).to_dict(),
        "map": learning_policy.map_summary(projected, now=moment),
        "control": build_state(projected, mode=mode).to_dict(),
        "module_summary": build_module_summary(projected),
        "score_projection": projected.score_projection(),
        "reviews": _review_queue(projected, now=moment),
        "review_settings": {
            "desired_retention": progress.desired_retention,
            "scope": "path",
        },
        # Who this goal is for. Null until intake has happened, which is also
        # what the dashboard renders as "not asked yet".
        "learner_profile": (
            progress.learner_profile.model_dump(mode="json")
            if progress.learner_profile is not None and not progress.learner_profile.is_empty()
            else None
        ),
        "session_count": session_count,
        "updated_at": progress.updated_at,
    }


def _open_question_card(progress: LearningProgress, question: PendingQuestion) -> dict:
    """The whole card of the open question, without its answer key (ADR 0038)."""
    from deeptutor.learning.pending import public_pending_question
    from deeptutor.learning.question_card import attempt_number, build_question_card

    objective, _, _ = learning_policy.find_knowledge_point(progress, question.knowledge_point_id)
    card = build_question_card(
        question,
        objective_name=objective.name if objective is not None else "",
        attempt=attempt_number(progress, question.knowledge_point_id),
        lead_in=question.lead_in,
        teaching_text=question.teaching_text,
        source_footer=question.source_footer,
    )
    return {**card, **public_pending_question(question).to_dict()}


def _topic_payload(store: LearningStore, path_id: str, mode: str = "study") -> dict:
    from deeptutor.learning.pending import answer_key_is_elsewhere

    progress = store.load(path_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    topic = store.get_topic(path_id, progress=progress)
    if topic is None:  # pragma: no cover - a loaded path always synthesizes metadata
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    active_interaction = (
        store.get_active_interaction(path_id) if progress.pending_question is not None else None
    )
    payload = _topic_payload_from_snapshot(
        progress,
        topic,
        len(store.list_session_ids(path_id)),
        active_interaction,
        mode,
    )
    if (
        active_interaction is not None
        and "pending_question" not in payload
        and payload.get("next", {}).get("action") == "answer_pending"
    ):
        payload["pending_question"] = _open_question_card(progress, active_interaction.question)
        # Reviews ask choice questions. An open one of another kind usually
        # belongs to the lesson and stays answerable while its learner looks at
        # the reviews. Only a card without an answer of its own cannot be graded.
        if (
            mode == "review"
            and str(payload["pending_question"].get("question_type") or "") != "choice"
            and answer_key_is_elsewhere(active_interaction.question.expected_answer)
        ):
            payload["pending_question"]["invalid_reason"] = (
                "legacy_non_choice_review_card"
            )
    return payload


# ── Endpoints ────────────────────────────────────────────────────────────────


@router.get("/topics")
async def list_topics():
    store = LearningStore()
    topics = await asyncio.to_thread(
        lambda: [
            _topic_payload_from_snapshot(*snapshot)
            for snapshot in store.list_topic_snapshots(status="active")
        ]
    )
    return {"topics": topics}


@router.get("/topics/index")
async def list_topic_index():
    """Just enough to *name* a topic: id, title, emoji.

    The sidebar groups study conversations under their topic, and it refreshes
    on every stream end. ``/topics`` answers with each path's whole knowledge
    map, review queue and source excerpts — kilobytes per topic, none of which
    a group header renders. This is the same walk with the payload cut to what
    a label needs.

    Declared above ``/topics/{path_id}``: that route matches any single
    segment, so a literal path below it would never be reached.
    """
    store = LearningStore()
    return {
        "topics": await asyncio.to_thread(
            lambda: [
                {
                    "path_id": progress.book_id,
                    "name": learning_policy.path_display_name(progress),
                    "emoji": topic.metadata.emoji,
                }
                for progress, topic, _session_count, _interaction in store.list_topic_snapshots(
                    status="active"
                )
            ]
        )
    }


@router.get("/reading/records", response_model=ReadingLearningRecords)
async def list_reading_learning_records() -> ReadingLearningRecords:
    """Reading progress and extension activity for the current account."""

    store = LearningStore()
    return await asyncio.to_thread(store.list_reading_records)


@router.post("/topics/draft")
async def generate_topic_route(body: GenerateTopicDraftRequest):
    from deeptutor.learning.topic_generation import TopicGenerationError, generate_topic_draft

    try:
        return await generate_topic_draft(
            name=body.name,
            goal=body.goal,
            sources=_topic_sources(body.sources),
            language=get_response_language(),
            must_cover=body.must_cover,
        )
    except TopicGenerationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


#: Longest provisional name derived from a goal. A goal is a paragraph; a name
#: has to fit on a card.
_PROVISIONAL_NAME_CHARS = 32


def _provisional_name(goal: str) -> str:
    """A card-sized name for a goal the learner did not name themselves.

    The goal's own opening clause, because that is the sentence they wrote and
    the one they will recognise in a list. Anything is better than the storage
    id, which is what an unnamed path displayed before goals could be created
    without an outline to borrow a module name from.
    """
    head = re.split(r"[\n\u3002.!?\uff01\uff1f;\uff1b]", str(goal or "").strip(), maxsplit=1)[0].strip()
    if not head:
        return ""
    if len(head) <= _PROVISIONAL_NAME_CHARS:
        return head
    return head[:_PROVISIONAL_NAME_CHARS].rstrip() + "…"


@router.post("/topics")
async def create_topic(body: ConfirmTopicRequest):
    from deeptutor.learning.topic_generation import (
        TopicGenerationError,
        materialize_modules,
    )

    path_id = f"topic_{uuid.uuid4().hex}"
    modules = []
    if body.modules:
        try:
            modules = materialize_modules(
                path_id,
                _module_payloads(body.modules),
                strict=True,
                module_limit=MAX_MODULE_LIMIT,
            )
        except TopicGenerationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    sources = _topic_sources(body.sources)
    source_aliases = _topic_source_aliases(body.sources, sources)
    store = LearningStore()
    metadata = TopicMetadata(
        path_id=path_id,
        goal=body.goal.strip(),
        description=body.description.strip(),
        emoji=body.emoji.strip() or "🧭",
        map_seed=store._default_map_seed(path_id),
    )
    # The first session asks for the text. By then a good part of it is there.
    await begin_reading(sources, goal=body.goal.strip() or body.name.strip())
    # A name is a different object from a goal: the goal is the sentence they
    # wrote, the name is the label they will recognise in a list months later.
    # The task model writes it; the truncated goal stands in when it cannot.
    resolved_name = body.name.strip()
    if not resolved_name:
        from deeptutor.learning.topic_naming import suggest_topic_name

        resolved_name = await suggest_topic_name(
            body.goal,
            source_labels=[source.label for source in sources],
        ) or _provisional_name(body.goal)
    service = LearningService(store)
    try:
        progress = await asyncio.to_thread(
            service.create_topic,
            path_id,
            name=resolved_name,
            modules=modules,
            metadata=metadata,
            sources=sources,
            relation_refs=_relation_refs(body.modules, modules),
            source_aliases=source_aliases,
        )
    except ObjectiveRelationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    payload = await asyncio.to_thread(_topic_payload, store, path_id)
    payload["path_revision"] = progress.version
    return payload


@router.get("/state")
async def get_mastery_state(
    path_id: str,
    mode: str = "study",
    summary_ack: bool = False,
):
    """Read-only control-plane snapshot. No tools, no model, no writes."""
    _validate_book_id(path_id)
    progress = await asyncio.to_thread(LearningStore().load, path_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery path not found")
    return build_state(
        progress,
        mode="review" if mode == "review" else "study",
        summary_ack=bool(summary_ack),
    ).to_dict()


@router.get("/topics/{path_id}")
async def get_topic(path_id: str, mode: str = "study"):
    _validate_book_id(path_id)
    mode = "review" if mode == "review" else "study"
    return await asyncio.to_thread(_topic_payload, LearningStore(), path_id, mode)


@router.get("/topics/{path_id}/review-settings")
async def get_review_settings(path_id: str):
    _validate_book_id(path_id)
    progress = await asyncio.to_thread(LearningStore().load, path_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    return {"desired_retention": progress.desired_retention, "scope": "path"}


@router.put("/topics/{path_id}/review-settings")
async def update_review_settings(path_id: str, body: ReviewSettingsRequest):
    _validate_book_id(path_id)

    def update(tx):
        from deeptutor.learning.scheduler import SpacedRepetitionScheduler

        if tx.progress.desired_retention == body.desired_retention and all(
            state.desired_retention == body.desired_retention
            for state in tx.progress.repetition_states.values()
        ):
            return
        SpacedRepetitionScheduler().set_desired_retention(tx.progress, body.desired_retention)
        tx.touch()
        tx.emit(
            "review.settings_changed",
            {"desired_retention": tx.progress.desired_retention},
        )

    try:
        await asyncio.to_thread(LearningStore().mutate, path_id, update)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Mastery topic not found") from exc
    return await asyncio.to_thread(_topic_payload, LearningStore(), path_id)


@router.patch("/topics/{path_id}/sources")
async def change_topic_sources(path_id: str, body: ChangeTopicSourcesRequest):
    """Give a goal other materials after it was created.

    The tutor reads the list at the start of every turn. An answer that is being
    written goes on; the next one has the new materials.
    """
    _validate_book_id(path_id)
    added = _topic_sources(body.add)
    before = await asyncio.to_thread(chosen_for, path_id, LearningStore())
    try:
        await asyncio.to_thread(
            LearningService(LearningStore()).change_topic_sources,
            path_id,
            add=added,
            remove=body.remove,
            limit=MAX_TOPIC_SOURCES,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Mastery topic not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if body.remove:
        await end_unneeded_reading(before)
    chosen = await asyncio.to_thread(chosen_for, path_id, LearningStore())
    await begin_reading(chosen.sources, goal=chosen.goal or chosen.name, taught=chosen.taught)
    return await asyncio.to_thread(_topic_payload, LearningStore(), path_id)


@router.post("/topics/{path_id}/sources/{source_id}/open")
async def open_topic_source(
    path_id: str, source_id: str, body: OpenSourceRequest | None = None
) -> dict:
    """The file of a material, as something the file preview can show."""
    _validate_book_id(path_id)
    chosen = await asyncio.to_thread(chosen_for, path_id, LearningStore())
    files = await asyncio.to_thread(chosen.files)
    documents = [row for found in files for row in found.documents if row.id == source_id]
    if not documents:
        raise HTTPException(status_code=404, detail="Material not found")
    try:
        document = _named(documents, body.name if body else "")
        return {"item": await asyncio.to_thread(present_original, document)}
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail={"code": failure_code(str(exc))}) from exc


def _named(documents: list[TopicSource], name: str) -> TopicSource:
    """The one of a knowledge base that a knowledge point names; a file is its only one."""
    name = " ".join(name.split())
    for document in documents:
        in_base = document.metadata.get("kb_name")
        if not in_base or name in ("", " ".join(document.label.split())):
            return document
    raise ValueError("workspace_document_gone")


@router.post("/materials/progress")
async def material_progress(body: MaterialProgressRequest) -> dict:
    """How far the files among some materials have been read.

    Asking begins the reading, behind the request. Materials that are not files
    (a notebook, a conversation) have nothing to wait for and count as ready.
    """
    chosen = Chosen()
    if body.path_id:
        _validate_book_id(body.path_id)
        chosen = await asyncio.to_thread(chosen_for, body.path_id, LearningStore())
    rows = await materials_progress(
        _topic_sources(body.sources),
        whole=body.whole,
        goal=body.goal or chosen.goal or chosen.name,
        taught=chosen.taught,
    )
    return {"materials": [asdict(row) for row in rows]}


@router.put("/topics/{path_id}/map")
async def edit_topic_map(path_id: str, body: EditTopicMapRequest):
    _validate_book_id(path_id)
    from deeptutor.learning.topic_generation import (
        TopicGenerationError,
        materialize_modules,
    )

    store = LearningStore()
    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    conflict = (
        "This learning path has changed. Reopen the editor to apply your changes "
        "to the latest outline."
    )
    if body.expected_revision is not None and body.expected_revision != progress.version:
        raise HTTPException(status_code=409, detail=conflict)
    existing_module_ids = {module.id for module in progress.modules}
    existing_objectives = {
        point.id: point for module in progress.modules for point in module.knowledge_points
    }
    try:
        modules = materialize_modules(
            path_id,
            _module_payloads(body.modules),
            strict=True,
            existing_module_ids=existing_module_ids,
            existing_objective_ids=set(existing_objectives),
            existing_objective_counts={
                module.id: len(module.knowledge_points) for module in progress.modules
            },
            module_limit=MAX_MODULE_LIMIT,
        )
    except TopicGenerationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    for module in modules:
        for point in module.knowledge_points:
            if before := existing_objectives.get(point.id):
                # The editor does not show these, so it cannot have changed them.
                point.places = before.places
                point.required_visual_tasks = before.required_visual_tasks

    async with _exclusive_path_mutation(path_id, create_unbound_path=False):
        try:
            await asyncio.to_thread(
                LearningService(store).replace_modules_for_path,
                path_id,
                modules,
                event_type="topic.map_edited",
                expected_revision=progress.version,
                relation_refs=_relation_refs(body.modules, modules),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Mastery topic not found") from exc
        except LearningConflictError as exc:
            raise HTTPException(status_code=409, detail=conflict) from exc
        except ObjectiveRelationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await asyncio.to_thread(_topic_payload, LearningStore(), path_id)


@router.post("/topics/{path_id}/objectives/{kp_id}/override")
async def set_learner_override(
    path_id: str,
    kp_id: str,
    body: LearnerOverrideRequest,
):
    _validate_book_id(path_id)
    async with _exclusive_path_mutation(path_id):
        try:
            progress = await asyncio.to_thread(
                LearningService(LearningStore()).set_learner_mastery_override,
                path_id,
                kp_id,
                mastered=body.mastered,
                note=body.note,
            )
        except Exception as exc:
            from deeptutor.learning.service import MasteryInteractionError

            if isinstance(exc, MasteryInteractionError):
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            raise
    return {
        "status": "ok",
        "path_revision": progress.version,
        "map": learning_policy.map_summary(progress),
    }


@router.get("/topics/{path_id}/sessions")
async def list_topic_sessions(path_id: str):
    _validate_book_id(path_id)
    learning_store = LearningStore()
    if not await asyncio.to_thread(learning_store.exists, path_id):
        raise HTTPException(status_code=404, detail="Mastery topic not found")
    # The same walk chat's navigation tools use (``learning.navigation``), so
    # the atlas screen and a hand-off card can never disagree about which
    # conversations a topic has.
    from deeptutor.learning.navigation import topic_sessions

    return {
        "path_id": path_id,
        "sessions": await topic_sessions(path_id, store=learning_store),
    }


class SetSessionModeRequest(BaseModel):
    mode: str = Field(..., max_length=32)


class SetSessionContextRequest(BaseModel):
    objective_id: str = Field(default="", max_length=200)
    objective_name: str = Field(default="", max_length=500)
    kind: str = Field(default="study", max_length=32)
    created_reason: str = Field(default="opening", max_length=64)


@router.put("/topics/{path_id}/sessions/{session_id}/mode")
async def set_session_mode(path_id: str, session_id: str, body: SetSessionModeRequest):
    """Change what a conversation is doing, from the learner's own buttons.

    The same move the tutor makes with ``mastery_mode``, through the same
    admission rule — so pressing "Study" on a goal with no outline is refused
    with the sentence the tutor would have said, rather than silently putting
    the conversation somewhere its tools will then refuse to work.
    """
    from deeptutor.capabilities.mastery.mode import MODES, admission_error, normalize_mode

    _validate_book_id(path_id)
    requested = str(body.mode or "").strip().lower()
    if requested not in MODES:
        raise HTTPException(
            status_code=422,
            detail=f"mode must be one of: {', '.join(MODES)}",
        )

    from deeptutor.services.session import get_session_store

    session_store = get_session_store()
    session = await session_store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    # DeepSteam: the topic and the conversation may have changed since
    # the header was rendered. Match the turn admission membership check.
    store = LearningStore()
    bound = await asyncio.to_thread(store.path_id_for_session, session_id)
    expected = bound or (session.get("preferences") or {}).get("mastery_path_id")
    if expected and expected != path_id:
        from deeptutor.learning.navigation import can_resume_pending_session

        if not await asyncio.to_thread(
            can_resume_pending_session, store, path_id, session_id, bound,
            str((session.get("preferences") or {}).get("mastery_path_id") or ""),
        ):
            raise HTTPException(status_code=409, detail="This conversation moved to another topic. Reopen it to change modes.")
    progress = await asyncio.to_thread(store.load, path_id)
    has_outline = progress is not None and any(
        module.knowledge_points for module in progress.modules
    )
    refusal = admission_error(requested, has_outline=has_outline)
    if refusal:
        if str(get_response_language(default="en")).lower().startswith("zh"):
            refusal = "请先在「大纲」模式下确定至少一个知识点，再切换到「学习」。"
        raise HTTPException(status_code=409, detail=refusal)
    if await session_store.get_active_turn(session_id):
        raise HTTPException(status_code=409, detail=(
            "请等本轮回复结束或先停止回复，再切换模式。"
            if str(get_response_language(default="en")).lower().startswith("zh")
            else "Wait for this response to finish or stop it before switching modes."
        ))
    from deeptutor.capabilities.mastery.binding import change_mode

    await change_mode(session_id, path_id, requested, store)
    return {"session_id": session_id, "mode": normalize_mode(requested)}


def _study_session_title(progress: LearningProgress | None, kind: str, objective: str) -> str:
    """The sidebar name of a study conversation.

    Every goal starts with an outline and a diagnostic. Named after the step,
    the sidebar filled with conversations called the same, so those two carry
    the goal's name.
    """
    goal = learning_policy.path_display_name(progress) if progress is not None else ""
    if kind == "outline" and goal:
        chinese = str(get_response_language(default="en")).lower().startswith("zh")
        return f"{'大纲' if chinese else 'Outline'} · {goal}"[:100]
    return (objective or goal)[:100]


@router.put("/topics/{path_id}/sessions/{session_id}/context")
async def set_session_context(path_id: str, session_id: str, body: SetSessionContextRequest):
    """Attach the goal/objective/kind that made this conversation.

    Stored in session preferences so old databases need no schema migration.
    The title is only upgraded while it is still the generic default.
    """
    _validate_book_id(path_id)
    from deeptutor.services.session import get_session_store

    session_store = get_session_store()
    session = await session_store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    objective_id = body.objective_id.strip()
    objective_name = body.objective_name.strip()
    kind = body.kind.strip().lower() or "study"
    if kind == "study" and objective_id:
        progress = LearningStore().load(path_id)
        if progress is not None:
            probe = progress.model_copy(deep=True)
            probe.pending_question = None
            probe.review_queue = []
            next_kp = next_step(probe)
            target, _, _ = learning_policy.find_knowledge_point(progress, objective_id)
            if build_state(progress).state_id == "diagnostic":
                # It goes through several objectives, and is about the goal.
                objective_id = objective_name = ""
            elif (
                target is not None
                and next_kp is not None
                and target.id != next_kp.knowledge_point_id
                and not learning_policy.is_mastered(progress, target)
            ):
                objective_id = next_kp.knowledge_point_id
                objective_name = next_kp.knowledge_point_name
    preferences = {
        "mastery_goal_id": path_id,
        "mastery_kind": kind,
        "mastery_objective_id": objective_id,
        "mastery_group_id": f"{path_id}:{objective_id}" if objective_id else path_id,
        "mastery_created_reason": body.created_reason.strip() or "opening",
    }
    await session_store.update_session_preferences(session_id, preferences)
    current_title = str(session.get("title") or "").strip()
    title = _study_session_title(
        LearningStore().load(path_id), kind, objective_name if objective_id else ""
    )
    if title and current_title.casefold() in {"new conversation", "新对话", ""}:
        await session_store.update_session_title(session_id, title)
    return {"session_id": session_id, **preferences, "title": title or current_title}


@router.get("/topics/{path_id}/ask-hint")
async def get_topic_ask_hint(path_id: str, session_id: str = ""):
    """One question the learner could ask here, for the composer placeholder.

    Written by the task model, never blocking: an empty ``hint`` means the
    composer keeps the static placeholder it has always had.
    """
    _validate_book_id(path_id)
    from deeptutor.services.mastery_hints import get_ask_hint

    return await get_ask_hint(path_id, session_id)


@ws_router.websocket("/mastery-paths")
async def mastery_topic_websocket(ws: WebSocket) -> None:
    """Subscribe to one living topic with durable revision replay."""

    from deeptutor.api.routers.auth import ws_auth_failed, ws_require_auth
    from deeptutor.learning.event_hub import mastery_topic_event_hub
    from deeptutor.multi_user.context import reset_current_user

    user_token = await ws_require_auth(ws)
    if user_token is ws_auth_failed:
        return
    await ws.accept()
    send_lock = asyncio.Lock()
    subscription = None
    forward_task: asyncio.Task | None = None
    cursor = 0

    async def send(payload: dict) -> None:
        async with send_lock:
            await ws.send_json(payload)

    async def stop_forwarding() -> None:
        nonlocal subscription, forward_task
        if subscription is not None:
            subscription.close()
            subscription = None
        if forward_task is not None:
            forward_task.cancel()
            with suppress(asyncio.CancelledError):
                await forward_task
            forward_task = None

    async def forward(path_id: str, store: LearningStore) -> None:
        nonlocal cursor
        assert subscription is not None
        while True:
            signal = await subscription.get()
            events = await asyncio.to_thread(
                store.list_events,
                path_id,
                after_revision=cursor,
            )
            if events:
                cursor = max(cursor, max(event.revision for event in events))
            elif signal.revision <= cursor and signal.reason not in _SCREEN_ONLY_SIGNALS:
                continue
            cursor = max(cursor, signal.revision)
            await send(
                {
                    "type": "topic_event",
                    "path_id": path_id,
                    "revision": cursor,
                    "reason": signal.reason,
                    "sequence": signal.sequence,
                    "events": [event.model_dump(mode="json") for event in events],
                }
            )

    try:
        while True:
            try:
                message = await ws.receive_json()
            except WebSocketDisconnect:
                break
            message_type = str(message.get("type") or "").strip()
            if message_type != "subscribe":
                await send({"type": "error", "content": "Expected a subscribe message"})
                continue
            path_id = str(message.get("path_id") or "").strip()
            try:
                _validate_book_id(path_id)
            except HTTPException:
                await send({"type": "error", "content": "Invalid path_id"})
                continue
            store = LearningStore()
            if not await asyncio.to_thread(store.exists, path_id):
                await send({"type": "error", "content": "Mastery topic not found"})
                continue

            await stop_forwarding()
            requested_cursor = max(0, int(message.get("after_revision") or 0))
            progress = await asyncio.to_thread(store.load, path_id)
            current_revision = int(progress.version if progress else 0)
            # A stale browser cache must not be able to pin the subscription
            # beyond the server's durable head and suppress future updates.
            cursor = min(requested_cursor, current_revision)
            # Register before replay. A concurrent commit is therefore either
            # present in this DB tail, queued on the subscription, or both;
            # the cursor in ``forward`` removes the harmless overlap.
            subscription = mastery_topic_event_hub.subscribe(
                path_id,
                scope=store.event_scope,
            )
            events = await asyncio.to_thread(
                store.list_events,
                path_id,
                after_revision=cursor,
            )
            if events:
                cursor = max(cursor, max(event.revision for event in events))
            cursor = max(cursor, current_revision)
            await send(
                {
                    "type": "subscribed",
                    "path_id": path_id,
                    "revision": cursor,
                    "events": [event.model_dump(mode="json") for event in events],
                }
            )
            forward_task = asyncio.create_task(forward(path_id, store))
    finally:
        await stop_forwarding()
        reset_current_user(user_token)


@router.get("/token-ab-stats")
async def token_ab_stats():
    from deeptutor.learning.token_ab import stats

    return stats()


@router.get("/progress")
async def list_all_progress():
    service = get_learning_service()
    return await asyncio.to_thread(service.list_progress)


@router.get("/progress/{book_id}")
async def get_progress(book_id: str):
    _validate_book_id(book_id)
    service = get_learning_service()
    progress = await asyncio.to_thread(service.store.load, book_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery progress not found")
    payload = progress.model_dump(mode="json")
    payload["score_projection"] = progress.score_projection()
    if progress.pending_question is not None:
        from deeptutor.learning.pending import public_pending_question

        payload["pending_question"] = public_pending_question(progress.pending_question).to_dict()
    return payload


@router.put("/progress/{book_id}/score-target")
async def update_score_target(book_id: str, body: ScoreTargetRequest):
    """Set the exam goal and optional per-objective weights/depths."""
    _validate_book_id(book_id)

    def update(tx):
        tx.progress.target_score = body.target_score
        tx.progress.score_buffer = body.score_buffer
        tx.progress.exam_weights = {
            str(key): max(0.0001, float(value))
            for key, value in body.exam_weights.items()
        }
        tx.progress.required_depth = {
            str(key): str(value)
            for key, value in body.required_depth.items()
        }
        tx.touch()

    try:
        await asyncio.to_thread(LearningStore().mutate, book_id, update)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Mastery progress not found") from exc
    progress = await asyncio.to_thread(LearningStore().load, book_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Mastery progress not found")
    return progress.score_projection()


@router.get("/progress/{book_id}/map")
async def get_progress_map(book_id: str):
    """The dashboard view of a path: the gate-decided next step plus a map of
    every objective's status (new / learning / mastered). The per-type gate
    lives in ``learning.policy`` so the dashboard and the tutor agree."""
    _validate_book_id(book_id)
    service = get_learning_service()
    progress = service.get_or_create(book_id)
    moment = time.time()
    progress = _read_projection(progress, now=moment)
    return {
        "book_id": book_id,
        "name": learning_policy.path_display_name(progress),
        "path_revision": progress.version,
        "next": next_step(progress, now=moment).to_dict(),
        "map": learning_policy.map_summary(progress, now=moment),
        "score_projection": progress.score_projection(),
    }


@router.get("/progress/{book_id}/board")
async def get_progress_board(book_id: str):
    """The visual learning board: every knowledge point as a card, enriched
    with its next review time and a deterministic grid position derived from
    the module order. A read-only projection of the same mastery data the
    tutor and the map view use."""
    _validate_book_id(book_id)
    service = get_learning_service()
    progress = service.get_or_create(book_id)
    moment = time.time()
    progress = _read_projection(progress, now=moment)
    summary = learning_policy.map_summary(progress, now=moment)

    next_review_at = {task.knowledge_point_id: task.due_at for task in progress.review_queue}
    due_ids = {
        task.knowledge_point_id for task in learning_policy.due_reviews(progress, now=moment)
    }
    kp_by_id = {
        kp.id: kp
        for module in progress.modules
        for kp in module.knowledge_points
    }

    cards: list[dict] = []
    modules: list[dict] = []
    for module in summary["modules"]:
        module_cards: list[dict] = []
        for index, kp in enumerate(module["knowledge_points"]):
            card = {
                "id": kp["id"],
                "name": kp["name"],
                "type": kp["type"],
                "module_id": module["id"],
                "module_name": module["name"],
                "status": kp["status"],
                "mastery_level": kp["mastery"],
                "threshold": learning_policy.gate_threshold(kp_by_id[kp["id"]].type)
                if kp["id"] in kp_by_id
                else 0.0,
                "gate": learning_policy.gate_kind(kp_by_id[kp["id"]])
                if kp["id"] in kp_by_id
                else "",
                "current_step": (
                    "review_due"
                    if kp["id"] in due_ids
                    else "review"
                    if kp["status"] == "mastered"
                    else "study"
                    if kp["status"] == "learning"
                    else "learn"
                ),
                "next_review_at": next_review_at.get(kp["id"]),
                "position": {"column": module["order"], "row": index},
            }
            cards.append(card)
            module_cards.append(card)
        modules.append(
            {
                "id": module["id"],
                "name": module["name"],
                "order": module["order"],
                "mastered": module["mastered"],
                "total": module["total"],
                "cards": module_cards,
            }
        )

    return {
        "book_id": book_id,
        "name": summary["name"],
        "path_revision": progress.version,
        "cards": cards,
        "modules": modules,
    }


@router.get("/progress/{book_id}/objectives/{kp_id}")
async def get_objective_report(book_id: str, kp_id: str):
    """The evidence behind one objective: attempts, schedule, errors, prompts.

    ``policy.objective_report`` is pure over the aggregate, so the questions
    themselves — which live in the durable interaction log, not the aggregate —
    are joined on here, redacted of their answer keys.
    """
    _validate_book_id(book_id)
    store = LearningStore()
    progress, evidence, evidence_count = await asyncio.to_thread(
        store.load_with_learning_evidence, book_id, kp_id, limit=20
    )
    if progress is None:
        raise HTTPException(status_code=404, detail="Progress not found")
    moment = time.time()
    progress = _read_projection(progress, now=moment)
    report = learning_policy.objective_report(progress, kp_id, now=moment)
    if report is None:
        raise HTTPException(status_code=404, detail="Objective not found")

    from deeptutor.learning.pending import public_pending_question

    interactions = await asyncio.to_thread(store.list_interactions, book_id)
    prompts = {
        interaction.interaction_id: public_pending_question(interaction.question).prompt
        for interaction in interactions
    }
    for attempt in report["attempts"]:
        attempt["prompt"] = prompts.get(attempt["question_id"], "")
    report["evidence"] = [item.model_dump(mode="json") for item in evidence]
    report["evidence_count"] = evidence_count
    # A place opens in the material that it belongs to.
    topic = await asyncio.to_thread(store.get_topic, book_id)
    sources = {
        source.id: source.model_dump(mode="json", exclude={"excerpt"})
        for source in (topic.sources if topic else ())
    }
    report["places"] = [
        {**place, "source": sources[place["source_id"]]}
        for place in report["places"]
        if place["source_id"] in sources
    ]
    return {"book_id": book_id, "path_revision": progress.version, "objective": report}


@router.get("/progress/{book_id}/events")
async def get_progress_events(book_id: str, after_revision: int = 0):
    """Ordered, redacted domain events for reconnect and incremental UI sync."""
    _validate_book_id(book_id)
    store = LearningStore()
    progress = await asyncio.to_thread(store.load, book_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Progress not found")
    events = await asyncio.to_thread(
        store.list_events,
        book_id,
        after_revision=max(0, after_revision),
    )
    return {
        "book_id": book_id,
        "events": [event.model_dump(mode="json") for event in events],
    }


@router.get("/progress/{book_id}/sessions")
async def get_progress_sessions(book_id: str):
    """Expose the explicit conversation associations for this path."""
    _validate_book_id(book_id)
    store = LearningStore()
    if not await asyncio.to_thread(store.exists, book_id):
        raise HTTPException(status_code=404, detail="Progress not found")
    session_ids = await asyncio.to_thread(store.list_session_ids, book_id)
    return {"book_id": book_id, "session_ids": session_ids}


@router.post("/progress/{book_id}/init-modules")
async def init_modules(book_id: str, body: InitModulesRequest):
    _validate_book_id(book_id)
    modules = _parse_modules(_module_payloads(body.modules))
    _validate_runnable_modules(modules)
    async with _exclusive_path_mutation(book_id):
        service = get_learning_service()
        progress = await asyncio.to_thread(service.replace_modules_for_path, book_id, modules)
    return {
        "status": "ok",
        "module_count": len(modules),
        "path_revision": progress.version,
    }


@router.post("/progress/{book_id}/import-from-book")
async def import_from_book(book_id: str, body: ImportFromBookRequest):
    _validate_book_id(book_id)
    modules = []
    for i, ch in enumerate(body.chapters):
        kps = [
            KnowledgePoint(
                id=f"{book_id}_ch{i}_kp{j}",
                name=kp_name,
                type=KnowledgeType("concept"),
                module_id=f"{book_id}_ch{i}",
            )
            for j, kp_name in enumerate(ch.knowledge_points)
        ]
        modules.append(
            LearningModule(
                id=f"{book_id}_ch{i}",
                name=ch.title or f"Chapter {i + 1}",
                order=i,
                pass_threshold=0.7,
                knowledge_points=kps,
            )
        )
    _validate_runnable_modules(modules)
    async with _exclusive_path_mutation(book_id):
        service = get_learning_service()
        progress = await asyncio.to_thread(service.replace_modules_for_path, book_id, modules)
    return {
        "status": "ok",
        "module_count": len(modules),
        "path_revision": progress.version,
    }


@router.patch("/progress/{book_id}")
async def rename_progress(book_id: str, body: RenamePathRequest):
    """Rename a path — the only edit that is the learner's rather than the tutor's.

    One transaction, so it cannot interleave with a tutoring turn's own commit.
    It used to stop that turn: a goal renamed while its outline was being
    designed lost the outline. Emitted as an event so the activity feed records
    who called it what.
    """
    _validate_book_id(book_id)
    store = LearningStore()
    try:
        progress = await asyncio.to_thread(LearningService(store).rename_path, book_id, body.name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Progress not found") from exc
    return {
        "status": "ok",
        "name": learning_policy.path_display_name(progress),
        "path_revision": progress.version,
    }


@router.delete("/progress/{book_id}")
async def delete_progress(book_id: str):
    _validate_book_id(book_id)
    store = LearningStore()
    if not await asyncio.to_thread(store.exists, book_id):
        raise HTTPException(status_code=404, detail="Progress not found")
    async with _exclusive_path_mutation(book_id):
        chosen = await asyncio.to_thread(chosen_for, book_id, store)
        await asyncio.to_thread(store.delete, book_id)
    await end_unneeded_reading(chosen, store)
    return {"status": "ok"}


@router.post("/progress/{book_id}/skip-question")
async def skip_pending_question(book_id: str, mode: str = "study"):
    """Drop an outstanding question the learner can no longer answer.

    The narrow escape hatch for a path stalled on ``answer_pending``; unlike
    ``redo`` it keeps every mastery level and review the learner has earned.
    """
    _validate_book_id(book_id)
    store = LearningStore()
    if not await asyncio.to_thread(store.exists, book_id):
        raise HTTPException(status_code=404, detail="Progress not found")
    async with _exclusive_path_mutation(book_id):
        progress, skipped = await asyncio.to_thread(
            LearningService(store).abandon_active_question,
            book_id,
            review_reset=str(mode or "").strip().lower() == "review",
        )
    return {
        "status": "ok",
        "skipped": skipped,
        "already_skipped": not skipped,
        "path_revision": progress.version,
    }


@router.post("/progress/{book_id}/clear-focus")
async def clear_focus(book_id: str):
    """Clear the pinned objective so "continue" can advance."""
    _validate_book_id(book_id)
    store = LearningStore()
    if not await asyncio.to_thread(store.exists, book_id):
        raise HTTPException(status_code=404, detail="Progress not found")
    async with _exclusive_path_mutation(book_id):
        progress = await asyncio.to_thread(
            LearningService(store).clear_focus, book_id
        )
    return {"status": "ok", "path_revision": progress.version}


@router.post("/progress/{book_id}/module-summary/action")
async def module_summary_action(book_id: str, body: dict):
    """Deterministic close-out actions; never calls a model."""
    from deeptutor.services.session import get_session_store

    action = str(body.get("action") or "").strip()
    module_id = str(body.get("module_id") or "").strip()
    session_id = str(body.get("session_id") or "").strip()
    if action not in {"continue", "review", "done"}:
        raise HTTPException(status_code=400, detail="Unknown module action")
    store = LearningStore()
    progress = await asyncio.to_thread(store.load, book_id)
    if progress is None or not progress.modules:
        raise HTTPException(status_code=404, detail="Progress not found")
    target_id = module_id or progress.current_module_id
    index = next((i for i, m in enumerate(progress.modules) if m.id == target_id), 0)
    module = progress.modules[index]
    next_module = progress.modules[index + 1] if index + 1 < len(progress.modules) else None
    focus_id = ""
    if action == "continue":
        if next_module is None:
            raise HTTPException(status_code=409, detail="Route already complete")
        await asyncio.to_thread(LearningService(store).open_next_module, book_id, module.id)
    elif action == "review":
        _, focus_id = await asyncio.to_thread(
            LearningService(store).review_module, book_id, module.id
        )
    if session_id:
        await get_session_store().update_session_preferences(
            session_id, {"mastery_summary_ack": f"{module.id}:{action}"}
        )
    return {
        "status": "ok",
        "action": action,
        "module_id": module.id,
        "next_module_id": next_module.id if next_module else "",
        "focus_objective_id": focus_id,
        "path_revision": progress.version,
    }


@router.post("/progress/{book_id}/review-focus")
async def set_review_focus(book_id: str, objective_id: str):
    """Pin the next review question to the clicked objective."""
    _validate_book_id(book_id)
    store = LearningStore()
    if not await asyncio.to_thread(store.exists, book_id):
        raise HTTPException(status_code=404, detail="Progress not found")
    async with _exclusive_path_mutation(book_id):
        progress = await asyncio.to_thread(
            LearningService(store).set_review_focus, book_id, objective_id
        )
    return {"status": "ok", "path_revision": progress.version}


@router.post("/progress/{book_id}/redo")
async def redo_progress(book_id: str):
    _validate_book_id(book_id)
    store = LearningStore()
    if not await asyncio.to_thread(store.exists, book_id):
        raise HTTPException(status_code=404, detail="Progress not found")
    async with _exclusive_path_mutation(book_id):
        progress = await asyncio.to_thread(LearningService(store).reset_path, book_id)
    return {"status": "ok", "path_revision": progress.version}


class NotebookRecordInput(BaseModel):
    id: str
    type: str = "note"
    title: str = ""
    output: str = ""


#: Of all notes together, what a route is planned from. It used to be the first
#: 500 characters of each: a route knew how every note begins and nothing else.
_NOTEBOOK_ROUTE_CHARS = 60_000


def _outline_of(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    from deeptutor.learning.document_pieces import overview, text_pieces

    pieces = overview(text_pieces(text), limit=limit, overhead=1)
    return "\n".join(piece["text"].strip() for piece in pieces)


class GenerateFromNotebookRequest(BaseModel):
    notebook_id: str
    records: list[NotebookRecordInput]


class GenerateFromReadingRequest(BaseModel):
    workspace_id: str
    material_ids: list[str] = Field(default_factory=list, max_length=20)


@router.post("/progress/{book_id}/generate-from-notebook")
async def generate_from_notebook(book_id: str, body: GenerateFromNotebookRequest):
    _validate_book_id(book_id)
    if not body.records:
        raise HTTPException(status_code=400, detail="No records provided")

    records = body.records[:20]
    given = shares([len(r.output) for r in records], _NOTEBOOK_ROUTE_CHARS)
    records_data = [
        {
            "type": html.escape(r.type[:50], quote=False),
            "title": html.escape(r.title[:200], quote=False),
            "output": html.escape(_outline_of(r.output, share), quote=False),
        }
        for r, share in zip(records, given, strict=True)
    ]
    records_json = json.dumps(records_data, ensure_ascii=False)
    from deeptutor.services.llm import complete

    language = get_response_language()
    system_prompt, prompt = learning_prompts.notebook_generation_prompts(language, records_json)
    response = await complete(prompt=prompt, system_prompt=system_prompt)
    # LLMs commonly fence/slightly-malform JSON; use the shared fence-stripping
    # repair parser instead of bare json.loads so the common case isn't a 502.
    data = parse_json_response(response, fallback=None)
    if not isinstance(data, dict):
        raise HTTPException(status_code=502, detail="LLM returned invalid JSON")

    modules_raw = data.get("modules", [])
    if not isinstance(modules_raw, list):
        raise HTTPException(
            status_code=502, detail="LLM returned invalid structure: modules is not a list"
        )
    _ALLOWED_KP_TYPES = {"memory", "concept", "procedure", "design"}
    modules = []
    for i, m in enumerate(modules_raw):
        if not isinstance(m, dict) or "name" not in m:
            continue
        fallback_name = learning_prompts.default_module_name(language, i + 1)
        module_name = str(m.get("name") or fallback_name).strip()[:200] or fallback_name
        kps = []
        points = m.get("knowledge_points")
        for j, kp in enumerate(points if isinstance(points, list) else []):
            if not isinstance(kp, dict) or "name" not in kp:
                continue
            kp_name = str(kp["name"]).strip()[:200]
            if len(kp_name) < 2:
                continue
            kp_type = str(kp.get("type", "concept")).strip()
            if kp_type not in _ALLOWED_KP_TYPES:
                kp_type = "concept"
            kps.append(
                KnowledgePoint(
                    id=f"{book_id}_nb{i}_kp{j}",
                    name=kp_name,
                    type=KnowledgeType(kp_type),
                    module_id=f"{book_id}_nb{i}",
                )
            )
        modules.append(
            LearningModule(
                id=f"{book_id}_nb{i}",
                name=module_name,
                order=i,
                pass_threshold=0.7,
                knowledge_points=kps,
            )
        )
    _validate_runnable_modules(modules, status_code=502)
    async with _exclusive_path_mutation(book_id):
        service = get_learning_service()
        progress = await asyncio.to_thread(service.replace_modules_for_path, book_id, modules)
    return {
        "status": "ok",
        "module_count": len(modules),
        "modules": [m.model_dump() for m in modules],
        "path_revision": progress.version,
    }


@router.get("/topics/{path_id}/micro-drill/status")
async def micro_drill_status(path_id: str):
    """Return the live micro-drill queue counts for this path."""
    _validate_book_id(path_id)
    progress = await asyncio.to_thread(LearningStore().load, path_id)
    queue = list(getattr(progress, "micro_drill_queue", []) or [])
    return {
        "covered": sum(1 for row in queue if row.get("covered")),
        "total": len(queue),
        "complete": bool(queue) and all(row.get("covered") for row in queue),
        # The key leaves the server only for a point that was already answered.
        "points": [
            {
                "point_id": str(row.get("point_id") or ""),
                "covered": bool(row.get("covered")),
                "correct": bool(row.get("correct")),
                "answer": str(row.get("answer") or ""),
                "correct_answer": str(row.get("expected_answer") or "")
                if row.get("covered")
                else "",
            }
            for row in queue
        ],
    }


@router.post("/topics/{path_id}/micro-drill/result")
async def submit_micro_drill_result(path_id: str, body: dict):
    """Grade one micro-drill answer without entering the chat turn loop."""
    _validate_book_id(path_id)
    from deeptutor.capabilities.mastery.tools import MasteryMicroDrillResultTool

    answer = str(body.get("answer") or "").strip()
    point_id = str(body.get("point_id") or "").strip()
    kp_id = str(body.get("knowledge_point_id") or "").strip()
    result = await MasteryMicroDrillResultTool().execute(
        _mastery_path_id=path_id,
        knowledge_point_id=kp_id,
        point_id=point_id,
        answer=answer,
    )
    progress = await asyncio.to_thread(LearningStore().load, path_id)
    queue = list(getattr(progress, "micro_drill_queue", []) or [])
    graded = (result.metadata or {}).get("mastery_micro_drill", {})
    return {
        "success": result.success,
        "content": result.content,
        "correct": graded.get("correct"),
        "correct_answer": str(graded.get("correct_answer") or ""),
        "covered": sum(1 for row in queue if row.get("covered")),
        "total": len(queue),
    }


@router.post("/progress/{book_id}/generate-from-reading")
async def generate_from_reading(book_id: str, body: GenerateFromReadingRequest):
    """Create a mastery curriculum from a private reading workspace."""
    from deeptutor.reading.knowledge_capture import mastery_source_records

    try:
        records = await asyncio.to_thread(
            mastery_source_records,
            body.workspace_id,
            material_ids=body.material_ids,
        )
    except Exception as exc:
        from deeptutor.reading import ReadingError

        if isinstance(exc, ReadingError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raise
    return await generate_from_notebook(
        book_id,
        GenerateFromNotebookRequest(
            notebook_id=f"reading:{body.workspace_id}",
            records=[NotebookRecordInput(**record) for record in records],
        ),
    )
