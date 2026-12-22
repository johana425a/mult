"""Contract: the handoff reader and writer use one session preference."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "upstream" / "DeepTutor"))

from deeptutor.capabilities.mastery.binding import (  # noqa: E402
    change_mode,
    remember_review_handoff,
    review_handoff_pending,
)
import deeptutor.services.session as session_service  # noqa: E402
import deeptutor.learning.service as learning_service  # noqa: E402
from deeptutor.capabilities.mastery.tools import (  # noqa: E402
    MasteryExplainTool,
    MasteryMicroDrillResultTool,
    MasteryMicroDrillTool,
    MasteryNoteExplainedTool,
    MasteryPracticeTool,
    MasteryQuizTool,
    _micro_drill_queue,
    _learning_next,
    _next_gate_error,
    _source_revision,
)
from deeptutor.services.session.context_builder import ContextBuilder  # noqa: E402
from deeptutor.learning.models import LearningProgress  # noqa: E402
from deeptutor.learning.models import (  # noqa: E402
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    ReviewTask,
)
from deeptutor.capabilities.mastery.cards import CARD_TOOL_NAMES  # noqa: E402
from deeptutor.tools.mastery_tool import MasteryPracticeTool as RegisteredPracticeTool  # noqa: E402
from deeptutor.tools.builtin_specs import BUILTIN_TOOL_SPEC_BY_NAME  # noqa: E402


class FakeStore:
    def __init__(self) -> None:
        self.preferences: dict = {}
        self.abandoned: list[str] = []

    async def update_session_preferences(self, session_id: str, values: dict) -> bool:
        self.preferences.update(values)
        return True

    async def get_session(self, session_id: str) -> dict:
        return {"preferences": dict(self.preferences)}

    def abandon_active_question(self, path_id: str) -> None:
        self.abandoned.append(path_id)


class FakeLearningService:
    def __init__(self, store: FakeStore) -> None:
        self.store = store

    def abandon_active_question(self, path_id: str) -> None:
        self.store.abandon_active_question(path_id)


def main() -> int:
    store = FakeStore()
    session_service.get_session_store = lambda: store  # type: ignore[assignment]
    learning_service.LearningService = FakeLearningService  # type: ignore[assignment]

    asyncio.run(remember_review_handoff("s1", True))
    assert asyncio.run(review_handoff_pending("s1")) is True
    asyncio.run(remember_review_handoff("s1", False))
    assert asyncio.run(review_handoff_pending("s1")) is False

    store.preferences["mastery_session_mode"] = "review"
    transition = asyncio.run(change_mode("s1", "path1", "study", store))
    assert transition is True
    assert store.abandoned == ["path1"]
    assert store.preferences["mastery_session_mode"] == "study"
    assert asyncio.run(review_handoff_pending("s1")) is True

    assert asyncio.run(change_mode("s1", "path1", "study", store)) is False

    note = asyncio.run(
        MasteryNoteExplainedTool().execute(
            _mastery_review_handoff=True,
            _mastery_path_id="path1",
            _mastery_session_mode="study",
            knowledge_point_id="kp1",
            summary="x",
        )
    )
    assert note.success is False

    explain_param = MasteryExplainTool().get_definition().parameters[0]
    assert explain_param.required is False
    assert "teaching_cache" in LearningProgress.model_fields
    assert "micro_drill_queue" in LearningProgress.model_fields
    assert LearningProgress.model_fields["teaching_cache"].default_factory is dict
    quiz_params = {p.name: p for p in MasteryQuizTool().get_definition().parameters}
    assert "cached lesson" in quiz_params["teaching_text"].description
    assert callable(_source_revision)
    practice = asyncio.run(MasteryPracticeTool().execute(prompt="练习？"))
    assert practice.success and practice.metadata["mastery_explain"]["kind"] == "practice"
    assert RegisteredPracticeTool is MasteryPracticeTool
    assert "mastery_practice" in CARD_TOOL_NAMES
    assert "mastery_practice" in BUILTIN_TOOL_SPEC_BY_NAME
    assert "mastery_micro_drill" in BUILTIN_TOOL_SPEC_BY_NAME
    assert "mastery_micro_drill_result" in BUILTIN_TOOL_SPEC_BY_NAME
    assert "mastery_micro_drill" in CARD_TOOL_NAMES
    from types import SimpleNamespace
    budget = ContextBuilder(None)._history_budget(  # type: ignore[arg-type]
        SimpleNamespace(context_window=1_048_576, model="deepseek-flash", max_tokens=None)
    )
    assert budget <= 65_536
    kp1 = KnowledgePoint.model_construct(id="kp1", name="reviewed", type=KnowledgeType.CONCEPT, module_id="m1")
    kp2 = KnowledgePoint.model_construct(id="kp2", name="sugar methods", type=KnowledgeType.CONCEPT, module_id="m1")
    kp3 = KnowledgePoint.model_construct(id="kp3", name="triglycerides", type=KnowledgeType.CONCEPT, module_id="m1")
    module = LearningModule.model_construct(id="m1", name="M", order=0, knowledge_points=[kp1, kp2, kp3])
    progress = LearningProgress.model_construct(
        book_id="p1",
        modules=[module],
        mastery_levels={"kp1": 1.0, "kp2": 0.5},
        qualitative_mastery={"kp1": True},
        review_queue=[
            ReviewTask.model_construct(
                knowledge_point_id="kp1", due_at=1.0, priority=3, state=None, forgetting_risk=0.5
            )
        ],
        pending_question={"knowledge_point_id": "kp3"},
    )
    assert _learning_next(progress).knowledge_point_id == "kp2"
    assert "not next" in (_next_gate_error(progress, "kp3") or "")
    assert _next_gate_error(progress, "kp2") is None
    assert _next_gate_error(progress, "kp3", "review") is None
    queue = _micro_drill_queue("定义|wrong|x\n构造|partial|y\n结论|correct|")
    assert [row["point"] for row in queue] == ["定义", "构造"]
    assert queue[0]["point_id"] != queue[1]["point_id"]

    import deeptutor.capabilities.mastery.tools as mastery_tools
    from types import SimpleNamespace

    progress = LearningProgress.model_construct(
        path_id="p1", micro_drill_queue=[dict(row) for row in queue]
    )

    class QueueStore:
        def load(self, path_id):
            return progress if path_id == "p1" else None

        def mutate(self, path_id, fn):
            tx = SimpleNamespace(progress=progress, touch=lambda: None)
            fn(tx)
            return progress

    class QueueService:
        store = QueueStore()

    mastery_tools._new_service = lambda: QueueService()  # type: ignore[assignment]
    drill = asyncio.run(
        MasteryMicroDrillTool().execute(
            _mastery_path_id="p1", question="哪个是定义？", expected_answer="B"
        )
    )
    assert drill.success and drill.metadata["mastery_explain"]["progress"] == "1/2"
    result = asyncio.run(
        MasteryMicroDrillResultTool().execute(
            _mastery_path_id="p1", point_id=queue[0]["point_id"], answer="A"
        )
    )
    assert result.success and progress.micro_drill_queue[0]["covered"] is True, (result.content, progress.micro_drill_queue)
    assert progress.micro_drill_queue[0]["correct"] is False
    assert progress.micro_drill_queue[1]["covered"] is False
    final = asyncio.run(
        MasteryMicroDrillResultTool().execute(
            _mastery_path_id="p1", point_id=queue[1]["point_id"], answer="B"
        )
    )
    assert "All queued points are covered" in final.content
    progress.micro_drill_queue = []
    empty = asyncio.run(
        MasteryMicroDrillTool().execute(_mastery_path_id="p1", question="q", expected_answer="A")
    )
    assert not empty.success and "No micro-drill queue" in empty.content
    print("HANDOFF OWNER PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
