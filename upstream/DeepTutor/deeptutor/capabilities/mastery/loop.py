"""Mastery path loop-capability hooks.

A posed question ends its turn (see
:meth:`MasteryLoopCapability.final_text_override`), which is what removed this
module's most tangled machinery. A mastery question used to travel on the
generic ``ask_user`` pause channel, so every clarifying card the tutor raised
had to be inspected and rewritten in case it was really a quiz, and the
learner's reply to any card had to be considered as a possible answer to the
open question. Both were guesses about which card was which, made in the wrong
place. Now the engine poses its own card and answers arrive as ordinary
messages committed at turn start, so ``ask_user`` is left alone: in this mode
it is only ever a clarifying question.
"""

from __future__ import annotations

import asyncio

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
import json
import logging
import re
from typing import Any

from deeptutor.capabilities.mastery.cards import CARD_TOOL_NAMES
from deeptutor.capabilities.mastery.guidance import next_action
from deeptutor.capabilities.mastery.lesson_sources import (
    prepare_brief,
    remember_reading,
    source_note,
)
from deeptutor.capabilities.mastery.mode import OUTLINE
from deeptutor.capabilities.mastery.outline_notes import OUTLINE_OWED, outline_owed, read_ahead
from deeptutor.capabilities.mastery.tools import MASTERY_TOOL_NAMES, lesson_in
from deeptutor.capabilities.mastery.turn_policy import set_turn_policy
from deeptutor.capabilities.protocol import PromptBlock
from deeptutor.core.context import UnifiedContext
from deeptutor.learning.control_plane import next_step
from deeptutor.learning.mastery_policy import mode_tools
from deeptutor.learning.requests import (
    answers_micro_drill,
    asks_for_another_question,
    asks_for_explanation,
    asks_for_lessons_first,
    asks_for_micro_drill,
    asks_for_practice,
    asks_for_question,
    asks_to_start_studying,
    just_goes_on,
    just_passes,
    just_skips,
)
from deeptutor.services.prompt.lookup import prompt_text as _prompt_text
from deeptutor.tools.mastery_nav import MASTERY_NAV_TOOL_NAMES

logger = logging.getLogger(__name__)

# Tools that may move the turn onto a different path, and so need a handle on
# the live binding rather than just the path id it started with.
_PATH_BINDING_TOOLS = frozenset({"mastery_switch", "mastery_leave"})

#: Steps whose question is compared once with the excerpts it should come from.
_ANSWERS_FROM_THE_BOOK = frozenset(
    {"study_explain", "wrong_reteach", "study_restate", "chapter_test"}
)

#: Set on the turn by :class:`~deeptutor.capabilities.mastery.pipeline.MasteryLoopPipeline`
#: so this extension knows the playbook is already the foundation of the
#: prompt and must not contribute a second copy of it. Declared here, next to
#: its only reader, so the tutor loop can import one string without this
#: module having to import the loop engine back.
NATIVE_LOOP_FLAG = "mastery_native_loop"


# Shapes that betray a question written into the reply as prose instead of
# posed through ``mastery_quiz`` — see ``finish_instruction``.
_PLAIN_CHOICE_OPTION_RE = re.compile(
    r"^(?:[-*+•]\s*)?(?:\*\*)?([A-D])(?:\*\*)?\s*[.\u3001):\uff1a-]\s*(\S.*)$",
    re.IGNORECASE,
)
_PLAIN_QUIZ_PROMPT_RE = re.compile(
    r"\b(?:which|choose|select|answer)\b|选择|选哪个|请选择|请回答|答案"
    r"|下列|以下|哪一|选出|正确的是|回复所选|作答",
    re.IGNORECASE,
)
# A reply that announces a question without posing one. Matched against the
# tail of the reply only, where an announcement lands, so ordinary discussion
# of "this question" while reviewing an attempt does not trip it.
_QUESTION_PROMISE_RE = re.compile(
    # A bare "这道题" is how a *review* of the attempt just graded reads too,
    # so the Chinese branch needs a forward-looking verb alongside it.
    r"(?:来|下面|接下来|先|试试|做|回答)[^。！？\n]{0,12}(?:这道|一道|下一?道)题|"
    r"出一?道题|考考你|试试这|看看你(?:对|的|是否|能不能)|检验一下你|"
    # …and the same announcement with the noun left out: "再试一道，把这套
    # 判别规则用起来" never says 题 at all, which is exactly how two real
    # turns slipped past this guard and left the learner staring at a colon.
    r"再(?:试|来|做)一(?:道|个)|来实战|练一?练|上手试|"
    r"请(?:你|先|直接)*(?:作答|答题|复述)|请(?:选出|回答)[^。！？\n]{0,12}[。！!]?\s*$|"
    r"\bhere(?:\u2019s| is|'s) (?:a|the|this) question\b|"
    r"\btry (?:this|the following|a|another) (?:question|one)\b|"
    r"\blet(?:\u2019s|'s) (?:see|test|check) (?:if|whether|how|what) you\b",
    re.IGNORECASE,
)
_PROMISE_TAIL_CHARS = 160
# A reply that stops on a colon promised whatever was meant to follow it. The
# lead-in for a question is supposed to share its round with the
# ``mastery_quiz`` call that fills the space underneath, so a colon with
# nothing after it is the most reliable evidence that the call never happened —
# more reliable than recognising the wording, which varies every turn.
_DANGLING_LEAD_IN_CHARS = frozenset(":\uff1a")

# A bare instruction to pick from unseen choices is also a promise of a card.
# #1508 ended with "四个选项，选一个。" after describing the objective, but
# never called mastery_quiz, so no choices were available to the learner.
_UNPOSTED_CHOICE_LEAD_IN_RE = re.compile(
    r"(?:[两三四五六七八九十]|\d+)个选项[，,、:\s]*(?:请|你)?(?:选|挑)(?:一|1)个[。！？.!?]?\s*$|"
    r"\b(?:three|four|\d+) (?:choices|options)[,:;\s]+(?:choose|pick|select) one[.!?]?\s*$",
    re.IGNORECASE,
)

# Delivery claims can precede a long explanation, unlike the vague question
# announcements above. Check clauses across the reply, but require both a
# concrete card/question and a delivery verb rather than the word "card" alone.
_CARD_DELIVERY_RE = re.compile(
    r"(?:卡片|题卡|(?:这|那|一|下一)道题|题目)[^。！？\n，,；;]{0,24}"
    r"(?:重开|开出来|(?:放|挂|贴|发)(?:上来|上去|出来|上了|好了)|"
    r"(?:生成|展示)(?:了|好|出来)|(?:就)?在(?:下面|下方))|"
    r"先探一题|"
    r"\bI(?:['’]ve| have)? (?:just |now )?(?:posted|reopened|displayed) "
    r"(?:the|a|this) (?:(?:question|quiz|answer) )?card\b|"
    r"\b(?:the|this) (?:(?:question|quiz|answer) )?card "
    r"(?:is|has been) (?:ready|posted|displayed|reopened|below)\b",
    re.IGNORECASE,
)
_NON_DELIVERY_CLAUSE_RE = re.compile(
    r"没有|没能|未能|尚未|还没|不会|不再|不要|不能|并未|无法|失败|"
    r"上次|上一轮|刚才|之前|如果|假如|是否|你说|[吗？?]|^\s*等|"
    r"\b(?:not|never|if|earlier|previously|yesterday)\b",
    re.IGNORECASE,
)
_QUOTED_CARD_TEXT_RE = re.compile(
    r"```.*?```|~~~.*?~~~|`[^`\n]*`|“[^”]*”|\u300c[^\u300d]*\u300d|\"[^\"\n]*\"|^\s*>[^\n]*",
    re.DOTALL | re.MULTILINE,
)
_CONDITIONAL_DELIVERY_RE = re.compile(
    r"^\s*(?:等|如果|假如|(?:学|讲|看)完.{0,12}(?:以后|之后)|稍后|下一轮|"
    r"if\b|when\b|after\b)",
    re.IGNORECASE,
)


