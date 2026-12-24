"""The mastery tutoring loop.

Mastery used to be a chat turn wearing a hat: the chat pipeline ran, and a
loop extension added nine tools and one system block on top of chat's own
playbook. That block then had to spend most of its length *arguing* with the
prompt above it — "this differs from ordinary chat, where ask_user is just a
tool", "posing a question ends the turn", "never write the choices as plain
text" — because the model had already been told, in the block before, how an
ordinary exploring turn behaves.

This class is the same loop engine with the tutor's own protocol stated first
instead. :class:`MasteryPromptAssembler` replaces the foundation of the system
prompt — identity, standing policy, what a round means — so "posing a question
ends the turn" arrives as this loop's native turn semantics rather than as an
exception to somebody else's.

What is deliberately *not* changed is the tool surface. A mastery turn mounts
exactly what a chat turn would (the learner's own composer toggles, the same
auto-mount rules) plus the mastery tools, so moving into a course never
silently takes a tool away. Narrowing that surface is a one-line override here
if it ever proves worth doing — which is the point of having this class at all.
"""

from __future__ import annotations

from typing import Any

from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
from deeptutor.agents.loop.prompt_blocks import LoopPromptAssembler, PromptBlock
from deeptutor.capabilities.mastery.loop import NATIVE_LOOP_FLAG
from deeptutor.capabilities.mastery.mode import OUTLINE, REVIEW, STUDY, normalize_mode
from deeptutor.capabilities.mastery.turn_policy import prepare_turn_policy
from deeptutor.core.context import UnifiedContext
from deeptutor.learning.mastery_policy import MasteryTurnPolicy


class MasteryPromptAssembler(LoopPromptAssembler):
    """Open the system prompt with the tutor's protocol, not chat's.

    The block that says what *this* conversation is for sits
    directly after the tutor's identity and before the loop protocol, because
    a sitting's purpose is the frame everything below it is read through —
    "design the outline" and "clear what is due" produce very different right
    answers from the same playbook.
    """

    def teaching_rules(self, policy: MasteryTurnPolicy | None = None) -> tuple[str, str]:
        """Choose fixed instructions by mode, never by a changing lesson step (ADR 0147)."""
        mode = getattr(policy, "mode", None)
        # An unbuilt path opened for study can go straight from building to a
        # card. Keep both sets for that case and for callers without a policy.
        cards = mode != OUTLINE or getattr(policy, "follow_up_tools", None) != ()
        design = mode not in (STUDY, REVIEW)

        def join(*keys: str) -> str:
            return "\n\n".join(part for key in keys if key and (part := self._t(key).strip()))

        return (
            join("loop.system", "loop.cards" if cards else ""),
            join(
                "playbook",
                "outline_design" if design else "",
                "lesson_steps" if cards else "",
                "course_changes",
                "lesson_progress" if cards else "",
                "learning_goals",
                "lesson_cards" if cards else "",
                "materials_and_preferences",
            ),
        )

    def foundation_blocks(self, context: UnifiedContext) -> list[PromptBlock]:
        policy = context.metadata.get("mastery_policy")
        # A path without an outline is an outline sitting, whatever was stored.
        kind = getattr(policy, "mode", "") or normalize_mode(
            context.metadata.get("mastery_session_mode")
        )
        protocol, playbook = self.teaching_rules(policy)
        return [
            PromptBlock("mastery_tutor", self._t("general")),
            PromptBlock("mastery_session_mode", self._t(f"session.{kind}")),
            PromptBlock("runtime_context", self._runtime_context_block()),
            PromptBlock("runtime_policy", self._t("runtime_policy")),
            PromptBlock("mastery_loop", protocol),
            PromptBlock("mastery_playbook", playbook),
            PromptBlock("formula_source_policy",
                "Before teaching, correcting or assessing a formula from the learner's selected document, "
                "read the relevant source and inspect its original pixels and formula-review notes. "
                "Read only the current knowledge point's relevant sources. Source-only/unclear formulas "
                "remain original images with an explicit uncertainty note; never reconstruct them from "
                "memory or use them as quiz answer keys. Parser status and preserving source images "
                "are application responsibilities, not student knowledge points or mastery gates."),
        ]


class MasteryLoopPipeline(AgenticLoopPipeline):
    """Run a mastery tutoring turn as one agent loop.

    Same engine, same tool surface, different protocol — see the module
    docstring.
    """

    prompt_module = "mastery"
    prompt_agent = "mastery_loop"
    # Labels, notices and the KB-seed header are engine copy, shared with every
    # loop; the mastery pack states only the tutor's own blocks.
    prompt_base_module = "chat"
    prompt_base_agent = "agentic_chat"
    prompt_assembler_class = MasteryPromptAssembler

    async def run(self, context: UnifiedContext, stream: Any) -> dict[str, Any]:
        # Tells MasteryLoopCapability that the playbook is already the
        # foundation of this prompt, so it does not contribute a second copy.
        context.metadata[NATIVE_LOOP_FLAG] = True
        import asyncio

        from deeptutor.learning.storage import LearningStore
        from deeptutor.services.workspace.knowledge import learning_source_access

        path_id = str(context.metadata.get("mastery_path_id") or "")
        if path_id:
            context.metadata["mastery_mode"] = True
            await prepare_turn_policy(context)
        topic = await asyncio.to_thread(LearningStore().get_topic, path_id) if path_id else None
        refs = []
        for source in topic.sources if topic else []:
            if source.kind.value == "knowledge_base":
                refs.append(source.source_id)
            elif source.kind.value == "file" and source.metadata.get("kb_name"):
                refs.append(source.metadata["kb_name"])
        context.knowledge_bases = list(dict.fromkeys([*context.knowledge_bases, *refs]))
        from integration.native_formula_review import formula_review_scope
        with learning_source_access(refs), formula_review_scope():
            return await super().run(context, stream)


__all__ = ["MasteryLoopPipeline", "MasteryPromptAssembler"]
