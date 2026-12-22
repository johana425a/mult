"""What the learner is asking for, read from their own message.

The mastery loop uses these to decide which card a turn may not end without.
A word alone is not a request: "先出题，不要先讲解" names an explanation to
refuse it, and an objective called "解释方差" is not asking for one. Each
message is therefore read clause by clause, without quoted names, and a word
that is negated in its clause does not count.
"""

from __future__ import annotations

import re

_QUOTED_RE = re.compile(r"「[^」]*」|『[^』]*』|《[^》]*》|“[^”]*”|\"[^\"\n]*\"")
_CLAUSE_RE = re.compile(
    r"[，,。；;！!？?：:\n]|(?<=\w)\.(?=\s|$)|然后|接着|而不|\b(?:then|but|and then)\b",
    re.IGNORECASE,
)
# "不要只讲解" asks for more than an explanation, so it does not refuse one.
_NEGATION_RE = re.compile(
    r"(?:不要|不用|不必|不需要|不想|不再|无需|无须|先不|先别|跳过|省略|少来"
    r"|(?<![区特分类级个识辨性差])别(?![的人处]))(?!只|仅)"
    r"|\b(?:don['’]?t|do\s+not|without|no\s+need|not|skip|instead\s+of|rather\s+than|no\s+more)\b"
    r"(?!\s+(?:only|just))",
    re.IGNORECASE,
)

_EXPLANATION_RE = re.compile(
    r"(?:讲解|解释)(?!了)|讲讲|讲清|讲一|再讲|讲起|先讲|教我|教教我"
    r"|\b(?:explain|teach\s+me|walk\s+me\s+through)\b",
    re.IGNORECASE,
)
_QUESTION_RE = re.compile(
    r"出题|考我|考考我|测我|测测我|考一[遍次下]|(?:下|换)一?[道个]?题|换一道"
    r"|(?:出(?![现处自错])|来(?![自做])|给我|问我|让我做|想做)[^这那该错]{0,12}?"
    r"(?:选择题|判断题|测验|小测|[一两二三几\d]\s*[道个]?题|[一两二三几]道)"
    r"|\bquiz\s+me\b|\btest\s+me\b"
    r"|\b(?:ask|give|start\s+with|pose)\b.{0,24}?\b(?:question|quiz)\b"
    r"|\banother\s+question\b",
    re.IGNORECASE,
)
_ANOTHER_QUESTION_RE = re.compile(
    r"换一?道|换一?个?(?=题|问题|\s*$)|另外?(?:出|来|一?[道个])|别的题|下一[道个]?题"
    r"|\b(?:another|a\s+different|a\s+new|the\s+next)\s+(?:question|one)\b",
    re.IGNORECASE,
)
_WRITTEN_QUESTION_RE = re.compile(r"问答题|简答题|论述题|解答题|\bessay\b", re.IGNORECASE)
_PRACTICE_RE = re.compile(
    r"变式|再练|同考点|\bmastery_practice\b"
    r"|\b(?:practice|variant)\s+(?:question|problem|exercise)s?\b",
    re.IGNORECASE,
)
_MICRO_DRILL_RE = re.compile(
    r"只补|错点|微练习|\bmastery_micro_drill\b|\bmicro[\s-]?drills?\b", re.IGNORECASE
)
_DRILL_ANSWER_RE = re.compile(r"\bmastery_micro_drill_result\b", re.IGNORECASE)
# "开始" by itself only counts when it is the whole clause: "开始调整第二章" is
# still about the outline.
_START_STUDYING_RE = re.compile(
    r"开始(?:学(?!习?目标|习?路线|习?计划)|上课|讲课|第一|练习|答题)|(?:进入|切换到|去|直接)学习"
    r"|^\s*(?:好的?|行|可以|那就?|那么|现在|我们|咱们|就)*\s*开始(?:吧|了|啦)?\s*$"
    r"|\b(?:start|begin)\s+(?:learning|studying|the\s+(?:lessons?|course|first))\b"
    r"|\blet['’]?s\s+(?:start|begin|study|learn)\b(?!\s+(?:by|with)\s+(?:chang|edit|add|remov))",
    re.IGNORECASE,
)
_WHEN_OR_WHY_RE = re.compile(r"什么时候|何时|为什么|为何|\b(?:when|why|how)\b", re.IGNORECASE)
_GO_ON_RE = re.compile(
    r"继续|下一|往下|接着学|开始|出发|学新"
    r"|\b(?:continue|next|go\s+on|move\s+on|carry\s+on|keep\s+going|start|proceed)\b",
    re.IGNORECASE,
)


def _asks(
    message: str | None, wanted: re.Pattern[str], *, unless: re.Pattern[str] | None = None
) -> bool:
    text = _QUOTED_RE.sub(" ", str(message or ""))
    for clause in _CLAUSE_RE.split(text):
        if unless is not None and unless.search(clause):
            continue
        for match in wanted.finditer(clause):
            if not _NEGATION_RE.search(clause[: match.start()]):
                return True
    return False


def asks_for_explanation(message: str | None) -> bool:
    """Whether the learner asks to be taught before they are tested."""
    return _asks(message, _EXPLANATION_RE)


def asks_for_question(message: str | None) -> bool:
    """Whether the learner asks for a question they answer on a card."""
    return _asks(message, _QUESTION_RE, unless=_WRITTEN_QUESTION_RE)


def asks_for_another_question(message: str | None) -> bool:
    """Whether the learner wants a different question than the one on their card."""
    return _asks(message, _ANOTHER_QUESTION_RE)


def asks_to_start_studying(message: str | None) -> bool:
    """Whether the learner says the outline is done and the lessons may begin."""
    return _asks(message, _START_STUDYING_RE, unless=_WHEN_OR_WHY_RE)


def asks_for_practice(message: str | None) -> bool:
    """Whether the learner asks for an ungraded variant of the last question."""
    return not answers_micro_drill(message) and _asks(message, _PRACTICE_RE)


def asks_for_micro_drill(message: str | None) -> bool:
    """Whether the learner asks for the next drill on what they got wrong."""
    return not answers_micro_drill(message) and _asks(message, _MICRO_DRILL_RE)


def answers_micro_drill(message: str | None) -> bool:
    """Whether the message carries the pick made on a micro-drill card."""
    return bool(_DRILL_ANSWER_RE.search(str(message or "")))


def asks_to_go_on(message: str | None) -> bool:
    """Whether the learner wants the next step, whatever it is.

    A finished module has no more questions, so asking for one is asking to go
    on. Asking for an explanation is not: it may be about what they just did.
    """
    return asks_for_question(message) or _asks(message, _GO_ON_RE)


__all__ = [
    "answers_micro_drill",
    "asks_for_another_question",
    "asks_for_explanation",
    "asks_for_micro_drill",
    "asks_for_practice",
    "asks_for_question",
    "asks_to_go_on",
    "asks_to_start_studying",
]