def _control_requires_assess(control_state: str) -> bool:
    """The finish guard's only control-plane dependency, kept pure for tests."""
    return str(control_state or "") == "assess"


def _offers(context: UnifiedContext, tool: str) -> bool:
    """Whether the tutor has *tool* this turn.

    A finish must never be refused for a step that needs a tool it was not
    given: the turn cannot meet that, and the reply it did write is lost.
    """
    policy = context.metadata.get("mastery_policy")
    return policy is None or tool in (getattr(policy, "allowed_tools", ()) or ())


def _typed_text(context: UnifiedContext) -> str:
    """The learner's own words of this turn, without what the server added."""
    said = context.metadata.get("learner_message")
    return str(context.user_message or "") if said is None else str(said)


def _learner_message(context: UnifiedContext) -> str | None:
    """What the learner said this turn, for checking a verdict against it.

    ``None`` when they answered with an attachment (a photo of handwriting):
    it cannot be read here and is left to the tutor's judgement.
    """
    return None if getattr(context, "attachments", None) else _typed_text(context)


def _answer_images(context: UnifiedContext) -> list[dict[str, str]]:
    """Photos of a handwritten answer, as the question bank shows them.

    Without an id: the pictures belong to the conversation, and deleting the
    saved question must not delete them there.
    """
    return [
        {"url": item.url, "filename": item.filename, "mime_type": item.mime_type}
        for item in getattr(context, "attachments", None) or []
        if item.type == "image" and item.url
    ]


def _can_be_assessed(context: UnifiedContext) -> bool:
    """Whether this turn's message is an answer to "explain it yourself"."""
    from deeptutor.learning.grading import gives_up, is_explanation

    message = _learner_message(context)
    return message is None or is_explanation(message) or gives_up(message)


def _claims_card_delivery(text: str) -> bool:
    """Recognise current delivery claims without treating quoted reports as actions."""
    prose = _QUOTED_CARD_TEXT_RE.sub(" ", text)
    for sentence in re.split(r"[\u3002\uff01\n]|(?<=[.!?])\s+", prose):
        if _CONDITIONAL_DELIVERY_RE.search(sentence):
            continue
        for clause in re.split(r"[\uff0c,\uff1b;]", sentence):
            if _CARD_DELIVERY_RE.search(clause) and not _NON_DELIVERY_CLAUSE_RE.search(clause):
                return True
    return False


def _looks_like_plain_choice_quiz(text: str) -> bool:
    """Recognise a rendered A-D option list with high precision.

    The model may discuss labelled options while teaching. Requiring both an
    assessment prompt and at least three distinct labelled answer bodies keeps
    ordinary prose, headings, and option-like vocabulary examples out of this
    protocol guard.
    """
    labels: set[str] = set()
    prompt_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        match = _PLAIN_CHOICE_OPTION_RE.match(line)
        if match:
            labels.add(match.group(1).upper())
        else:
            prompt_lines.append(line)
    return len(labels) >= 3 and any(_PLAIN_QUIZ_PROMPT_RE.search(line) for line in prompt_lines)


#: Unmet finish requirements that a card satisfies, with the tool whose card
#: ``settle_finish`` may pose server-side.
_SETTLED_WITH = {
    "review_quiz": "mastery_quiz",
    "mastered_next_quiz": "mastery_quiz",
    "quiz_request": "mastery_quiz",
    "practice_request": "mastery_quiz",
    "unposed_question": "mastery_quiz",
    "prose_quiz": "mastery_quiz",
    "quiz_owed": "mastery_quiz",
    "explain_request": "mastery_explain",
    "explain_step": "mastery_explain",
    "explain_owed": "mastery_explain",
    "reteach_owed": "mastery_reteach",
    "micro_drill_owed": "mastery_micro_drill",
}


def _strip_prose_quiz(text: str) -> str:
    """Drop an A-D option list, and the ask just above it, from prose."""
    lines = text.splitlines()
    option_rows = [
        index for index, line in enumerate(lines) if _PLAIN_CHOICE_OPTION_RE.match(line.strip())
    ]
    if len(option_rows) < 3:
        return text
    drop = set(option_rows)
    first = option_rows[0]
    for index in range(first - 1, max(-1, first - 4), -1):
        if not lines[index].strip():
            continue
        if _PLAIN_QUIZ_PROMPT_RE.search(lines[index]):
            drop.add(index)
        break
    return "\n".join(line for index, line in enumerate(lines) if index not in drop).strip()


#: Context metadata key for cards a capability posted while settling a
#: finish. The hook has no stream, so the loop that called it delivers each
#: entry as an ordinary tool result; otherwise the learner would be left
#: without the card the turn now ends on.
SETTLED_CARDS_KEY = "_settled_cards"


def _queue_settled_card(context: Any, tool_name: str, result: Any) -> None:
    metadata = getattr(result, "metadata", None)
    target = getattr(context, "metadata", None)
    if not isinstance(metadata, dict) or not metadata or not isinstance(target, dict):
        return
    target.setdefault(SETTLED_CARDS_KEY, []).append(
        {
            "tool_name": tool_name,
            "content": str(getattr(result, "content", "") or ""),
            "metadata": dict(metadata),
        }
    )


_INLINE_CITATION = re.compile(
    r"(教材依据|参考资料?|依据)\s*[:：]?.*行\s*\d+"
    r"|行\s*\d+\s*[-–—]\s*\d+",
    re.IGNORECASE,
)


def _strip_inline_citations(text: str) -> str:
    """Keep the card footer authoritative; drop model-written line numbers."""
    lines = str(text or "").splitlines()
    kept = [line for line in lines if not _INLINE_CITATION.search(line)]
    if len(kept) == len(lines):
        return text
    kept.append(
        "（引用以卡片底部“教材依据”为准；正文中未核实的行号已移除，"
        "教材未覆盖的内容属于模型补充。）"
    )
    return "\n".join(kept).strip()


def _turn_has_graded(context: UnifiedContext) -> bool:
    """Whether a ruling was made this turn, by the model or by the runtime.

    Two things can grade: the tutor calling ``mastery_grade``, and the runtime
    ruling on a card answer before the turn starts. Only the first passes
    through ``augment_kwargs``, so reading the extension alone made the
    guard treat post-grade feedback — option-by-option prose, which is what
    reviewing an attempt looks like — as a question written out in text, and
    a rejected finish is discarded rather than shown.
    """
    if context.extension("mastery").get("quiz_graded"):
        return True
    return bool(context.metadata.get("mastery_card_grade"))


def _announces_an_unposed_question(text: str) -> bool:
    """Whether a reply promises a question it never put on a card."""
    body = (text or "").strip()
    if not body:
        return False
    if body[-1] in _DANGLING_LEAD_IN_CHARS:
        return True
    return bool(_QUESTION_PROMISE_RE.search(body[-_PROMISE_TAIL_CHARS:]))


