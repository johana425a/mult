"""Public, stable views of pending mastery questions.

The persisted :class:`~deeptutor.learning.models.PendingQuestion` contains the
server-only expected answer. This module projects it into the smaller contract
that is safe to give to the tutor model and interactive clients. It also owns
the pure multiple-choice translations shared by registration, presentation,
and grading, so all three boundaries use the same immutable label/body map.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Any

from deeptutor.utils.text_display import (
    decode_escaped_unicode_for_display,
    inline_formatting_markers,
)

if TYPE_CHECKING:
    from deeptutor.learning.models import PendingQuestion


OPTION_PREFIX_RE = re.compile(r"^\s*([A-Z])\s*[.:\uff1a\u3001)\uff09-]\s*(.+)$", re.IGNORECASE | re.DOTALL)


# What a tutor once wrote in place of the answer. Nothing can be graded with it.
_ELSEWHERE = ("沿用原题", "原题答案", "同上", "见原题", "原题的标准答案")

_GENOTYPE_RE = re.compile(r"(?:([a-z])\1)+", re.IGNORECASE)


def answer_key_is_elsewhere(expected: object) -> bool:
    """Whether the stored answer only points at the answer of another question."""
    return any(marker in str(expected or "") for marker in _ELSEWHERE)


def positional_label(index: int) -> str:
    """The label an option carries by its position: A, B, C, … then 27, 28, …"""
    return chr(ord("A") + index) if index < 26 else str(index + 1)


def _option_texts(options: list[str]) -> list[str]:
    return [text for text in (str(raw or "").strip() for raw in options) if text]


def _split_labelled(texts: list[str]) -> tuple[list[str], list[str]] | None:
    """``(labels, bodies)`` when every option carries a single-letter prefix."""
    labels: list[str] = []
    bodies: list[str] = []
    for text in texts:
        if len(text) == 1 and text.isalnum():
            # Legacy rows persisted the bare labels themselves.
            labels.append(text.upper())
            bodies.append(text)
            continue
        match = OPTION_PREFIX_RE.match(text)
        if match is None:
            return None
        labels.append(match.group(1).upper())
        bodies.append(match.group(2).strip())
    return labels, bodies


def option_label_intent(options: list[str]) -> list[str] | None:
    """The A/B/C labels the caller *meant* to give, or ``None`` if unlabelled.

    "Meant to" is decided by two things together: every option carries a
    single-letter prefix, and the first one is ``A``. A leading letter alone is
    not evidence — ``"x - 1 = 0"`` matches the prefix pattern and would
    otherwise register as option ``X`` with the body ``"1 = 0"``, which is how
    a maths question ended up with mislabelled and (once two options collided
    on one letter) duplicated choices.

    The returned labels may still be malformed — repeated or skipping a letter.
    :func:`parse_options` reads those positionally so nothing is lost, and
    registration rejects them so the model fixes the question instead.
    """
    split = _split_labelled(_option_texts(options))
    if split is None:
        return None
    labels, _ = split
    return labels if labels and labels[0] == "A" else None


def canonical_labels(count: int) -> set[str]:
    """The label set a well-formed *count*-option question must carry."""
    return {positional_label(index) for index in range(count)}


def parse_options(options: list[str]) -> dict[str, str]:
    """Map persisted option strings to their stable ``{label: body}`` form."""
    texts = _option_texts(options)
    split = _split_labelled(texts)
    if split is not None:
        labels, bodies = split
        if labels[:1] == ["A"] and set(labels) == canonical_labels(len(labels)):
            return dict(zip(labels, bodies, strict=True))
    return {positional_label(index): text for index, text in enumerate(texts)}


def has_option_bodies(options: dict[str, str]) -> bool:
    """Whether a choice map holds real answer text, not only A/B/C labels."""
    return len(options) >= 2 and all(
        value.strip() and value.strip().upper() != key.upper() for key, value in options.items()
    )


def _clean_answer_body(value: str) -> str:
    """Fold whitespace, case, and benign Markdown/LaTeX wrapper tokens."""
    text = str(value or "")
    parts = []
    offset = 0
    for start, end in sorted(inline_formatting_markers(text).items()):
        parts.append(text[offset:start])
        offset = end
    parts.append(text[offset:])
    return _squeezed("".join(parts))


def option_key(body: str) -> str:
    """What two option bodies share when they are the same answer.

    Spacing never tells answers apart, and neither does the case of a word. In
    a symbol it does: AA, Aa and aa are three genotypes, mg and Mg a unit and
    an element. A symbol is a body of at most three different letters, or a
    genotype of any length.
    """
    text = "".join(str(body or "").split())
    letters = {char.casefold() for char in text if char.isascii() and char.isalpha()}
    return text if len(letters) <= 3 or _GENOTYPE_RE.fullmatch(text) else text.casefold()


def _exact_option(answer: str, options: dict[str, str]) -> str:
    """The label of the one option written exactly like *answer*."""
    needle = "".join(str(answer or "").split())
    same = [label for label, body in options.items() if "".join(str(body).split()) == needle]
    return same[0] if needle and len(same) == 1 else ""


def resolve_answer(answer: str, options: dict[str, str]) -> str:
    """Resolve a label, labelled option, or unique body to its stable label."""
    candidate = str(answer or "").strip()
    if not candidate:
        return ""

    key = candidate.upper()
    if key in options:
        return key
    exact_label = _exact_option(candidate, options)
    if exact_label:
        return exact_label

    prefix_match = OPTION_PREFIX_RE.match(candidate)
    if prefix_match and prefix_match.group(1).upper() in options:
        return prefix_match.group(1).upper()

    needle = candidate.casefold()
    exact = [label for label, text in options.items() if text.casefold() == needle]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return ""

    if not _squeezed(candidate).strip("*_`$") or not _clean_answer_body(candidate):
        return ""
    for normalize in (_squeezed, _clean_answer_body):
        normalized = normalize(candidate)
        matches = [label for label, text in options.items() if normalize(text) == normalized]
        if matches:
            return matches[0] if len(matches) == 1 else ""

    # Keep legacy fragments without turning a wrapped variable into a substring
    # of an unrelated option (for example, $e$ into "the derivative").
    contained = [label for label, text in options.items() if needle in text.casefold()]
    return contained[0] if len(contained) == 1 else ""


def _squeezed(value: str) -> str:
    """Case-folded with all whitespace removed, for comparing formulas."""
    return "".join(str(value or "").split()).casefold()


def _mentioned_labels(text: str, labels: Iterable[str]) -> list[str]:
    """Labels named in *text* as standalone tokens, not inside another word.

    ``\\b`` is useless here: Chinese is word-character too, so ``"选C"`` has no
    word boundary before the ``C``. The guard is therefore "not glued to
    another latin letter or digit", which accepts ``选C`` / ``答案是 C`` /
    ``C。`` and rejects the ``C`` inside ``ABC``.
    """
    return [
        label
        for label in labels
        if re.search(rf"(?<![0-9A-Za-z]){re.escape(label)}(?![0-9A-Za-z])", text, re.IGNORECASE)
    ]


_PICK_WORDS = (
    r"(?:\b(?:answer(?:\s+is)?|choose|pick|select|think(?:\s+it(?:'s|\s+is))?|go\s+with)"
    r"\s*(?:option\s*)?|(?:答案(?:是|为)?|我?选(?:择)?|应该是|我觉得是)\s*)"
)


def _clauses(text: str) -> list[str]:
    return re.split(r"[，。,.；;!！\n]|但是?|\bbut\b", text, flags=re.IGNORECASE)


def _picked_labels(text: str, labels: Iterable[str]) -> list[str]:
    """Labels the learner says they pick, clause by clause.

    Ruling an option out ("不选 C", "I wouldn't pick C") is the opposite of
    choosing it, so a clause that says no picks nothing.
    """
    clauses = [
        clause
        for clause in _clauses(text)
        if not re.search(
            r"(?:不|没|别)[^选]{0,4}选|"
            r"(?:n't|\bnot|\bnever)\s+(?:\w+\s+)?(?:choose|pick|select|go\s+with)\b",
            clause,
            re.IGNORECASE,
        )
    ]
    return [
        label
        for label in labels
        if any(
            re.search(rf"{_PICK_WORDS}{re.escape(label)}(?![0-9A-Za-z])", clause, re.IGNORECASE)
            for clause in clauses
        )
    ]


def _rules_out(text: str, label: str) -> bool:
    """Whether *text* names *label* only to reject it: ``不选B``, ``not B``.

    Naming the one option the learner excluded is the opposite of picking it.
    """
    return any(
        re.search(
            rf"(?:(?:不|别|没有?|排除)(?:应该|会|能|想|要|可能)?(?:是|选(?:择)?){{0,2}}|"
            rf"\b(?:not|isn't|don't|doesn't|won't|never|except|exclude)\b.{{0,20}}?)"
            rf"\s*{re.escape(label)}(?![0-9A-Za-z])",
            clause,
            re.IGNORECASE,
        )
        for clause in _clauses(text)
    )


def resolve_choice_submission(answer: str, options: dict[str, str]) -> str:
    """Resolve a learner submission to the option label it picked, or ``""``.

    A learner typing into the composer instead of tapping the card writes
    ``"选C"``, ``"答案是 C"`` or the option body itself — none of which the
    label-only comparison could read, so a correct answer was graded wrong.
    Every form that identifies exactly ONE option is accepted; anything
    ambiguous (two labels named, a body fragment matching several) resolves to
    nothing, which the caller must treat as "unreadable", never as wrong.

    Registration stays separately forgiving of a model-supplied body fragment
    through :func:`resolve_answer`.
    """
    candidate = str(answer or "").strip()
    if not candidate:
        return ""
    key = candidate.upper()
    if key in options:
        return key
    exact_label = _exact_option(candidate, options)
    if exact_label:
        return exact_label
    prefix_match = OPTION_PREFIX_RE.match(candidate)
    if prefix_match and prefix_match.group(1).upper() in options:
        return prefix_match.group(1).upper()
    needle = _squeezed(candidate)
    exact = [label for label, body in options.items() if _squeezed(body) == needle]
    if len(exact) == 1:
        return exact[0]
    mentioned = _mentioned_labels(candidate, options)
    if len(mentioned) > 1:
        # "Ruling out A, I pick B" names two options and still picks one.
        mentioned = _picked_labels(candidate, mentioned)
    if len(mentioned) != 1 or _rules_out(candidate, mentioned[0]):
        return ""
    return mentioned[0]


#: "..., right?" after a pick. It asks for the verdict that grading gives.
_CONFIRM_RE = re.compile(
    r"(?:这样)?(?:(?:对|是|行|可以|正确)(?:不对|不是|不行|[吗么吧])\s*[?？]*|"
    r"\b(?:right|correct)\s*[?？]+)$",
    re.IGNORECASE,
)
#: Words after "B:" that ask about the option or reject it.
_DISCUSSES_RE = re.compile(
    r"[?？吗]|么\s*$|什么|为何|怎么|怎样|如何|哪|区别|意思|讲|解释|说说|提示|"
    r"不懂|没懂|不明白|不知道|我不会|是不是|能不能|"
    r"\b(?:why|what|how|which|can|could|would|explain|mean|hint|help)\b|"
    r"^(?:选项|项|是|就是|肯定|应该|明显|is|\s)*(?:不对|不是|错|排除|wrong\b|not\b)",
    re.IGNORECASE,
)
#: A clause that wonders about a pick, or tells of an earlier one.
_NO_COMMITMENT_RE = re.compile(
    r"吗|么\s*$|是不是|是否|能不能|可不可以|要不要|该不该|怎样|哪|如果|假如|要是|"
    r"上一?[题次]|刚才|刚刚|之前|昨天|\b(?:if|earlier|last\s+(?:time|one|question))\b",
    re.IGNORECASE,
)
#: "a" as the article: "I pick a harder one" names no option.
_ARTICLE_RE = re.compile(
    r"(?<![0-9A-Za-z])a\s+(?!(?:because|since|as|and|but|or|is|for|then|please)\b)[A-Za-z]"
)


def _labels_an_answer(match: re.Match[str], body: str, options: dict[str, str]) -> bool:
    """Whether "B: ..." gives option B, and does not ask about it.

    Everything that began with a letter and a mark was an answer once, so
    "D-氨基酸是什么" was graded as option D.
    """
    said, wanted = _squeezed(match.group(2)), _squeezed(body)
    if wanted.startswith(said) or len(said) > 1 and said in wanted:
        return True
    if match.string[match.end(1) : match.start(2)].strip() == "-":
        return False
    return not _DISCUSSES_RE.search(match.group(2)) and not _mentioned_labels(
        match.group(2), options
    )


def is_readable_choice_answer(answer: str, options: list[str] | dict[str, str]) -> bool:
    """Whether *answer* identifies exactly one option on a choice question.

    Composer text that is a clarifying question (or otherwise unmappable) must
    not be treated as a committed pick — see mastery gate stall #1004.
    """
    option_map = parse_options(options) if isinstance(options, list) else options
    if not option_map:
        return False
    candidate = str(answer or "").strip()
    confirm = _CONFIRM_RE.search(candidate)
    stated = candidate[: confirm.start()].rstrip(" ,，、。") if confirm else ""
    if stated and not _CONFIRM_RE.search(stated) and is_readable_choice_answer(stated, option_map):
        # "B 对吗" only asks. "我选 B 对吗" and "B，对吗" pick.
        picked = resolve_choice_submission(stated, option_map)
        return bool(_picked_labels(stated, [picked])) or candidate[len(stated)] in ",，、。"
    resolved = resolve_choice_submission(candidate, option_map)
    if not resolved:
        return False

    # Exact labels (optionally followed by declarative punctuation), labelled
    # answers, and exact option bodies are unambiguous without extra wording.
    if re.fullmatch(rf"{re.escape(resolved)}[\u3002.!\uff01]?", candidate, re.IGNORECASE):
        return True
    prefix_match = OPTION_PREFIX_RE.match(candidate)
    if (
        prefix_match
        and prefix_match.group(1).upper() == resolved
        and _labels_an_answer(prefix_match, option_map[resolved], option_map)
    ):
        return True
    body = _squeezed(option_map[resolved])
    if body and _squeezed(candidate) in (body, resolved.casefold() + body):
        return True

    # The label and the reason for it: "B, because it makes protein". The reason
    # may hold words such as "how", so this comes before the question check.
    if "?" not in candidate and "？" not in candidate and re.match(
        rf"{re.escape(resolved)}\s*[,，:：、]?\s*(?:因为|because\b|since\b)",
        candidate,
        re.IGNORECASE,
    ):
        return True

    # Merely mentioning one label is not an answer. In particular, questions
    # such as "why is B wrong?" used to resolve to B and freeze the gate.
    if re.search(
        r"[?？]|\b(?:why|what|how|can|could|would|explain)\b|"
        r"(?:为什么|为何|怎么|如何|什么|解释一下|请解释)",
        candidate,
        re.IGNORECASE,
    ):
        return False
    if resolved == "A" and _ARTICLE_RE.search(candidate):
        return False
    said = "\n".join(c for c in _clauses(candidate) if not _NO_COMMITMENT_RE.search(c))
    return _picked_labels(said, [resolved]) == [resolved]


_BRACKETS = str.maketrans(dict.fromkeys("()（）[]【】", " "))
#: What turns an option into a question about it.
_QUESTION_FRAME_RE = re.compile(
    r"^(?:那|就|答案|应该|难道|会|不|是)+|(?:对|是)?[吗吧么呢啊]?[\s?？。!！]*$|"
    r"^(?:so\s+)?(?:is|isn't)\s+(?:it|this|the\s+answer)\s+",
    re.IGNORECASE,
)


def is_typed_choice(message: str, options: dict[str, str]) -> bool:
    """Whether a composer message picks one option rather than discussing it."""
    if is_readable_choice_answer(message, options):
        return True
    label = resolve_choice_submission(message, options)
    return bool(label) and bool(
        re.fullmatch(
            rf"\s*(?:我|那|应该|觉得|认为|答案|正确|是|就|选项?|选择|的|为|[:：,，\s])*{re.escape(label)}"
            r"(?:选项|吧|啊|呢|了|项|[。.!！\s])*",
            message.translate(_BRACKETS),
            re.IGNORECASE,
        )
    )


def asks_about_options(message: str, options: dict[str, str]) -> bool:
    """Whether a message that picks nothing puts an option to the tutor: "是 B 吗".

    The reply may rule that option in or out, so what the learner picks next
    does not show what they knew.
    """
    if is_typed_choice(message, options):
        return False
    text = re.sub(r"(?<![0-9A-Za-z])a(?=\s+[a-z])", " ", message)
    if _mentioned_labels(text, options):
        return True
    if not re.search(r"[?？吗]|[么吧]\s*$|是不是|还是|\bor\b", message, re.IGNORECASE):
        return False
    named = _squeezed(_QUESTION_FRAME_RE.sub("", message))
    bodies = [body for body in map(_squeezed, options.values()) if len(body) > 1]
    return any(body in named or len(named) > 1 and named in body for body in bodies)


@dataclass(frozen=True, slots=True)
class PublicPendingOption:
    """One learner-visible option; ``id`` and ``label`` are intentionally stable."""

    id: str
    label: str
    body: str

    def to_dict(self) -> dict[str, str]:
        return {"id": self.id, "label": self.label, "body": self.body}


@dataclass(frozen=True, slots=True)
class PublicPendingQuestion:
    """Learner-visible pending state, deliberately excluding the answer key."""

    question_id: str
    prompt: str
    question_type: str
    options: tuple[PublicPendingOption, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "prompt": self.prompt,
            "question_type": self.question_type,
            "options": [option.to_dict() for option in self.options],
        }


def public_pending_question(pending: PendingQuestion) -> PublicPendingQuestion:
    """Project persisted pending state without exposing ``expected_answer``."""
    options = (
        tuple(
            PublicPendingOption(id=option.label, label=option.label, body=option.body)
            for option in pending.options
        )
        if pending.question_type == "choice"
        else ()
    )
    return PublicPendingQuestion(
        question_id=pending.question_id,
        prompt=decode_escaped_unicode_for_display(pending.prompt),
        question_type=pending.question_type,
        options=tuple(
            PublicPendingOption(
                id=option.id,
                label=decode_escaped_unicode_for_display(option.label),
                body=decode_escaped_unicode_for_display(option.body),
            )
            for option in options
        ),
    )


__all__ = [
    "OPTION_PREFIX_RE",
    "canonical_labels",
    "PublicPendingOption",
    "PublicPendingQuestion",
    "has_option_bodies",
    "is_readable_choice_answer",
    "is_typed_choice",
    "option_label_intent",
    "parse_options",
    "positional_label",
    "public_pending_question",
    "resolve_answer",
    "resolve_choice_submission",
]
