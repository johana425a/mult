"""Deterministic answer grading + coarse error classification for Mastery Path."""

from __future__ import annotations

from difflib import SequenceMatcher
import re
from typing import TYPE_CHECKING

from deeptutor.learning.requests import (
    asks_for_micro_drill,
    asks_for_practice,
    asks_for_question,
    just_goes_on,
    just_leaves,
)

if TYPE_CHECKING:
    from deeptutor.learning.models import ErrorType


# Characters and words that turn a statement into a different or opposite one.
# A near-match that differs in any of them is not a typo of the right answer.
_CONTRAST_CHARS = frozenset(
    "不无非未没否有增减升降高低多少大小强弱快慢长短正负阴阳内外上下前后左右进出入"
    "激活抑制促阻氧化还原合成分解顺逆吸放开关显隐酸碱亲疏先始终单双"
)
_NEGATION_WORDS = frozenset({"not", "no", "non", "never", "without", "cannot", "neither", "nor"})
_CONTRAST_PREFIXES = (
    ("hyper", "hypo"), ("intra", "extra"), ("intra", "inter"), ("endo", "exo"),
    ("pre", "post"), ("up", "down"), ("in", "de"), ("in", "ex"), ("anti", ""),
    ("un", ""), ("in", ""), ("ir", ""), ("im", ""), ("non", ""),
)
_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
# A minus sign belongs to the number only where no value precedes it, so the
# range "36-38" is two positive numbers and "-70 mV" is a negative one.
_NUMBER_RE = re.compile(r"(?:(?<![\w.)])-)?\d+(?:\.\d+)?")


# Placed before a phrase: the phrase is not being denied ("不需要引物" does not say "需要引物").
_NOT_NEGATED = r"(?<![不非无未没])(?<!没有)(?<!not )(?<!non-)(?<!n't )"

