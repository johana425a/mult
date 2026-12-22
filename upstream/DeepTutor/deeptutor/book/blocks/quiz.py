"""Quiz block – delegates to the existing question generation coordinator."""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from deeptutor.utils.model_replies import whole_number

from ..models import BlockType, SourceAnchor
from .base import BlockContext, BlockGenerator, GenerationFailure

logger = logging.getLogger(__name__)


class QuizGenerator(BlockGenerator):
    block_type = BlockType.QUIZ

    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        params = ctx.block.params
        chapter_title = params.get("chapter_title", ctx.chapter.title)
        chapter_summary = params.get("chapter_summary", ctx.chapter.summary)
        objectives = params.get("objectives") or ctx.chapter.learning_objectives
        num_questions = whole_number(params.get("num_questions"), 3, 1, 8)
        difficulty = str(params.get("difficulty") or "medium").strip().lower()
        if difficulty not in {"easy", "medium", "hard"}:
            # "mixed" is in the planner's catalog: each question gets its own.
            difficulty = ""
        question_type = str(params.get("question_type") or "")

        topic = chapter_title.strip() or ctx.book_id
        # Fold chapter context directly into the topic so the planner sees
        # it without needing a separate "preference" channel.
        extra_context = "; ".join(filter(None, [chapter_summary, *objectives]))
        if extra_context:
            topic = f"{topic}\n\n[Chapter context: {extra_context}]"
        topic += ctx.emphasis()
        question_types = [question_type] if question_type else []

        # Straight to QuestionPipeline. AgentCoordinator is a documented legacy
        # facade ("New code should prefer ... QuestionPipeline directly") kept
        # for older WebSocket routes, and going through it cost us something
        # real: it builds a throwaway StreamBus, so every progress event from
        # the slowest block in the book was discarded. Publishing to the book's
        # own stream means the reader sees the quiz being written.
        try:
            from deeptutor.agents.question.pipeline import QuestionPipeline
            from deeptutor.core.context import UnifiedContext

            from ..event_hub import get_book_bus

            # Mirrors the facade's `_active_kb_name`: no KB when RAG is off.
            effective_kb = ctx.primary_kb if (ctx.rag_enabled and ctx.primary_kb) else None
            pipeline = QuestionPipeline(language=ctx.language, kb_name=effective_kb)
            result = await pipeline.run(
                context=UnifiedContext(
                    session_id=f"book-{ctx.book_id}",
                    user_message=topic,
                    active_capability="deep_question",
                    knowledge_bases=[effective_kb] if effective_kb else [],
                    language=ctx.language,
                ),
                user_message=topic,
                num_questions=num_questions,
                difficulty=difficulty,
                question_types=question_types,
                stream=get_book_bus(ctx.book_id),
            )
            summary = dict(result.get("summary") or {})
        except Exception as exc:
            logger.warning(f"QuizGenerator failed: {exc}", exc_info=True)
            raise GenerationFailure(f"quiz generation failed: {exc}") from exc

        questions = self._extract_questions(summary)
        if not questions:
            raise GenerationFailure("no questions generated")

        return (
            {"questions": questions, "topic": topic},
            [],
            {
                "completed": summary.get("completed", 0),
                "failed": summary.get("failed", 0),
                "kb": ctx.primary_kb,
            },
        )

    @staticmethod
    def _extract_questions(summary: dict[str, Any]) -> list[dict[str, Any]]:
        results = summary.get("results") or []
        if not isinstance(results, list):
            return []
        out: list[dict[str, Any]] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            # The legacy facade derived `success` from the absence of an error
            # before handing the summary over; reading the pipeline directly,
            # we apply the same rule here.
            if "success" in item:
                if not item["success"]:
                    continue
            else:
                meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
                if meta.get("error"):
                    continue
            qa = item.get("qa_pair") or {}
            if not isinstance(qa, dict):
                continue
            question = str(qa.get("question") or "")
            # The pipeline counts "q_1", "q_2" in every run. Answers are kept by
            # block and question, so a quiz that was written again showed the
            # reader's answer to the old question below the new one.
            digest = hashlib.sha256(question.encode("utf-8")).hexdigest()[:8]
            out.append(
                {
                    "question_id": f"{qa.get('question_id') or 'q'}_{digest}",
                    "question": question,
                    "question_type": qa.get("question_type", "written"),
                    "options": qa.get("options") or {},
                    "correct_answer": qa.get("correct_answer", ""),
                    "explanation": qa.get("explanation", ""),
                    "difficulty": qa.get("difficulty", ""),
                    "concentration": qa.get("concentration", ""),
                }
            )
        return out


__all__ = ["QuizGenerator"]