def _keeps_the_open_question(context: UnifiedContext) -> bool:
    """Whether a card from an earlier turn is still the learner's to answer.

    They may ask about it first. A reply to that naturally speaks of "this
    question" or goes through its options, and demanding a card for such a
    reply replaced the very question they were asking about.
    """
    policy = context.metadata.get("mastery_policy")
    return "mastery_grade" in (
        getattr(policy, "allowed_tools", ()) or ()
    ) and not asks_for_another_question(_learner_message(context))


def _next_card(context: UnifiedContext) -> str:
    """The control action the next card has to carry out, ``""`` when unknown."""
    return str(getattr(context.metadata.get("mastery_policy"), "pending_action", "") or "")


def _poses_next(context: UnifiedContext) -> bool:
    """Whether the next step is a question card the tutor can pose now."""
    return _offers(context, "mastery_quiz") and _next_card(context) in {"", "quiz"}


def _explains_next(context: UnifiedContext) -> bool:
    """Whether the next step is a card for the learner's own explanation."""
    return _offers(context, "mastery_explain") and _next_card(context) in {
        "explain",
        "restate",
        "assess",
    }


def _waiting_for_a_card(context: UnifiedContext) -> str:
    """What the tutor is told when the learner was left with nothing to do."""
    sent_back = context.extension("mastery").get("card_sent_back")
    return (
        ("The card you called was sent back, so none is shown. " if sent_back else "")
        + "The learner is waiting for the next step, and it is a card. "
        + next_action(context.metadata.get("mastery_policy"))
    )


_WRONG_ANSWERS_SHOWN = 30
_LISTED_KEY_RE = re.compile(r"^(    answered: .*?) \| correct: .*$", re.MULTILINE)


def _without_answer_keys(wrong_answers: str) -> str:
    """The same list for a turn in which a question may be open on the card.

    ``mastery_status`` withholds the key of the open question. It may be one the
    learner got wrong before, re-posed under a new id, so no key is listed.
    """
    listed, removed = _LISTED_KEY_RE.subn(r"\1", wrong_answers)
    if not removed:
        return wrong_answers
    return (
        listed + "\n[Correct answers are left out: a question may be open on the card. "
        "Offer to go through them once it is settled.]"
    )


@dataclass(frozen=True, slots=True)
class _LessonSnapshot(PromptBlock):
    """Only the state can be replaced. A lookup belongs to this question (ADR 0121)."""

    state_chars: int


async def _wrong_answers(context: UnifiedContext) -> str:
    """The learner's wrong answers, read on the server when they ask for them.

    DeepSteam (ADR-0024): a mastery turn does not mount ``question_bank``, which
    can also write. Without this read the tutor could only guess at the record.
    """
    from deeptutor.tools.question_bank import run_question_bank
    from integration import evidence_guard, learner_record

    question = evidence_guard.split_question(context.user_message)[0]
    if learner_record.MISTAKES not in learner_record.asks(question):
        return ""
    found = [
        await run_question_bank(action="overview"),
        await run_question_bank(action="list", filter_mode="wrong", limit=_WRONG_ANSWERS_SHOWN),
    ]
    if not all(outcome.ok for outcome in found):
        logger.warning("The question bank could not be read for this mastery turn")
        return (
            "[The learner's wrong answers could not be read this turn]\n"
            "Say so. Do not guess what the record holds."
        )
    context.metadata.setdefault("server_read_tools", []).append("question_bank")
    # The counts and the entries only: the tool's next steps cannot be taken here.
    overview = found[0].text.split("\n")[0]
    listed = found[1].text.split("\n\nThe number in [brackets]")[0]
    listed = re.sub(r"; go on with offset=\d+, or narrow with `search`", "", listed)
    return (
        "[Current-turn question_bank read: the learner's wrong answers from every course]\n"
        "The runtime has already read these for this turn. Answer from them; the "
        "question_bank tool is not available here.\n"
        f"{overview}\n{listed}"
    )