# Replies that acknowledge, skip or give up instead of explaining.
_NOT_AN_EXPLANATION_RE = re.compile(
    r"(?:我|已经|都|全部?|好像|应该|大概|这个|这题|完全|也|就|了|的|吧|啊|呢|哦|嗯|好|行|可以|是|对|"
    r"懂|明白|理解|看懂|学会|会|掌握|知道|清楚|记住|没问题|继续|下一?个?题?|跳过|直接|算我?过|通过|"
    r"不|没有?|太|难|忘|答案|给我|讲|再|请|"
    r"ok(?:ay)?|yes|yep|i|got|it|understand|understood|know|this|already|next|continue|skip|pass|"
    r"me|please|don'?t|no|idea|sure|fine|good|done|the|now|move|on)+",
    re.IGNORECASE,
)
_GIVES_UP_RE = re.compile(
    r"不会|不知道|不懂|不明白|不清楚|不理解|忘了|忘记|想不起|答不(?:出|上)|说不(?:出|上)|没学过|"
    r"\b(?:no idea|(?:don'?t|do not) (?:know|remember|understand)|forgot)\b",
    re.IGNORECASE,
)
_ASKS_RE = re.compile(
    r"什么|为何|怎么|怎样|如何|哪|谁|多少|几|是不是|能不能|可不可以|"
    r"\b(?:what|why|how|which|who|when|where|can you|could you)\b",
    re.IGNORECASE,
)
_HELP_RE = re.compile(
    r"提示|线索|答案(?!是|为|选|应|[：:])|解析|解释|讲|教我|思路|帮我|帮忙|分析|对吗|对不对|"
    r"\b(?:hint|clue|help|answer(?! is|:)|explain|solve|walk me)\b",
    re.IGNORECASE,
)
_TEACH_ME_RE = re.compile(
    r"\s*(?:请|再|先|能不能|能|可以|可否|麻烦|你|给我|帮我|详细|please|can you|could you|\s)*"
    r"(?:讲讲|讲解|讲一|教我|教教我|(?:解释|说明)(?:一下|下|清楚)|explain|teach\s+me|walk\s+me\s+through)",
    re.IGNORECASE,
)
#: A longer message says something of its own, whatever it also asks for.
_LONGEST_REQUEST = 30
_WORDS_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]|[^\W_]+(?:'[^\W_]+)?")


def _only_asks(message: str) -> bool:
    """Whether every sentence of *message* is a question put to the tutor."""
    sentences = [s for s in re.findall(r"[^。.!！?？\n]+[。.!！?？]?", message) if s.strip()]
    return bool(sentences) and all(
        s.rstrip().endswith(("?", "？")) and _ASKS_RE.search(s) for s in sentences
    )


def _requests_a_card(message: str) -> bool:
    """Whether the learner asks for a lesson or a question, as card buttons do."""
    return bool(
        _TEACH_ME_RE.match(message)
        or asks_for_question(message)
        or asks_for_practice(message)
        or asks_for_micro_drill(message)
    )


def is_explanation(message: str) -> bool:
    """Whether the learner's message explains something a tutor could judge.

    Saying "I understand", asking for something or giving up is not an explanation.
    """
    words = _WORDS_RE.findall(message)
    return (
        len(words) >= 4
        and not just_goes_on(message)
        and not just_leaves(message)
        and not (len(words) <= _LONGEST_REQUEST and _requests_a_card(message))
        and not _NOT_AN_EXPLANATION_RE.fullmatch("".join(words))
        and not _only_asks(message)
    )


def copies_lesson(message: str, lesson: str) -> bool:
    """Whether most of an explanation is lifted from the lesson word for word.

    For a lesson on the very card being answered. Sharing its terms is natural;
    runs of eight words or characters for four fifths of the answer show that
    the learner can copy. Without the lesson in view the same words are recall.
    """
    run = 8
    words = [word.casefold() for word in _WORDS_RE.findall(message)]
    taught = [word.casefold() for word in _WORDS_RE.findall(lesson)]
    if len(words) < run:
        return False
    runs = {tuple(taught[i : i + run]) for i in range(len(taught) - run + 1)}
    copied: set[int] = set()
    for i in range(len(words) - run + 1):
        if tuple(words[i : i + run]) in runs:
            copied.update(range(i, i + run))
    return len(copied) >= 0.8 * len(words)


def gives_up(message: str) -> bool:
    """Whether the learner answers a request to explain with "I don't know"."""
    return not is_explanation(message) and bool(_GIVES_UP_RE.search(message))


def asks_for_help(message: str) -> bool:
    """Whether the learner turns to the tutor instead of answering."""
    return bool(
        _HELP_RE.search(message) or _ASKS_RE.search(message) or _GIVES_UP_RE.search(message)
    )


def said_by_learner(answer: str, message: str) -> bool:
    """Whether *answer* is what *message* states, not a paraphrase or a denial of it."""

    def squeeze(text: str) -> str:
        return " ".join(text.casefold().split())

    wanted = squeeze(answer)
    return bool(wanted) and bool(
        re.search(_NOT_NEGATED + re.escape(wanted), squeeze(message))
    )


def _changes_meaning(user: str, expected: str) -> bool:
    """Whether two similar answers differ in a number, a negation or a contrast."""
    user, expected = (text.replace("\u2212", "-") for text in (user, expected))
    if _NUMBER_RE.findall(user) != _NUMBER_RE.findall(expected):
        return True
    for op, a1, a2, b1, b2 in SequenceMatcher(None, user, expected, False).get_opcodes():
        if op != "equal" and _CONTRAST_CHARS.intersection(user[a1:a2] + expected[b1:b2]):
            return True
    ours, theirs = (_WORD_RE.findall(text) for text in (user, expected))
    if [w for w in ours if w in _NEGATION_WORDS] != [w for w in theirs if w in _NEGATION_WORDS]:
        return True
    for op, a1, a2, b1, b2 in SequenceMatcher(None, ours, theirs, False).get_opcodes():
        if op != "replace":
            continue
        for left, right in zip(ours[a1:a2], theirs[b1:b2]):
            for one, other in _CONTRAST_PREFIXES:
                if (
                    left.startswith(one)
                    and right.startswith(other)
                    and left[len(one) :] == right[len(other) :]
                ) or (
                    right.startswith(one)
                    and left.startswith(other)
                    and right[len(one) :] == left[len(other) :]
                ):
                    return True
    return False


def grade_answer(user_answer: str, expected_answer: str, question_type: str = "short") -> bool:
    """Grade user answer against expected answer.

    Args:
        user_answer: The user's submitted answer.
        expected_answer: The stored expected answer.
        question_type: One of "choice", "short", "open".

    Returns:
        True if answer is correct.
    """
    user = user_answer.strip().lower()
    expected = expected_answer.strip().lower()

    if not expected:
        return False

    if question_type == "choice":
        user_norm = user.replace(" ", "")
        expected_norm = expected.replace(" ", "")
        return user_norm == expected_norm

    if question_type == "short":
        if user == expected:
            return True
        if len(expected) <= 30:
            # Tolerate a typo, never a changed number or a reversed meaning.
            return SequenceMatcher(
                None, user, expected
            ).ratio() >= 0.85 and not _changes_meaning(user, expected)
        return False

    if question_type == "open":
        keywords = [k.strip() for k in re.split(r"[,;\uff0c\uff1b\u3002\n]+", expected) if k.strip()]
        if not keywords:
            return False
        matched = sum(1 for kw in keywords if re.search(_NOT_NEGATED + re.escape(kw), user))
        return matched / len(keywords) >= 0.6

    return False


def classify_error(user_answer: str) -> ErrorType:
    """Coarse error classification for a wrong answer.

    A blank answer signals the student did not know (metacognitive); anything
    else is treated as a wrong application. The richer four-type taxonomy is
    assigned later by the LLM in the error-diagnosis stage.
    """
    from deeptutor.learning.models import ErrorType

    return ErrorType.METACOGNITIVE if not user_answer.strip() else ErrorType.APPLICATION_ERROR


__all__ = [
    "asks_for_help",
    "classify_error",
    "gives_up",
    "grade_answer",
    "is_explanation",
    "said_by_learner",
]
