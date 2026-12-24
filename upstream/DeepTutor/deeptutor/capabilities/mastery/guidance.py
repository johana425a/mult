"""Tell the tutor what to do next, in terms of tools it has this turn.

The status, the grade result and the briefing after a card answer all end on
"and now do this". They used to word it separately, and named tools the state
does not offer. The one wording here follows the control plane's own action.
"""

from __future__ import annotations

from typing import Any

from deeptutor.capabilities.mastery.mode import MODE_BUTTONS
from deeptutor.learning.control_plane import (
    LEARNER_STOPS,
    LESSON_FIRST,
    REVIEW_EARLY,
    ROUTE_COMPLETE,
)

_POSE = "pose it with mastery_quiz, last, because that call ends the turn."

_ROUTE_COMPLETE = (
    "This was the last module: every objective on this path is mastered, and its summary "
    "is shown above the conversation. Say so and what the learner can do now. There is no "
    "next module, so do not promise one and pose no question this turn. "
    "They can write that they want another question; "
    f"{MODE_BUTTONS} let them review, or extend the outline."
)

_STOPPING = (
    "The learner has had enough for now. Say in a sentence or two what they did, that it is "
    "saved, and that writing that they want to continue picks up here. A card that is still "
    "open waits for them. Pose no card and ask nothing this turn."
)

_OUTLINE = (
    "Show the learner the outline and ask what they would change. Once they agree, "
    "the lessons begin as soon as they write that they want to start, or press Study "
    f"({MODE_BUTTONS}); tell them so."
)

_ACTIONS = {
    "explain": (
        "Teach{target} and have the learner explain it in their own words, in one "
        "mastery_explain call: the lesson goes in teaching_text, the question in prompt. "
        "That call ends the turn, and text outside the card is not shown."
    ),
    "restate": (
        "Call mastery_explain with kind='restate' so the learner puts{target} into "
        "their own words. Correct choice answers cannot open this gate."
    ),
    "reteach": (
        "Teach the gap in{target} with mastery_reteach. That card is the lesson, so "
        "do not write it out in prose as well."
    ),
    "micro_drill": (
        "If the learner just answered a drill, record it with "
        "mastery_micro_drill_result. Otherwise pose the next one with mastery_micro_drill."
    ),
    "assess": (
        "If the learner's message explains{target}, judge it with mastery_assess. If "
        "they ask for more teaching, teach and call mastery_explain again."
    ),
    "ack_summary": (
        "This module is finished and its summary is shown above the conversation. Say "
        "briefly what the learner can do now. The next module opens when they press the "
        "button on the summary or simply write that they want to continue; tell them so. "
        "Writing how many more questions they want practises this module instead. "
        "Pose no question this turn."
    ),
    "ack_review": (
        "Nothing needs reviewing now. Say so, that writing how many more questions they "
        f"want is enough to go on practising, and that {MODE_BUTTONS} lead back to studying."
    ),
}


def next_action(control: Any, *, objective_id: str = "", objective_name: str = "") -> str:
    """What the control state asks of the tutor now, or ``""`` when nothing."""
    action = str(getattr(control, "pending_action", "") or "")
    kp_id = str(getattr(control, "objective_id", "") or "") or objective_id
    name = str(getattr(control, "objective_name", "") or "") if kp_id else ""
    if kp_id == objective_id and objective_name:
        name = objective_name
    if LEARNER_STOPS in (getattr(control, "blockers", ()) or ()):
        if getattr(control, "state_id", "") == "micro_drill":
            return (
                "Pause this drill. In the learner's language, acknowledge the pause and "
                "explain that the remaining correction steps are saved and a formal quiz "
                "is not available at this step. They may resume later, defer this objective "
                "or switch goals. Do not change the goal or defer it without their request. "
                "Ask nothing and pose no card this turn."
            )
        return _STOPPING
    target = f" 「{name}」 (knowledge_point_id={kp_id})" if name and kp_id else " this objective"
    if getattr(control, "state_id", "") == "outline":
        return _OUTLINE
    if action == "ack_summary" and ROUTE_COMPLETE in (getattr(control, "blockers", ()) or ()):
        return _ROUTE_COMPLETE
    if action != "quiz":
        return _ACTIONS.get(action, "").format(target=target)
    blockers = getattr(control, "blockers", ()) or ()
    if REVIEW_EARLY in blockers:
        return (
            "No other review is due now, so this is extra practice. Say so, and that "
            f"{MODE_BUTTONS} lead back to studying. The next question is on{target}: {_POSE}"
        )
    if getattr(control, "state_id", "") == "chapter_test":
        return (
            "Every objective of this module is mastered. One question on"
            f"{target} closes it: {_POSE}"
        )
    if getattr(control, "state_id", "") == "diagnostic":
        return (
            "The course opens with a few questions, one each on different objectives, to see "
            "what the learner already knows. Say so before the first, and that not knowing is "
            f"fine. The next one is on{target}, without a lesson: {_POSE}"
        )
    if LESSON_FIRST in blockers:
        return (
            f"The learner has to be taught{target} first, on the same card as the question: "
            "the lesson goes in teaching_text of mastery_quiz, last, because that call ends "
            "the turn, and text outside the card is not shown."
        )
    return f"The next question is on{target}: {_POSE}"


__all__ = ["next_action"]