class MasteryLoopCapability:
    """Turn-scoped integration for mastery-path tutoring.

    Reuses the full chat tool surface (rag / ask_user / … under the same user
    toggles as chat) and adds the mastery engine tools on top, plus its own
    ``read_source`` mount.

    ``read_source`` is owned here rather than left to chat's
    ``explore_context`` pre-pass on purpose: a topic's materials (see
    :mod:`deeptutor.learning.topic_materials`) are announced every turn as a
    plain-text manifest (``context.source_manifest``) — "here is what's
    attached" — but never force a read. The forced, bounded investigation
    explore_context runs before the model's first token is right for chat
    (where a referenced transcript must be read once, objectively, before
    answering) and wrong for tutoring, where the model should decide *itself*,
    knowledge point by knowledge point, whether the source text is worth
    reading this turn. Mounting ``read_source`` directly on the answer loop —
    fed from ``mastery_topic_source_index`` rather than the ``source_index``
    key explore_context watches — gives the tutor that choice without forcing
    it.
    """

    name = "mastery"
    exclusive_tools = True
    owned_tools = (*MASTERY_TOOL_NAMES, "read_source")
    # Declared to the dispatcher so a call that repoints the turn runs first
    # and the rest of the round lands on the new target. Every call in a round
    # is bound before any of them runs, so without this a ``mastery_switch`` +
    # ``mastery_build`` round rebuilt the map of the path the conversation was
    # leaving.
    #
    # ``mastery_mode`` belongs here for the same reason and was missing it. It
    # repoints the turn's mode (``_bind_active_mode``, below), and every
    # mode-gated tool reads ``_mastery_session_mode`` from the bind — so in the
    # round the prompt explicitly asks for, "switch to study and get on with
    # it", ``mastery_quiz`` still saw ``outline`` and was refused. The tutor
    # had already written the lead-in, the card never appeared, and the turn
    # carried on: one of the ways a question ends up answered in prose.
    rebinding_tools = tuple(_PATH_BINDING_TOOLS | {"mastery_mode"})

    def is_active(self, context: UnifiedContext) -> bool:
        return bool(context.metadata.get("mastery_mode"))

    def mode_tools(self, context: UnifiedContext) -> tuple[str, ...]:
        """What the steps of this sitting can offer between them."""
        policy = context.metadata.get("mastery_policy")
        return mode_tools(policy) if policy is not None else self.owned_tools

    def system_block(
        self,
        context: UnifiedContext,
        *,
        language: str,
        prompts: dict[str, Any],
    ) -> PromptBlock | None:
        """The tutor playbook, for a mastery turn that is not on the tutor loop.

        :class:`~deeptutor.capabilities.mastery.pipeline.MasteryLoopPipeline`
        makes the playbook the *foundation* of its prompt, so contributing it
        again there would put two copies in the window. It is still needed on
        the chat pipeline: a mastery workspace can run another action (a quiz,
        a visualization) and that turn should still know it is inside a course
        rather than being silently untutored.
        """
        if not self.is_active(context):
            return None
        if context.metadata.get(NATIVE_LOOP_FLAG):
            return None
        override = _prompt_text(prompts, ("mastery", "system"))
        return PromptBlock("mastery_tutor", override or _load_playbook(language))

    def augment_kwargs(
        self,
        tool_name: str,
        kwargs: dict[str, Any],
        context: UnifiedContext,
    ) -> dict[str, Any]:
        if not self.is_active(context):
            return kwargs
        path_id = str(context.metadata.get("mastery_path_id") or "").strip()
        state = context.extension("mastery")
        # ``ask_user`` is deliberately untouched here. It carries clarifying
        # questions only; the graded ones are posed by ``mastery_quiz``.
        if tool_name == "read_source":
            # Deliberately a different key from chat's ``source_index``: that
            # one wakes the explore_context pre-pass (see the class docstring).
            # The tutor calls this tool on its own schedule instead.
            updated = dict(kwargs)
            # A mastery chat may have an attachment manifest instead of a topic
            # manifest. Only use indices built by the server for this turn.
            updated["source_index"] = (
                context.metadata.get("mastery_topic_source_index")
                or context.metadata.get("source_index")
                or {}
            )
            updated['_mastery_path_id'] = path_id
            return updated
        if tool_name in MASTERY_TOOL_NAMES:
            updated = dict(kwargs)
            updated["_mastery_loop_state"] = state
            updated["_mastery_card_skip"] = context.metadata.get("mastery_card_skip")
            # An explanation of theirs may well say "解释" too.
            said = _learner_message(context)
            updated["_mastery_wants_teaching"] = (
                asks_for_explanation(said) or asks_for_lessons_first(said)
            ) and not (_next_card(context) == "assess" and _can_be_assessed(context))
            if tool_name in CARD_TOOL_NAMES and state.get("card_tool_used"):
                updated["_mastery_card_already"] = True
            if tool_name == "mastery_quiz":
                # MasteryQuizTool records the open question after registration.
                # Marking it here would poison the turn when the call is refused.
                updated["_end_turn_on_card"] = _card_end_marker(context)
                updated["_workspace_root"] = str(getattr(getattr(context.runtime, "workspace", None), "root", "") or "")
            elif tool_name == "mastery_grade":
                updated["_mastery_learner_message"] = _learner_message(context)
                state["quiz_awaiting_grade"] = False
                state["quiz_graded"] = True
                updated["_mastery_loop_state"] = state
            elif tool_name == "mastery_assess":
                state["quiz_awaiting_grade"] = False
                state["quiz_graded"] = True
                state["assessed_turn"] = getattr(context.runtime, "turn_id", "")
                updated["_mastery_learner_message"] = _learner_message(context)
                updated["_mastery_answer_text"] = _typed_text(context)
                updated["_mastery_answer_images"] = _answer_images(context)
                updated["_end_turn_on_card"] = _card_end_marker(context)
                updated["_workspace_root"] = str(getattr(getattr(context.runtime, "workspace", None), "root", "") or "")
            elif tool_name == "mastery_reteach":
                state["quiz_awaiting_grade"] = False
                updated["_end_turn_on_card"] = _card_end_marker(context)
                updated["_workspace_root"] = str(getattr(getattr(context.runtime, "workspace", None), "root", "") or "")
            elif tool_name in {"mastery_explain", "mastery_practice", "mastery_micro_drill"}:
                if tool_name == "mastery_micro_drill":
                    # Called, not posted: every error point may be covered by now.
                    state["micro_drill_called_turn"] = getattr(context.runtime, "turn_id", "")
                # An explanation card ends the turn like a quiz card, but it
                # registers nothing: there is no answer key to grade and no
                # question to keep open. Saying so in the state stops the quiz
                # guards in ``finish_instruction`` from waiting for a card that
                # was never going to be a quiz, and from mistaking this card's
                # ask for an unposed question.
                state["quiz_awaiting_grade"] = False
                # Do not mark the explanation as requested here: this hook runs
                # before the tool, so a review-mode refusal would still poison
                # the turn and block the study-mode retry. The tool records the
                # successful card itself.
                updated["_workspace_root"] = str(getattr(getattr(context.runtime, "workspace", None), "root", "") or "")
                updated["_end_turn_on_card"] = _card_end_marker(context)
            updated["_mastery_path_id"] = path_id
            updated["_language"] = getattr(context, "language", "")
            updated["_mastery_micro_result_intent"] = answers_micro_drill(context.user_message)
            # Only ``post_fallback_quiz`` may set this one.
            updated.pop("_mastery_fallback", None)
            updated["_mastery_pending_assess_kind"] = str(
                context.metadata.get("mastery_pending_assess_kind") or ""
            )
            updated["_mastery_lesson_coverage"] = str(
                context.metadata.get("mastery_lesson_coverage") or ""
            )
            updated["_mastery_lesson_excerpts"] = str(
                context.metadata.get("mastery_lesson_excerpts") or ""
            )
            updated["_mastery_policy"] = context.metadata.get("mastery_policy")
            updated["_refresh_turn_policy"] = _policy_refresher(context)
            updated["_lesson_source_note"] = partial(source_note, context)
            updated["_mastery_llm_selection"] = (
                context.metadata.get("_resolved_llm_selection")
                or context.metadata.get("llm_selection")
            )
            updated["_mastery_next_kp_id"] = str(
                context.metadata.get("mastery_next_kp_id") or ""
            )
            updated["_mastery_control_state"] = str(
                context.metadata.get("mastery_control_state") or ""
            )
            updated["_attached_kb_names"] = list(context.knowledge_bases)
            updated["_inspected_image_hashes"] = list(
                context.extension("source_visual_evidence").get("image_hashes", [])
            )
            # Raw, not normalised: "this conversation never recorded a mode"
            # has to survive down to the tools, or every pre-modes conversation
            # (and every CLI / SDK turn, which pass none) would be enforced as
            # a study session and lose tools it has always been able to call.
            # A path without an outline is an outline sitting whatever was
            # recorded, so building one is not refused there.
            outline = getattr(context.metadata.get("mastery_policy"), "mode", "") == OUTLINE
            updated["_mastery_session_mode"] = (
                OUTLINE if outline else context.metadata.get("mastery_session_mode")
            )
            updated["_mastery_review_handoff"] = bool(context.metadata.get("mastery_review_handoff"))
            updated["_session_id"] = str(context.session_id or "").strip()
            updated["_turn_id"] = str(context.metadata.get("turn_id") or "").strip()
            if tool_name == "mastery_mode":
                # The narrowest handle on the turn for a tool that changes what
                # the rest of it may do — the same shape as ``_bind_active_path``
                # below, and for the same reason: the tool must not have to know
                # a turn context exists.
                updated["_bind_active_mode"] = _mode_binder(context)
            if tool_name in _PATH_BINDING_TOOLS:
                # The narrowest possible handle on the turn: "point it at this
                # path". A tool that can switch paths has to change what the
                # rest of the turn operates on, and this keeps the tool from
                # needing to know a turn context exists.
                updated["_bind_active_path"] = _path_binder(context)
            return updated
        if tool_name in MASTERY_NAV_TOOL_NAMES:
            # The navigation tools stay mounted inside a mastery session —
            # sending the learner to a *different* topic is a real thing to
            # want mid-course. What they could not see is which topic this
            # turn is already tutoring, so a hand-off card could point back at
            # this very conversation's topic (#1412).
            updated = dict(kwargs)
            updated["_tutoring_path_id"] = path_id
            return updated
        return kwargs

    def finish_instruction(self, context: UnifiedContext, final_text: str) -> str | None:
        """Catch a finish that leaves the learner with nothing to answer.

        A quiz selected in this turn must reach its success callback before
        the turn can finish, regardless of reply wording or later grading.
        Text heuristics are only a fallback for replies that never selected
        the tool. Two other states are not an outstanding delivery:

        A pending question from an earlier turn does not mean it went
        unasked — it was already posed on its own card — so a learner
        who types a question instead of answering leaves the interaction open
        on purpose, and the tutor answering them is the right reply, not a
        skipped step.

        And once ``mastery_grade`` has run, reviewing the options one by one —
        "you picked C; A fails because…" — matches the plain-text-quiz
        heuristic exactly while being the whole point of the turn. Blocking
        that discarded the explanation and left the learner with a graded card
        and no reason for the verdict.

        That second exemption used to sit at the top of this method and so
        waived *every* check on a grading turn — including the unposed-question
        one. Grading turns are precisely where the tutor teaches the gap and
        then reaches for the next question, so the one turn shape most likely
        to end on an unkept promise was the one shape never examined. It now
        guards only the heuristic it was written for.
        """
        if not self.is_active(context):
            return None
        state = context.extension("mastery")
        if state.get("finish_settled"):
            # ``settle_finish`` already resolved this turn's unmet requirement
            # server-side (or waived it). Re-evaluating the same answer — the
            # Harness bridge asks more than once — must accept it now.
            return None
        # Each evaluation describes only the answer in front of it, so a
        # requirement the model has since met never reaches ``settle_finish``.
        state.pop("unmet_requirement", None)
        # ``settle_finish`` puts the lesson on a card the server has to post. A
        # rewrite that only says "please answer" does not replace it.
        _keep_refused_cards(context)
        state["lesson_text"] = lesson_in(final_text) or state.get("lesson_text", "")
        if outline_owed(state):
            # Asked for once. A tutor that still has a question for the learner
            # asks it again, and ``settle_finish`` lets that reply through.
            state["unmet_requirement"] = "outline_owed"
            return OUTLINE_OWED
        if state.get("quiz_blocked"):
            # The quality contract refused the card twice. There is nothing
            # left to deliver; end with the model's explanation instead of
            # demanding a card that cannot be generated.
            return None
        turn_id = getattr(context.runtime, "turn_id", "")
        pending_assess_kind = str(
            context.metadata.get("mastery_pending_assess_kind") or ""
        )
        control_state = str(context.metadata.get("mastery_control_state") or "")
        can_assess = _offers(context, "mastery_assess") and _can_be_assessed(context)
        if (
            _control_requires_assess(control_state)
            and state.get("assessed_turn") != turn_id
            and can_assess
        ):
            state["unmet_requirement"] = "assess_required"
            return (
                "The control plane requires mastery_assess now. Grade the "
                "learner's answer before posing another card."
            )
        if pending_assess_kind and state.get("assessed_turn") != turn_id and can_assess:
            state["unmet_requirement"] = "pending_assess"
            return (
                "The learner has answered a long-answer card "
                f"({pending_assess_kind}). Call mastery_assess now to grade that "
                "answer; do not pose a quiz or micro drill in its place."
            )
        if (
            state.get("status_assess_required")
            and state.get("assessed_turn") != turn_id
            and can_assess
        ):
            state["unmet_requirement"] = "status_assess"
            return (
                "mastery_status says the next action is assess. Call "
                "mastery_assess for that objective now; do not call explain, "
                "quiz, or micro drill first."
            )
        message = _learner_message(context)
        wants_question = asks_for_question(message) or asks_for_another_question(message)
        if (
            (asks_for_explanation(message) or wants_question)
            and _explains_next(context)
            and not state.get("card_posted")
            # An explanation that was judged may contain these words. A request
            # the tutor tried to judge was refused and is still open.
            and not (state.get("assessed_turn") == turn_id and _can_be_assessed(context))
        ):
            state["unmet_requirement"] = "explain_request"
            return (
                "The learner asked for this step and has no card to answer yet. Call "
                "mastery_explain with the ask and scoring points. This objective is "
                "checked by their own explanation, so do not pose a quiz in its place."
            )
        carded = bool(state.get("card_posted"))
        goes_on = just_goes_on(message) and not carded
        if goes_on and _explains_next(context):
            # A lesson that ends without its card leaves an explanation nobody
            # may judge, and "I get it" sent from a card has closed that card.
            # The lesson itself is good: ``settle_finish`` puts it on the card
            # that was missing.
            state["unmet_requirement"] = "explain_step"
            return None
        teach_me = asks_for_explanation(message) or asks_for_lessons_first(message)
        moves_on = teach_me or just_skips(message) or just_passes(message)
        owed = _next_card(context)
        if (
            owed in {"reteach", "micro_drill"}
            and _offers(context, f"mastery_{owed}")
            and not carded
            and (
                goes_on
                or wants_question
                or moves_on
                or _turn_has_graded(context)
                or _announces_an_unposed_question(final_text)
            )
            # "I don't know" under a drill may be answered in words: the drill stays open.
            and not (owed == "micro_drill" and moves_on and lesson_in(final_text))
        ):
            # Only this card leads on from a mistake: every other one is refused
            # until it was shown, so a correction in prose led nowhere.
            state["unmet_requirement"] = f"{owed}_owed"
            if owed == "reteach" and lesson_in(final_text):
                return None
            return _waiting_for_a_card(context)
        if (
            state.get("explain_posted_turn")
            and state.get("explain_posted_turn") != turn_id
            and state.get("assessed_turn") != turn_id
            and can_assess
        ):
            state["unmet_requirement"] = "explain_answered"
            return (
                "The learner has answered the explanation card. Call mastery_assess "
                "to grade that answer; do not pose a quiz in its place."
            )
        if (
            asks_for_micro_drill(message)
            and _offers(context, "mastery_micro_drill")
            and not carded
            and (
                state.get("micro_drill_called_turn") != turn_id
                or state.get("card_sent_back") == "mastery_micro_drill"
            )
        ):
            state["unmet_requirement"] = "micro_drill_owed"
            return (
                "This is a queued micro-drill request. Call mastery_micro_drill; "
                "mastery_practice is not a substitute."
            )
        if (
            asks_for_practice(message)
            and _offers(context, "mastery_practice")
            and not carded
        ):
            state["unmet_requirement"] = (
                "practice_open" if _keeps_the_open_question(context) else "practice_request"
            )
            return (
                "This is a practice request. Call mastery_practice with one question "
                "on the current objective; do not answer with a prose question."
            )
        if state.get("quiz_awaiting_grade") and not _turn_has_graded(context):
            state["unmet_requirement"] = "quiz_open"
            return (
                "A question is still open on the card. Do not ask the learner "
                "which path to take and do not end on a plan. If they answered, "
                "call mastery_grade. If they want a different question, call "
                "mastery_quiz with one; it replaces the open question ungraded."
            )
        keeps_open_question = _keeps_the_open_question(context)
        if (
            context.metadata.get("mastery_session_mode") == "review"
            and not keeps_open_question
            and not state.get("card_posted")
            and not state.get("quiz_awaiting_grade")
            and not _turn_has_graded(context)
        ):
            if not _offers(context, "mastery_quiz"):
                if _offers(context, "mastery_assess") and _can_be_assessed(context):
                    state["unmet_requirement"] = "review_assess"
                    return (
                        "This review turn is in an assess state with no learner "
                        "answer to grade. Call mastery_assess only if an answer "
                        "exists; otherwise call mastery_status and follow its "
                        "pending action."
                    )
                return None
            attempts = int(state.get("review_card_attempts", 0) or 0)
            if attempts >= 1:
                # One retry is enough. A second prose-only round is the model
                # refusing the contract, not a learner waiting on an answer.
                state["review_forced_finish"] = True
                # Settled by ``settle_finish``: the server poses the card the
                # model would not, so the learner is never left without one.
                state["unmet_requirement"] = "review_quiz"
                return None
            state["review_card_attempts"] = attempts + 1
            state["unmet_requirement"] = "review_quiz"
            return (
                "This is a review turn. Do not teach a framework and wait for "
                "the learner to agree; pose a review question now with "
                "mastery_quiz. The turn ends on that card."
            )
        card_grade = context.metadata.get("mastery_card_grade")
        mastered_now = bool(
            state.get("grade_mastered")
            or (isinstance(card_grade, dict) and card_grade.get("mastered"))
        )
        if mastered_now and not state.get("card_posted") and _poses_next(context):
            state["unmet_requirement"] = "mastered_next_quiz"
            return (
                "This objective is now mastered. Do not end on feedback prose. "
                "Call mastery_status, then immediately pose the next objective's "
                "question with mastery_quiz so the learner has a card to answer."
            )
        if (
            (wants_question or goes_on)
            and _poses_next(context)
            and not state.get("card_posted")
            and not state.get("quiz_awaiting_grade")
            and not keeps_open_question
        ):
            state["unmet_requirement"] = "quiz_request"
            return (
                "The learner asked for a question and has no card to answer yet. "
                "Pose it with mastery_quiz; that call ends the turn. Keep your "
                "teaching in 'teaching_text' or in the text before the call."
            )
        expects_a_card = (
            moves_on
            or wants_question
            or goes_on
            or asks_to_start_studying(message)
            or _turn_has_graded(context)
        )
        if (
            not carded
            and not keeps_open_question
            and (_poses_next(context) or _explains_next(context))
            # A question of their own is answered in words, and those words stay.
            and (
                (state.get("card_sent_back") and expects_a_card)
                or ((moves_on or _turn_has_graded(context)) and not lesson_in(final_text))
                or (_explains_next(context) and _announces_an_unposed_question(final_text))
            )
        ):
            state["unmet_requirement"] = (
                # "Right." and no next question: ask for it once, but do not
                # put the question they just answered in front of them again.
                "next_question"
                if _turn_has_graded(context) and not state.get("card_sent_back")
                else "quiz_owed" if _poses_next(context) else "explain_owed"
            )
            if teach_me and lesson_in(final_text):
                # The lesson is good: ``settle_finish`` puts it on the card.
                return None
            return _waiting_for_a_card(context)
        if keeps_open_question or not _offers(context, "mastery_quiz"):
            # Their question is on its card already; an outline sitting and a
            # finished module have none to pose. Either way there is nothing to
            # demand for a sentence that sounds like one.
            return None
        if not state.get("card_posted") and (
            _announces_an_unposed_question(final_text)
            or _claims_card_delivery(final_text)
            or (
                not state.get("quiz_awaiting_grade")
                and _UNPOSTED_CHOICE_LEAD_IN_RE.search(final_text)
            )
        ):
            # Argument binding sets quiz_awaiting_grade even when registration
            # fails. Only the tool's success callback marks a card as posted.
            # "Let us see what you already know:" and then nothing. The learner
            # is left reading a promise with no card under it, and the turn is
            # over — this reply announced the question instead of posing it.
            state["unmet_requirement"] = "unposed_question"
            return (
                "That reply announced a question but never posed one, so the "
                "learner is looking at a promise and an empty space. Write the "
                "lead-in and call mastery_quiz in the SAME round — the call is "
                "what puts the question on their card, and it ends the turn. If "
                "you did not mean to quiz them yet, say what you meant to say "
                "without announcing a question."
            )
        if not _looks_like_plain_choice_quiz(final_text):
            return None
        if state.get("quiz_awaiting_grade"):
            state["unmet_requirement"] = "prose_quiz_open"
            return (
                "That question is already on the learner's answer card — do not "
                "write it out again in prose. Either end the turn on what you "
                "have taught and let their answer arrive as the next message, or "
                "call mastery_grade with the answer they already gave you (the "
                "engine grades the question it is holding open)."
            )
        state["unmet_requirement"] = "prose_quiz"
        return (
            "The previous reply posed a mastery assessment as plain text. Do not "
            "write the question or its choices in prose: call mastery_quiz "
            "instead — that one call registers the expected answer and puts the "
            "question on its own answer card, and the turn stops there for the "
            "learner to answer."
        )

    async def settle_finish(self, context: UnifiedContext) -> bool:
        """Resolve a requirement the model did not meet, instead of failing the turn.

        Called by the loop where it would otherwise reject the finish (the
        second redirect, a forced finish) and once at every ordinary finish.
        Returns ``True`` when this capability accepts the finish. It never
        raises and never asks the learner to retry: a turn that needed a
        question card gets one posed by the server (see
        :func:`~deeptutor.capabilities.mastery.tools.post_fallback_quiz` and
        :func:`~deeptutor.capabilities.mastery.tools.post_fallback_explain`), and
        any other unmet step is waived for this turn and logged for the audit
        scripts — the control plane still holds it, so the next turn picks it
        up. ``CAPABILITY_FINISH_REJECTED`` therefore never reaches the learner
        from this capability.

        The finish guard itself still only reads state; posting goes through
        ``MasteryQuizTool``, the single owner of quiz state.
        """
        if not self.is_active(context):
            return False
        state = context.extension("mastery")
        if state.get("finish_settled"):
            return True
        requirement = str(state.get("unmet_requirement") or "")
        if not requirement:
            return False
        state["finish_settled"] = True
        state.pop("unmet_requirement", None)
        workspace = str(
            getattr(getattr(context.runtime, "workspace", None), "root", "") or ""
        )
        try:
            card_done = state.get("card_posted") or state.get("card_tool_used")
            tool_name = _SETTLED_WITH.get(requirement, "")
            if tool_name and card_done:
                return True
            if tool_name:
                from deeptutor.capabilities.mastery import tools

                post = {
                    "mastery_quiz": tools.post_fallback_quiz,
                    "mastery_explain": tools.post_fallback_explain,
                    "mastery_reteach": tools.post_fallback_reteach,
                    "mastery_micro_drill": tools.post_fallback_drill,
                }[tool_name]
                kwargs = self.augment_kwargs(tool_name, {}, context)
                lesson = str(state.pop("lesson_text", "") or "")
                if tool_name in {"mastery_explain", "mastery_reteach"}:
                    kwargs["teaching_text"] = lesson
                elif kwargs["_mastery_wants_teaching"]:
                    kwargs["teaching_text"] = lesson = _strip_prose_quiz(lesson)
                posted = await post(kwargs, requirement=requirement)
                if posted is not None:
                    shown = getattr(posted, "metadata", None) or {}
                    card = shown.get("mastery_explain") or shown.get("mastery_question") or {}
                    on_card = str(
                        card.get("prompt" if tool_name == "mastery_reteach" else "teaching_text") or ""
                    )
                    # A question may bring an older lesson; the reply is not on it then.
                    state["lesson_on_card"] = bool(on_card) and (
                        tool_name == "mastery_explain" or bool(lesson and lesson in on_card)
                    )
                    state["fallback_card_posted"] = True
                    _queue_settled_card(context, tool_name, posted)
                return True
            from deeptutor.learning.question_contract import record_card_recovery

            logger.warning("mastery finish requirement waived: %s", requirement)
            record_card_recovery(
                workspace, outcome="requirement_waived", requirement=requirement
            )
        except Exception:
            logger.warning("mastery settle_finish failed (%s)", requirement, exc_info=True)
        return True

    def final_text_override(self, context: UnifiedContext, final_text: str) -> str | None:
        """End the turn on the card once a question has been posed.

        A posed question used to park the turn inside ``pause_for_user``: the
        runtime moved it to ``waiting_input`` and waited on a reply queue, so
        one conversation held a live turn — and the path's lease — for as long
        as the learner took, which could be forever. Everything they might do
        instead of answering (ask something, come back tomorrow, reload) had to
        be handled as an interruption of that parked turn, and the composer had
        no honest state to show while it was parked.

        Ending here inverts it. The card is this turn's artefact; answering it
        is the next message, exactly like typing one. So the learner may answer,
        ask something else, or walk away, and each is just the next turn —
        which is what makes the conversation feel continuous instead of gated.

        Returning ``""`` and not a sentence is deliberate: the tutor's own prose
        from this round is already published (mastery tool rounds keep their
        learner-facing text), and the question is on the card. There is nothing
        left for the turn to say.
        """
        if not self.is_active(context):
            return None
        state = context.extension("mastery")
        if state.pop("lesson_on_card", False):
            # ``settle_finish`` moved this reply onto the card it posted.
            state["card_posted"] = False
            return ""
        cleaned = _strip_inline_citations(final_text)
        control_state = str(context.metadata.get("mastery_control_state") or "")
        message = _learner_message(context)
        if (
            control_state in {"study_explain", "wrong_reteach", "study_restate"}
            # The answer to a question of their own is not a lesson, and the
            # parts of a lesson are looked for by their Chinese names.
            and (just_goes_on(message) or asks_for_explanation(message))
            and re.search(r"[\u4e00-\u9fff]", cleaned)
        ):
            from deeptutor.learning.teaching_structure import (
                teaching_structure_missing,
                teaching_structure_note,
            )

            note = teaching_structure_note(teaching_structure_missing(cleaned))
            if note:
                return cleaned + f"\n\n> {note}"
        if state.get("fallback_card_posted") and _looks_like_plain_choice_quiz(cleaned):
            # The server posed the real card; a question the model wrote out
            # in prose would sit above it as a second, ungradable one.
            stripped = _strip_prose_quiz(cleaned)
            if stripped != cleaned:
                return stripped
        if cleaned != final_text:
            return cleaned
        if not state.get("card_posted"):
            return None
        if final_text.strip():
            # A tool-less finish round already wrote the answer; the card was
            # posed earlier in the turn and has nothing to override.
            return None
        state["card_posted"] = False
        return ""

    async def _note_help_request(self, context: UnifiedContext, status: dict[str, Any]) -> None:
        """Record help asked for while a question is open, before it is given."""
        from deeptutor.learning.service import LearningService
        from deeptutor.learning.storage import LearningStore

        if not status.get("pending_interaction") or context.metadata.get("mastery_card_answered"):
            return
        try:
            await asyncio.to_thread(
                LearningService(LearningStore()).note_question_help,
                str(status["path_id"]),
                _learner_message(context) or "",
            )
        except Exception:
            logger.warning("Failed to note help on the open question", exc_info=True)

    async def pre_loop(
        self, context: UnifiedContext, stream: Any, *, usage: Any = None
    ) -> PromptBlock | None:
        """Read current state once before the first model call, without an LLM.

        This is a fresh read for this turn, never a session cache. Reuse the
        status tool so objective gates and pending answers have one authority.
        The loop's pre-pass wrapper falls back to the tool on read failure.
        """
        if not self.is_active(context):
            return None
        wrong_answers = await _wrong_answers(context)
        # Until the status is known, a question may be open.
        withheld = _without_answer_keys(wrong_answers)
        without_status = PromptBlock("wrong_answers", withheld) if withheld else None
        if not context.metadata.get("mastery_path_id"):
            return without_status
        from deeptutor.capabilities.mastery.tools import MasteryStatusTool

        binding = (
            context.metadata.get("mastery_path_id"),
            context.metadata.get("mastery_session_mode"),
        )
        result = await MasteryStatusTool().execute(
            **self.augment_kwargs("mastery_status", {}, context)
        )
        if not result.success:
            return without_status
        # A rebind during the read must not seed the new path with old state.
        current = (
            context.metadata.get("mastery_path_id"),
            context.metadata.get("mastery_session_mode"),
        )
        if (
            binding != current
            or json.loads(result.content).get("path_id") != str(binding[0]).strip()
        ):
            return without_status
        payload = json.loads(result.content)
        if payload.get("pending_interaction", {}).get("status") != "answered":
            await self._note_help_request(context, payload)
        # DeepSteam (ADR-0024): this read counts as the turn's lookup of the state.
        context.metadata.setdefault("server_read_tools", []).append("mastery_status")
        control = payload.get("control") if isinstance(payload.get("control"), dict) else {}
        if payload.get("pending_interaction") or control.get("has_pending_question"):
            wrong_answers = withheld
        notes = []
        if control.get("has_pending_question"):
            notes.append(
                "[A question is already on the learner's card] "
                "Answer what they said and leave it open. If their message answers "
                "it, call mastery_grade. Only when they ask for a different question, "
                "pose one with mastery_quiz; it replaces the open one ungraded."
            )
        if payload.get("status") == "empty":
            notes.append(await read_ahead(payload["path_id"], language=context.language))
        notes.append(await self._lesson_brief(context, payload, control))
        state = (
            "[Current-turn mastery_status snapshot]\n"
            "The runtime has already read mastery_status for this turn and active path. "
            "Use this result directly; do not call mastery_status again just to begin. "
            "After a change use the current result's next and instruction if sufficient. "
            "Refresh with mastery_status when the required updated state is missing or uncertain. "
            "Earlier turns' snapshots are historical only.\n"
            + "\n\n".join([result.content, *filter(None, notes)])
        )
        return _LessonSnapshot(
            "mastery_status_snapshot",
            state + ("\n\n" + wrong_answers if wrong_answers else ""),
            len(state),
        )

    async def _lesson_brief(
        self, context: UnifiedContext, payload: dict[str, Any], control: dict[str, Any]
    ) -> str:
        """The textbook passages on the objective this turn is about, or ``""``."""
        step = payload.get("next") if isinstance(payload.get("next"), dict) else {}
        objective_id = str(control.get("objective_id") or step.get("knowledge_point_id") or "")
        objective_name = str(
            control.get("objective_name") or step.get("knowledge_point_name") or ""
        )
        if (
            not objective_id
            or not objective_name
            or control.get("state_id") in {"outline", "module_summary"}
        ):
            return ""
        same = objective_id == step.get("knowledge_point_id")
        try:
            brief, text = await prepare_brief(
                context,
                objective_id=objective_id,
                objective_name=objective_name,
                module_name=str(step.get("module_name") or "") if same else "",
            )
        except Exception:
            logger.warning("The lesson brief could not be prepared", exc_info=True)
            return ""
        context.metadata["mastery_lesson_coverage"] = brief.coverage
        context.metadata["mastery_lesson_brief"] = text
        if control.get("state_id") in _ANSWERS_FROM_THE_BOOK:
            context.metadata["mastery_lesson_excerpts"] = "\n".join(
                excerpt.text for excerpt in brief.excerpts
            )
        return text

    def after_tools(self, context: UnifiedContext, dispatch: Any) -> None:
        """Keep what the tutor read: the card names its sources from it."""
        remember_reading(context, dispatch)

    def pre_loop_seed(self, context: UnifiedContext) -> str:
        """Hand over whatever this turn already settled on the open card.

        A card answer is graded when the turn starts, so by the time the tutor
        reads anything the gate has ruled and the learner can already see the
        verdict on their card. Without this the tutor would open the turn
        looking at a bare "C" with no open question to match it to — and the
        engine would have nothing left to grade, since it is already done.

        So the ruling is stated here as fact, and what is left for the tutor is
        the part only it can do: say what this attempt shows and carry on. A
        declined question is the same story with no verdict in it.
        """
        if not self.is_active(context):
            return ""
        skipped = self._skip_seed(context)
        graded = self._grade_seed(context)
        drilled = self._drill_seed(context)
        return "\n\n".join(part for part in (skipped, graded, drilled) if part)

    def skip_kb_seed(self, context: UnifiedContext) -> bool:
        """Don't pre-search the knowledge base with a card answer.

        The message of a card turn is the learner's pick ("A", "True") or a
        declined question, not a question to look up. The engine grades it
        against the stored key, and the tutor can still call ``rag`` with the
        actual question if it needs the material.
        """
        if not self.is_active(context):
            return False
        meta = context.metadata
        grade = meta.get("mastery_card_grade")
        skip = meta.get("mastery_card_skip")
        return bool(
            meta.get("mastery_card_answered")
            or meta.get("mastery_drill_check")
            or (isinstance(grade, dict) and grade)
            or (isinstance(skip, dict) and skip.get("skipped"))
        )

    def _skip_seed(self, context: UnifiedContext) -> str:
        """State that the learner's declined question is already gone.

        A tutor that does not know the question is gone tends to re-pose it.
        """
        skip = context.metadata.get("mastery_card_skip")
        if not isinstance(skip, dict) or not skip.get("skipped"):
            return ""
        return (
            "[Mastery] The learner declined the open question and the engine has "
            "already dropped it, so do not pose that same question again. Nothing "
            "was graded and no mastery credit was given, so the objective's gate "
            "is exactly where it was. Answer whatever they asked, then continue "
            "from mastery_status.do_next, with a different question when the next "
            "step is one."
        )

    def _drill_seed(self, context: UnifiedContext) -> str:
        """State that the drill the learner just answered has been checked."""
        check = context.metadata.get("mastery_drill_check")
        if not isinstance(check, dict) or not check.get("ruling"):
            return ""
        do_next = next_action(context.metadata.get("mastery_policy"))
        return (
            "[Mastery] The learner answered the practice drill in the conversation and the "
            f"program has checked it. {check['ruling']} It gives no mastery credit. Do not call "
            "mastery_micro_drill_result for it. Say briefly what the answer shows. "
            + (do_next or "Continue from mastery_status.do_next.")
        )

    def _grade_seed(self, context: UnifiedContext) -> str:
        grade = context.metadata.get("mastery_card_grade")
        if not isinstance(grade, dict) or not grade:
            return ""
        result = grade.get("result") if isinstance(grade.get("result"), dict) else {}
        outcome = str(result.get("result") or "")
        verdict = {
            "partial": "partly right",
            "ungraded": "no verdict, because it could not be judged",
        }.get(outcome, "correct" if grade.get("is_correct") else "incorrect")
        learner_answer = str(result.get("learner_answer") or "").strip()
        note = str(result.get("note") or "").strip()
        lines = [
            "[Mastery] The learner answered the open question on its card and the "
            f"engine has already graded it: {verdict}"
            + (f' (they answered "{learner_answer}")' if learner_answer else "")
            + ".",
            *([f"The reason, which their card shows as well: {note}"] if note else []),
            "Their card already shows the verdict, the right answer and the "
            "explanation the question was registered with, so do not restate the "
            "answer key and do not call mastery_grade for it again.",
        ]
        if outcome == "ungraded":
            lines.append(
                "Nothing was recorded against the learner. Say what you make of their "
                "answer, and never call it wrong because it has no verdict."
            )
        step = grade.get("next") if isinstance(grade.get("next"), dict) else {}
        do_next = next_action(
            context.metadata.get("mastery_policy"),
            objective_id=str(step.get("knowledge_point_id") or ""),
            objective_name=str(step.get("knowledge_point_name") or ""),
        ) or "Continue from mastery_status.do_next."
        lines.append(
            (
                "This cleared the objective's gate. Say what the attempt showed. "
                if grade.get("mastered")
                else "The gate is not cleared yet. Say what the attempt showed. "
            )
            + do_next
        )
        return "\n".join(lines)


