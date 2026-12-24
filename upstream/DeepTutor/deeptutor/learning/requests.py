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
# These start the lessons. "Explain cholesterol" may be about the open question.
_LESSON_FIRST_RE = re.compile(
    r"先(?:给我|帮我|跟我)?(?:讲|教|学)(?![完了到])|从头(?:开始)?(?:讲|教|学)"
    r"|直接(?:开始)?(?:讲|教|学|上课)|(?:教教?|讲给)我(?:吧|呗)"
    r"|(?<!不是)(?<!并非)(?:零基础|第一次学)"
    r"|\bteach\s+me(?=\s*$|\s+(?:first|instead|now|please)\b)|\bfrom\s+scratch\b|\bstart\s+with\s+(?:a|the)\s+lesson\b",
    re.IGNORECASE,
)
# What the profile says about earlier study. "没有基础" says it all, while
# "没学过" may be about one part: "学过膜，没学过信号通路".
_NEW_TO_SUBJECT_RE = re.compile(
    r"(?<!不是)(?<!并非)(?<!不算)(?:[零0]\s*(?:基础|起点)|从零(?![散星])|小白|新手|初学"
    r"|(?:第一|头一|初)次(?:接触|学|上))"
    r"|(?:完全|从来|根本|压根|基本|一点|什么|啥)(?:也|都)?(?:没有?(?:学|接触)过?|不(?:会|懂|了解))"
    r"|(?<!有)(?:没有?|无)[^，。,；;、]{0,8}(?:基础|背景|底子)"
    r"|^\s*(?:无|没有?|零|0|none|nothing|zero)\s*[。.]?\s*$"
    r"|(?<!not a )(?<!not an )\b(?:(?:complete|total|absolute)\s+)?beginner\b"
    r"|\bno\s+(?:\w+\s+){0,2}(?:knowledge|background|experience)\b"
    r"|\bfrom\s+(?:scratch|zero)\b|(?<!not my )(?<!not the )\bfirst\s+time\b|(?<!not )\bnew\s+to\b",
    re.IGNORECASE,
)
_NEVER_STUDIED_RE = re.compile(
    r"没有?(?:学|接触)过|\b(?:never|haven['’]?t|have\s+not)\s+(?:studied|learn(?:ed|t)|taken)\b",
    re.IGNORECASE,
)
_STUDIED_RE = re.compile(
    r"(?<![没有])(?:学|看|接触|上|考|修|做)过|(?<!不)(?:了解|熟悉|掌握)|\b(?:know|familiar|but)\b",
    re.IGNORECASE,
)
_TEST_FIRST_RE = re.compile(
    r"先(?:给我|帮我)?(?:考(?![虑察])|测(?![定量序])|出题|做题|问我|摸底)|\b(?:quiz|test|ask)\s+me\s+(?:\w+\s+)?first\b",
    re.IGNORECASE,
)
_NO_TEST_RE = re.compile(
    r"(?:不想|不要|不用|不需要|别|跳过|免了)(?:再|先|给我|做|来|这个?|这些|入门|\s)*"
    r"(?:考(?![虑察])|测(?![定量序])|出题|做题|答题|诊断|摸底)"
    r"|\b(?:skip|no|without)\s+(?:the\s+|this\s+|any\s+|more\s+)?(?:quiz(?:zes)?|tests?|diagnos(?:tic|is))\b"
    r"(?=\W*(?:$|please|now|yet|first))"
    r"|\bdon['’]?t\s+(?:quiz|test)\s+me\b",
    re.IGNORECASE,
)
# One whole clause again: "不会改变" is part of an answer.
_PASS_RE = re.compile(
    r"\s*(?:(?:我|这个?|这道?题|真的?|完全|都|也|好像|还|根本|从来|那|就|先)\s*)*"
    r"(?:(?:不太?(?:会|知道|懂|清楚|了解|认识)|没有?(?:学|听|接触)过|没印象)(?:做|答|选|这个?)?"
    r"|跳过(?:这[道个]?题?)?|下一[道个]?题|不想[做答]这[道个]?题?)(?:吧|呢|啊|呀|诶|哦|了|\s)*"
    r"|\s*(?:i\s+)?(?:really\s+)?(?:don['’]?t\s+know|do\s+not\s+know|have\s+no\s+idea|no\s+idea|not\s+sure"
    r"|(?:have\s+)?never\s+(?:learned|learnt|studied)|haven['’]?t\s+(?:learned|learnt|studied)|pass|skip|next\s+question)"
    r"(?:\s+(?:this|that|it|one|question|yet))*\s*",
    re.IGNORECASE,
)
# "跳过" alone, as on the card's own button. "跳过诊断" is about something else.
_SKIP_RE = re.compile(
    r"\s*(?:(?:我|这个?|这道?题|就|先|想|要|直接)\s*)*跳过(?:这[道个]?题?)?(?:吧|呢|啊|呀|诶|哦|了|\s)*"
    r"|\s*(?:please\s+)?skip(?:\s+(?:this|that|it|one|question|please))*\s*",
    re.IGNORECASE,
)
_QUESTION_RE = re.compile(
    r"出题|考我|考考我|测我|测测我|考一[遍次下]|(?:下|换)一?[道个]?题|换一道"
    r"|(?:出(?![现处自错])|来(?![自做])|给我|问我|让我做|想做|练(?![了过完]))[^这那该错第]{0,12}?"
    r"(?:选择题|判断题|测验|小测|[一两二三四五六七八九十几\d]\s*[道个]?题"
    r"|[一两二三四五六七八九十几\d]\s*道(?![理德路]))"
    r"|\bquiz\s+me\b|\btest\s+me\b"
    r"|(?<!\bi )(?<!\bme )\b(?:ask|give|start\s+with|pose)\b.{0,24}?\b(?:questions?|quiz)\b"
    r"|\banother\s+question\b",
    re.IGNORECASE,
)
_ANOTHER_QUESTION_RE = re.compile(
    r"换一?道|换一?个?(?=题|问题|\s*$)|另外?(?:出|来|一?[道个])|别的题|下一[道个]?题"
    r"|再来(?:[一两二三四五六七八九十几\d]+\s*[个道次])?(?=\s*[吧呗]?\s*$)"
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
_DRILL_TARGET = r"(?:剩余|剩下|后面|接下来|这些|这轮|这组)?的?(?:错点|补练|微练习|小练习|补习)"
_DRILL_PAUSE = r"(?:先|暂时|现在)?(?:暂停|停下|停一停|停一下|暂不继续|不再继续|不继续|先不做|不练了|留到下次)"
_PAUSE_DRILL_RE = re.compile(
    rf"(?:请|我想|我们)?(?:先)?(?:{_DRILL_TARGET}\s*{_DRILL_PAUSE}|{_DRILL_PAUSE}\s*{_DRILL_TARGET})(?:吧|了)?"
    r"|(?:please\s+)?(?:pause|stop|put off|do not continue|don['’]t continue)\s+"
    r"(?:(?:the|these|remaining|more)\s+)*(?:micro[\s-]?)?drills?(?:\s+(?:for now|please))?"
    r"|(?:残りの)?(?:補習|ミニ練習|ドリル|小練習)(?:を|は)(?:一旦|いったん|今は)?"
    r"(?:中断|休止|保留|やめる|やめて|止めて|続けない)(?:して|する)?(?:ください)?",
    re.IGNORECASE,
)
_NUMBER = (
    r"\d{1,2}|[一二三四五六七八九]?十[一二三四五六七八九]?|[一两二三四五六七八九几]"
    r"|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|few)\b"
)
_QUESTION_COUNT_RE = re.compile(
    rf"(?<![第\d])({_NUMBER})\s*"
    r"(?:道(?![理德路])|个(?=[吧呗]?(?:\W|$))|[道个]?\s*[^\s，,。；;]{0,4}题"
    r"|more(?=\W*(?:please\W*)?$)|(?:more\s+)?(?:\w+\s+)?questions?\b)",
    re.IGNORECASE,
)
_NUMERALS = (
    {word: value for value, word in enumerate("一二三四五六七八九", start=1)}
    | {word: value for value, word in enumerate("one two three four five six seven eight nine ten".split(), start=1)}
    | {"两": 2, "几": 3, "few": 3}
)
_MOST_EXTRA_QUESTIONS = 10
# Only means questions once nothing else is left to do.
_MORE_PRACTICE_RE = re.compile(
    r"(?:继续|接着|多)练(?!了)|来点题"
    rf"|\bpracti[cs]e\s+(?:(?:a\s+)?(?:{_NUMBER})\s+)?more\b"
    rf"|(?<!have )(?<!got )(?:{_NUMBER})\s+more(?=\s*(?:questions?)?\s*(?:please)?\s*$)",
    re.IGNORECASE,
)
# One whole clause that only says "enough". "翻译停止" and "stop codon" are
# answers, and losing one because it contains such a word would be worse than
# asking a question too many.
_STOP_RE = re.compile(
    r"\s*(?:(?:(?:好|那|就|我们?|今天|现在|先|这次|已经|觉得|差不多|真的|请|有点|可以)\s*)*"
    r"(?:够了|不(?:想|要|用)再?(?:继续)?(?:练|做|学|写|答|解释|说|出)(?:习|题)?|不再?(?:练|做|学|写|答)(?:习|题)?了"
    r"|停(?:一?下|止(?:练习|复习|出题))?|(?:练|学|做)?到(?:这里|这儿|此)(?:为止)?|(?:先|就)这样"
    r"|结束(?=吧|了|练习|复习|学习)(?:练习|复习|学习)?|休息(?:一?下|一?会儿?)?|[累困]了"
    r"|(?:下次|明天|改天|回头|晚点|待会儿?)(?:再|继续)(?:来|说|学|练|做|继续)?)"
    r"(?:吧|了|啦|呀|哈|\s)*)+"
    r"|\s*(?:(?:ok(?:ay)?|please|now|i|we|so|let['’]?s|want\s+to|need\s+to|think)\s+)*"
    r"(?:stop(?:\s+(?:here|now|practi[cs]ing|asking|studying))*|no\s+more(?:\s+(?:questions?|practice))?"
    r"|(?:(?:that['’]?s|it['’]?s|i['’]?ve\s+had|have\s+had)\s+)?enough(?:\s+(?:questions?|practice))?"
    r"|that['’]?s\s+(?:all|it)|take\s+a\s+(?:break|rest)|done\s+for|(?:i['’]?m|i\s+am|we['’]?re)\s+(?:done|tired|finished))"
    r"(?:\s+(?:for|today|now|please|already|thanks|thank\s+you))*\s*",
    re.IGNORECASE,
)
_CLOSING_RE = re.compile(
    r"\s*(?:谢谢(?:你|您|老师)?|辛苦了|再见|拜拜|(?:明天|下次|回头)见|thanks|thank\s+you|bye|good\s*night)\s*",
    re.IGNORECASE,
)
_DRILL_ANSWER_RE = re.compile(r"\bmastery_micro_drill_result\b", re.IGNORECASE)
# "开始" by itself only counts when it is the whole clause: "开始调整第二章" is
# still about the outline.
_START_STUDYING_RE = re.compile(
    r"开始(?:学(?!习?目标|习?路线|习?计划)|上课|讲课|第一|练习|答题|下一个?(?:模块|章|节|课|单元))|(?:进入|切换到|去|直接)学习"
    r"|^\s*(?:好的?|行|可以|那么|那|现在|我们|咱们|就)*\s*开始(?:吧|了|啦)?\s*$"
    r"|\b(?:start|begin)\s+(?:learning|studying|the\s+(?:lessons?|course|first))\b"
    r"|\blet['’]?s\s+(?:start|begin|study|learn)\b(?!\s+(?:by|with)\s+(?:chang|edit|add|remov))",
    re.IGNORECASE,
)
_NEXT_MODULE_RE = re.compile(
    r"下一个?(?:模块|章|节|课|单元)|\bnext\s+(?:module|chapter|lesson|unit)\b", re.IGNORECASE
)
_WHEN_OR_WHY_RE = re.compile(r"什么时候|何时|为什么|为何|\b(?:when|why|how)\b", re.IGNORECASE)
_GO_ON_RE = re.compile(
    r"继续|下一|往下|接着学|开始|出发|学新"
    r"|\b(?:continue|next|go\s+on|move\s+on|carry\s+on|keep\s+going|start|proceed)\b",
    re.IGNORECASE,
)
# The whole message says "fine" or "go on" and nothing else, which is also what
# the buttons on the cards send. "下一步反应是什么" is a question about the
# lesson, and its answer must not be traded for the next card.
_JUST_GO_ON_RE = re.compile(
    # No two ways to read the same words: this repeats, and an ambiguity doubles
    # the work with every repetition ("懂了懂了懂了…").
    r"(?:好的?|行|可以|嗯|是的?|对|那么|那|我们|咱们|我|请|现在|就|都|已经|基本|大概|完全|全部"
    r"|这个|这里|这题|错点|(?:看|听|搞|弄|读|练)?(?:懂|明白|会|知道|清楚|理解|完)"
    r"|继续|接着|往下|下一(?:步|个|节|章|课)?|开始|出发|学习?|讲课?|上课|下去|走|知识点|目标|模块|单元|内容"
    r"|跳到|进入|直接|去|到"
    r"|吧|了|啦|呀"
    r"|\b(?:ok(?:ay)?|yes|sure|please|fine|let['’]?s|i|we|can|now|it|this|all|have"
    r"|see|understand|understood|get|got|know|clear|done|makes\s+sense"
    r"|continue|next|go\s+on|move\s+on|carry\s+on|keep\s+going|start|begin|proceed|step|one|topic"
    r"|skip|go|to|the|module|chapter|lesson|unit)\b"
    r"|[\s,，。.!！~～])+",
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


def asks_for_lessons_first(message: str | None) -> bool:
    """Whether the learner wants the lessons to begin instead of being tested."""
    text = _QUOTED_RE.sub(" ", str(message or ""))
    return _asks(message, _LESSON_FIRST_RE) or bool(_NO_TEST_RE.search(text))


def asks_to_be_tested_first(message: str | None) -> bool:
    """Whether the learner wants the question before the lesson."""
    return _asks(message, _TEST_FIRST_RE)


def is_new_to_subject(prior_knowledge: str | None) -> bool:
    """Whether what a learner says they know amounts to "nothing yet"."""
    text = str(prior_knowledge or "")
    return bool(
        _NEW_TO_SUBJECT_RE.search(text)
        or _NEVER_STUDIED_RE.search(text)
        and not _STUDIED_RE.search(text)
    )


def just_passes(message: str | None) -> bool:
    """Whether the message only says "I don't know" or "skip this one"."""
    clauses = _clauses(message)
    return bool(clauses) and all(_PASS_RE.fullmatch(clause) for clause in clauses)


def just_skips(message: str | None) -> bool:
    """Whether the message only says "skip this one", perhaps with "I don't know"."""
    clauses = _clauses(message)
    skips = [bool(_SKIP_RE.fullmatch(clause)) for clause in clauses]
    return any(skips) and all(
        skip or _PASS_RE.fullmatch(clause) for skip, clause in zip(skips, clauses, strict=True)
    )


def asks_for_question(message: str | None) -> bool:
    """Whether the learner asks for a question they answer on a card."""
    return _asks(message, _QUESTION_RE, unless=_WRITTEN_QUESTION_RE)


def asks_for_another_question(message: str | None) -> bool:
    """Whether the learner wants a different question than the one on their card."""
    return _asks(message, _ANOTHER_QUESTION_RE)


def asks_to_start_studying(message: str | None) -> bool:
    """Whether the learner says the outline is done and the lessons may begin."""
    return _asks(message, _START_STUDYING_RE, unless=_WHEN_OR_WHY_RE)


def asks_for_the_next_module(message: str | None) -> bool:
    """Whether the learner names the next module as where they want to go."""
    return _asks(message, _NEXT_MODULE_RE, unless=_WHEN_OR_WHY_RE)


def asks_for_practice(message: str | None) -> bool:
    """Whether the learner asks for an ungraded variant of the last question."""
    return not answers_micro_drill(message) and _asks(message, _PRACTICE_RE)


def asks_for_more_questions(message: str | None) -> int:
    """How many questions the learner asks for on top of what is due, 0 for none."""
    if not (
        asks_for_question(message)
        or asks_for_another_question(message)
        or asks_for_practice(message)
        or _asks(message, _MORE_PRACTICE_RE)
    ):
        return 0
    count = _QUESTION_COUNT_RE.search(_QUOTED_RE.sub(" ", str(message or "")))
    if count is None:
        return 1
    said = count.group(1).lower()
    if "十" in said:
        return _MOST_EXTRA_QUESTIONS
    return min(max(_NUMERALS.get(said) or int(said), 1), _MOST_EXTRA_QUESTIONS)


def _clauses(message: str | None) -> list[str]:
    text = _QUOTED_RE.sub(" ", str(message or ""))
    return [clause for clause in _CLAUSE_RE.split(text) if re.search(r"\w", clause)]


def asks_to_stop(message: str | None) -> bool:
    """Whether the learner has had enough, for instance of the extra questions."""
    return any(_STOP_RE.fullmatch(clause) for clause in _clauses(message))


def just_leaves(message: str | None) -> bool:
    """Whether the message only says "enough" or "the next module".

    Then it answers nothing, whatever card is open. "选 A，够了" does.
    """
    clauses = _clauses(message)
    stops = [bool(_STOP_RE.fullmatch(clause)) for clause in clauses]
    leaves = any(stops) or asks_for_the_next_module(message)
    return leaves and all(
        stop or _JUST_GO_ON_RE.fullmatch(clause) or _CLOSING_RE.fullmatch(clause)
        for stop, clause in zip(stops, clauses, strict=True)
    )


def just_stops(message: str | None) -> bool:
    """Whether the message only says that this is enough for now."""
    return just_leaves(message) and not asks_for_the_next_module(message)


def pauses_micro_drill(message: str | None) -> bool:
    """An explicit pause may be followed by a request for another kind of card.

    Only a whole leading instruction counts. Do not consume a preceding
    free-text answer or a submitted drill result as a pause.
    """
    clauses = _clauses(message)
    return bool(
        clauses
        and not answers_micro_drill(message)
        and _PAUSE_DRILL_RE.fullmatch(clauses[0].strip())
    )


def asks_for_micro_drill(message: str | None) -> bool:
    """Whether the learner asks for the next drill on what they got wrong."""
    if answers_micro_drill(message) or just_goes_on(message) or pauses_micro_drill(message):
        return False
    return _asks(message, _MICRO_DRILL_RE)


def answers_micro_drill(message: str | None) -> bool:
    """Whether the message carries the pick made on a micro-drill card."""
    return bool(_DRILL_ANSWER_RE.search(str(message or "")))


def asks_to_go_on(message: str | None) -> bool:
    """Whether the learner wants the next step, whatever it is.

    A finished module has no more questions, so asking for one is asking to go
    on. Asking for an explanation is not: it may be about what they just did.
    """
    return asks_for_question(message) or _asks(message, _GO_ON_RE)


def just_goes_on(message: str | None) -> bool:
    """Whether the message says nothing but "fine", "I get it" or "go on"."""
    text = str(message or "")
    return bool(re.search(r"\w", text) and _JUST_GO_ON_RE.fullmatch(text))


__all__ = [
    "answers_micro_drill",
    "asks_for_another_question",
    "asks_for_explanation",
    "asks_for_lessons_first",
    "asks_for_micro_drill",
    "asks_for_more_questions",
    "asks_for_practice",
    "asks_for_question",
    "asks_for_the_next_module",
    "asks_to_be_tested_first",
    "asks_to_go_on",
    "asks_to_start_studying",
    "asks_to_stop",
    "is_new_to_subject",
    "just_goes_on",
    "just_leaves",
    "just_passes",
    "just_stops",
    "pauses_micro_drill",
]