def _keep_refused_cards(context: UnifiedContext) -> None:
    """Note a card of another step: it did not run, but its lesson is not lost.

    Both dispatchers list the calls the step does not have in ``refused_calls``.
    The tutor may have written a whole lesson on such a card and then only say
    "please answer".
    """
    state = context.extension("mastery")
    objective = str(getattr(context.metadata.get("mastery_policy"), "objective_id", "") or "")
    for name, arguments in state.pop("refused_calls", ()):
        if name not in CARD_TOOL_NAMES or name == "mastery_assess" or state.get("card_posted"):
            continue
        state["card_sent_back"] = name
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                continue
        # A lesson on another objective does not belong on this step's card.
        if isinstance(arguments, dict) and arguments.get("knowledge_point_id") in {None, "", objective}:
            lesson = arguments.get("teaching_text") or arguments.get("remediation_text")
            state["lesson_text"] = lesson_in(lesson) or state.get("lesson_text", "")


def _card_end_marker(context: UnifiedContext) -> Callable[[], None]:
    """Return the callback a card-posing tool calls once its card is posted."""

    def mark() -> None:
        state = context.extension("mastery")
        state["card_posted"] = True
        state["card_tool_used"] = True
        state.pop("card_sent_back", None)

    return mark


def _policy_refresher(context: UnifiedContext) -> Callable[[Any], Any]:
    """Return the callback for a tool that moved the path to another step.

    What may run, what the finish guards demand and which objective the next
    card is for all follow the step, so they change together.
    """

    def refresh(progress: Any) -> Any:
        set_turn_policy(context, progress)
        policy = context.metadata["mastery_policy"]
        context.extension("mastery")["next_kp_required"] = next_step(
            progress, mode=policy.mode
        ).knowledge_point_id
        return policy

    return refresh


def _path_binder(context: UnifiedContext) -> Callable[[str], None]:
    """Return the callback that repoints ``context`` at another path."""
    from deeptutor.learning.models import LearningProgress
    from deeptutor.learning.storage import LearningStore

    def bind(path_id: str) -> None:
        context.metadata["mastery_path_id"] = path_id
        # The objective the next card is for belonged to the other course.
        context.metadata["mastery_next_kp_id"] = ""
        context.extension("mastery").pop("next_kp_required", None)
        set_turn_policy(context, LearningStore().load(path_id) or LearningProgress(book_id=path_id))

    return bind


def _mode_binder(context: UnifiedContext) -> Callable[[str], None]:
    """Return the callback that puts ``context`` into another mode.

    Only the rest of *this* turn is repointed. Persisting the change onto the
    conversation is the runtime's job — a tool cannot reach the session store,
    and a mode that survived only in memory would be forgotten on reload.
    """

    def bind(mode: str) -> None:
        context.metadata["mastery_session_mode"] = mode
        # Read back by the turn runtime after the turn, so the conversation
        # resumes in the mode it ended in rather than the one it began in.
        context.metadata["mastery_session_mode_changed"] = True

    return bind


def _load_playbook(language: str) -> str:
    """Render the tutor playbook from the mastery prompt pack, as one block.

    One source of truth with the tutor loop, which renders these very sections
    as separate foundation blocks: a rule fixed in one place is fixed for both.
    """
    from deeptutor.capabilities.mastery.pipeline import MasteryPromptAssembler
    from deeptutor.services.prompt import get_prompt_manager

    pack = (
        get_prompt_manager().load_prompts(
            module_name="mastery",
            agent_name="mastery_loop",
            language=language,
        )
        or {}
    )
    sections = (
        pack.get("general"),
        pack.get("runtime_policy"),
        *MasteryPromptAssembler(prompts=pack, language=language).teaching_rules(),
    )
    return "\n\n".join(text for section in sections if (text := str(section or "").strip()))


__all__ = ["MasteryLoopCapability"]
